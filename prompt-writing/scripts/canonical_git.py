#!/usr/bin/env python3
"""canonical_git.py — single shared git-write helper for the prompt-writing loop.

Every canonical write in the prompt-writing self-honing loop (capture, approval
flip, inbox ingestion, drain status rewrites, promotions) goes through this
module; nothing else runs git on the canonical checkout.

Contract: prompt-writing/references/learning-loop.md (fixed literals below are
test-asserted; never invent thresholds).

Guarantees
  * Canonical resolution precedence: AIOS_CANONICAL_CHECKOUT, then the fixed
    fallback ~/workspace/refs/aios — never cwd, never a loaded install. The
    path is verified to be an aios git checkout before any write.
  * One named lock 'aios-canonical-git' (fcntl.flock, kernel-released on
    process death) acquired ONCE per writer sequence and passed down as an
    already-held context; helpers raise LockNotHeldError on missing/unheld
    context; nothing re-acquires inside a held sequence; the lock is held only
    across git sequences, never across web fetches or agent/LLM judgment.
  * Write-set discipline: dirty paths (tracked-modified + untracked) are
    diffed against the writer's declared write-set before anything is touched;
    foreign paths abort the writer touching nothing and fire 'canonical-foreign-dirty'.
  * Seq allocation: max(committed queue seq) over both queue dirs computed
    INSIDE the held lock against committed tree state (git ls-tree HEAD),
    written and consumed in the same atomic commit.
  * write -> commit -> pull --rebase -> push with bounded retry: 4 attempts,
    exponential backoff 2s..60s, for lock AND rebase/push contention. Rebase
    conflicts abort, keep local commits, never force-push/reset, and fire
    'canonical-divergence'.
  * Every terminal failure (canonical-unresolvable, lock-exhausted,
    canonical-foreign-dirty, canonical-divergence, push-failed) drops the
    complete payload as JSON with a unique capture id into
    ~/.hermes/prompt-writing-inbox/ and exits non-fatally (non-zero, no crash).

Queue layout (see prompt-writing/queue/README.md):
  prompt-writing/queue/captures/<seq6>-content.md   immutable once committed
  prompt-writing/queue/status/<seq6>-status.json    separate mutable status

Stdlib only (+ git subprocess). Import has NO side effects: no directories are
created and no environment is read until a function is called.

CLI (thin, read-only except selftest):
  canonical_git.py resolve
  canonical_git.py queue-list [--statuses STATUS ...] [--commit REF]
  canonical_git.py probe --write-set PATH [--write-set PATH ...]
  canonical_git.py selftest [--workdir DIR] [--keep]
"""
from __future__ import annotations

import argparse
import errno
import fcntl
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

# --------------------------------------------------------------------------
# Fixed constants (literals from references/learning-loop.md; test-asserted)
# --------------------------------------------------------------------------
LOCK_NAME = "aios-canonical-git"
LOCK_FILE = "~/.hermes/locks/aios-canonical-git.lock"
INBOX_DIR = "~/.hermes/prompt-writing-inbox/"

RETRY_ATTEMPTS = 4          # push/lock retry attempts
BACKOFF_BASE_S = 2          # exponential backoff 2s ->
BACKOFF_CAP_S = 60          #                                      ...60s

CANONICAL_ENV = "AIOS_CANONICAL_CHECKOUT"
CANONICAL_FALLBACK = "~/workspace/refs/aios"
EXPECTED_ORIGIN_SUBSTRING = "aios"   # origin URL must contain this to count
                                     # as an aios checkout

SKILL_MD_LINE_BUDGET = 220
REFERENCES_FILE_LINE_BUDGET = 150
STALE_QUEUE_DAYS = 7
APPROVED_UNAPPLIED_HOURS = 24
BUDGET_HEADROOM_ALERT_PCT = 90
SWEEP_INTERVAL_DAYS = {"vendor_doc_hub": 14, "default": 30, "academic": 90}

SIGNAL_FOREIGN_DIRTY = "canonical-foreign-dirty"
SIGNAL_DIVERGENCE = "canonical-divergence"

# Queue layout (repo-root relative; plan 'skills/prompt-writing/...' remaps to
# repo root 'prompt-writing/' — the repo has no skills/ subdir).
QUEUE_DIR = "prompt-writing/queue"
QUEUE_CONTENT_DIR = "prompt-writing/queue/captures"
QUEUE_STATUS_DIR = "prompt-writing/queue/status"
CONTENT_SUFFIX = "-content.md"
STATUS_SUFFIX = "-status.json"
SEQ_WIDTH = 6

QUEUE_STATUSES = (
    "queued",
    "approved-pending-apply",
    "escalated-cap",
    "applied",
    "rejected",
    "escalated",
)
TERMINAL_STATUSES = ("applied", "rejected")
NON_TERMINAL_STATUSES = tuple(
    s for s in QUEUE_STATUSES if s not in TERMINAL_STATUSES
)
# Escalated is a NON-terminal hold: every fire re-admits all non-terminal
# entries (re-admit = escalated -> queued / approved-pending-apply / applied).
STATUS_TRANSITIONS = {
    "queued": {"queued", "approved-pending-apply", "applied", "rejected",
               "escalated", "escalated-cap"},
    "approved-pending-apply": {"approved-pending-apply", "applied",
                               "rejected", "escalated", "escalated-cap"},
    "escalated-cap": {"escalated-cap", "queued", "approved-pending-apply",
                      "applied", "rejected", "escalated"},
    "escalated": {"escalated", "queued", "approved-pending-apply", "applied",
                  "rejected", "escalated-cap"},
    "applied": set(),
    "rejected": set(),
}

_FAILURE_NAMES = (
    "canonical-unresolvable",
    "lock-exhausted",
    SIGNAL_FOREIGN_DIRTY,
    SIGNAL_DIVERGENCE,
    "push-failed",
)


# --------------------------------------------------------------------------
# Exceptions
# --------------------------------------------------------------------------
class CanonicalGitError(Exception):
    """Base class; every failure from this module is one of these."""

    failure = "canonical-git-error"

    def __init__(self, message: str = "", *, drop: Path | None = None):
        super().__init__(message)
        self.drop = drop  # inbox drop path, when one was made


class CanonicalUnresolvableError(CanonicalGitError):
    failure = "canonical-unresolvable"


class LockNotHeldError(CanonicalGitError):
    """A write helper was handed a missing or released lock context."""
    failure = "lock-not-held"


class LockExhaustedError(CanonicalGitError):
    failure = "lock-exhausted"


class ForeignDirtyError(CanonicalGitError):
    failure = SIGNAL_FOREIGN_DIRTY

    def __init__(self, message: str, foreign: list[str], *, drop=None):
        super().__init__(message, drop=drop)
        self.foreign = foreign


class RebaseConflictError(CanonicalGitError):
    """Rebase conflict: local commits kept, rebase aborted, never forced."""
    failure = SIGNAL_DIVERGENCE


class PushFailedError(CanonicalGitError):
    failure = "push-failed"


class InvalidStatusError(CanonicalGitError):
    failure = "invalid-status"


class InvalidStatusTransitionError(CanonicalGitError):
    failure = "invalid-status-transition"


class PathOutsideWriteSetError(CanonicalGitError):
    failure = "path-outside-write-set"


class QueueIntegrityError(CanonicalGitError):
    failure = "queue-integrity"


# --------------------------------------------------------------------------
# git plumbing
# --------------------------------------------------------------------------
def _git(repo: Path, *args: str, check: bool = False,
        stdin: str | None = None) -> subprocess.CompletedProcess:
    """Run git in `repo`; capture output; GIT_TERMINAL_PROMPT=0 (never hang)."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
        capture_output=True, text=True, input=stdin,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    if check and proc.returncode != 0:
        raise CanonicalGitError(
            f"git {' '.join(args)} failed rc={proc.returncode}: "
            f"{proc.stderr.strip()[:400]}")
    return proc


def _backoff_sleeps(attempts: int, base: float, cap: float) -> list[float]:
    """Exponential 2s..60s sleeps BETWEEN the given number of attempts."""
    return [min(base * (2 ** i), cap) for i in range(max(attempts - 1, 0))]


# --------------------------------------------------------------------------
# Canonical resolution + checkout verification
# --------------------------------------------------------------------------
def verify_aios_checkout(path: str | os.PathLike, *,
                         expected_origin: str = EXPECTED_ORIGIN_SUBSTRING,
                         ) -> Path:
    """Verify `path` is a git worktree whose origin remote looks like aios.

    Raises CanonicalUnresolvableError otherwise. Never consults cwd or installs.
    """
    p = Path(path).expanduser()
    if not p.is_dir():
        raise CanonicalUnresolvableError(f"canonical path is not a directory: {p}")
    top = _git(p, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise CanonicalUnresolvableError(f"not a git checkout: {p}")
    top_path = Path(top.stdout.strip())
    remote = _git(p, "remote", "get-url", "origin")
    if remote.returncode != 0:
        raise CanonicalUnresolvableError(f"no origin remote in {p}")
    url = remote.stdout.strip()
    if expected_origin not in url:
        raise CanonicalUnresolvableError(
            f"origin URL {url!r} does not identify an aios checkout "
            f"(substring {expected_origin!r} required)")
    return top_path


def resolve_canonical(*, env: dict | None = None,
                      expected_origin: str = EXPECTED_ORIGIN_SUBSTRING,
                      sink: bool = False,
                      inbox_dir: str | os.PathLike | None = None) -> Path:
    """Resolve the canonical checkout: AIOS_CANONICAL_CHECKOUT, then fixed
    fallback ~/workspace/refs/aios. Never cwd, never a loaded install.

    sink=True also funnels an unresolvable result into the named inbox sink
    (writer paths do this; pure reads do not).
    """
    env = os.environ if env is None else env
    raw = (env.get(CANONICAL_ENV) or "").strip() or CANONICAL_FALLBACK
    try:
        return verify_aios_checkout(raw, expected_origin=expected_origin)
    except CanonicalUnresolvableError:
        if sink:
            drop = fire_failure_sink(
                "canonical-unresolvable",
                reason=f"cannot resolve/verify canonical from {raw!r}",
                source="resolve_canonical",
                extra={"attempted": str(raw), "env_var": CANONICAL_ENV,
                       "fallback": CANONICAL_FALLBACK},
                canonical=None, inbox_dir=inbox_dir)
            raise CanonicalUnresolvableError(
                f"canonical unresolvable from {raw!r}", drop=drop) from None
        raise


# --------------------------------------------------------------------------
# Inbox sink (single named failure sink)
# --------------------------------------------------------------------------
def inbox_root(*, inbox_dir: str | os.PathLike | None = None) -> Path:
    """Inbox directory (contract literal; env AIOS_PW_INBOX_DIR for tests)."""
    if inbox_dir is not None:
        return Path(inbox_dir).expanduser()
    return Path(os.environ.get("AIOS_PW_INBOX_DIR") or INBOX_DIR).expanduser()


def next_capture_id() -> str:
    """Unique capture id for inbox dedupe by nightly ingestion."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"cap-{stamp}-{uuid.uuid4().hex[:8]}"


def fire_failure_sink(failure: str, *, payload: dict | list | None = None,
                      reason: str = "", source: str = "",
                      extra: dict | None = None,
                      canonical: str | os.PathLike | None = None,
                      inbox_dir: str | os.PathLike | None = None) -> Path:
    """Drop the complete failure payload as JSON into the named inbox.

    Atomic (tmp + os.replace). Non-fatal by construction: returns the drop
    path; callers decide whether to also raise.
    """
    root = inbox_root(inbox_dir=inbox_dir)
    root.mkdir(parents=True, exist_ok=True)
    record = {
        "capture_id": next_capture_id(),
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "failure": failure,
        "source": source,
        "reason": reason,
        "canonical": str(canonical) if canonical else None,
        "payload": payload,
    }
    if extra:
        record["extra"] = extra
    final = root / f"{record['capture_id']}.json"
    tmp = root / f".{final.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    tmp.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    os.replace(tmp, final)
    return final


# --------------------------------------------------------------------------
# The one named lock
# --------------------------------------------------------------------------
_HELD_BY_THREAD: dict[str, "LockContext"] = {}
_HELD_LOCK = threading.Lock()


class LockContext:
    """Already-held lock context; hand it to every helper in the sequence.

    Never construct directly — obtain from acquire_lock()/begin_writer_sequence.
    """

    def __init__(self, name: str, path: Path, fd, repo: Path | None):
        self.name = name
        self.path = path
        self.repo = repo
        self._fd = fd
        self.held = True

    def release(self) -> None:
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            finally:
                os.close(self._fd)
                self._fd = None
            self.held = False
            with _HELD_LOCK:
                _HELD_BY_THREAD.pop(self._registry_key(), None)

    def _registry_key(self) -> tuple:
        return (str(self.path), threading.get_ident())

    def __enter__(self) -> "LockContext":
        return self

    def __exit__(self, *exc) -> bool:
        self.release()
        return False


def _try_flock_nonblock(fd) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as e:
        if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
            return False
        raise


def acquire_lock(*, repo: str | os.PathLike | None = None,
                 name: str = LOCK_NAME,
                 lock_path: str | os.PathLike | None = None,
                 attempts: int = RETRY_ATTEMPTS,
                 backoff_base_s: float = BACKOFF_BASE_S,
                 backoff_cap_s: float = BACKOFF_CAP_S,
                 sleep=time.sleep,
                 sink: bool = True,
                 inbox_dir: str | os.PathLike | None = None) -> LockContext:
    """Acquire the single named lock once per writer sequence.

    4 attempts, exponential backoff 2s..60s. Re-acquiring a lock this thread
    already holds raises LockNotHeldError (helpers never re-acquire inside a
    held sequence). On exhaustion: inbox drop + LockExhaustedError.
    """
    if lock_path is not None:
        path = Path(lock_path).expanduser()
    else:
        env_dir = os.environ.get("AIOS_PW_LOCK_DIR")
        path = ((Path(env_dir).expanduser() / f"{name}.lock") if env_dir
                else Path(LOCK_FILE).expanduser())
    path.parent.mkdir(parents=True, exist_ok=True)
    key = (str(path), threading.get_ident())
    with _HELD_LOCK:
        if key in _HELD_BY_THREAD:
            raise LockNotHeldError(
                f"refusing to re-acquire held lock {name} inside a held "
                f"writer sequence (path {path})")
    last_err = None
    for attempt in range(1, attempts + 1):
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
        if _try_flock_nonblock(fd):
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps({
                "pid": os.getpid(),
                "thread": threading.get_ident(),
                "acquired_utc": datetime.now(timezone.utc).isoformat(),
                "repo": str(repo) if repo else None,
            }).encode())
            ctx = LockContext(name, path, fd, Path(repo) if repo else None)
            with _HELD_LOCK:
                _HELD_BY_THREAD[key] = ctx
            return ctx
        os.close(fd)
        last_err = f"attempt {attempt}/{attempts}: lock {name} busy"
        if attempt < attempts:
            sleep(min(backoff_base_s * (2 ** (attempt - 1)), backoff_cap_s))
    drop = None
    if sink:
        drop = fire_failure_sink(
            "lock-exhausted",
            reason=f"could not acquire {name} in {attempts} attempts "
                   f"(backoff {backoff_base_s}s..{backoff_cap_s}s)",
            source="acquire_lock",
            extra={"lock_name": name, "lock_path": str(path)},
            canonical=repo, inbox_dir=inbox_dir)
    raise LockExhaustedError(last_err or f"lock {name} exhausted", drop=drop)


def require_held(ctx: LockContext | None, op: str) -> None:
    """Raise if a write helper is handed a missing/unheld context."""
    if ctx is None or not getattr(ctx, "held", False):
        raise LockNotHeldError(f"{op}: requires the held {LOCK_NAME} context")


# --------------------------------------------------------------------------
# Write-set discipline + dirty tree diff
# --------------------------------------------------------------------------
def normalize_write_set(write_set) -> frozenset[str]:
    """Repo-relative POSIX paths; entries ending in '/' are subtree prefixes."""
    out = set()
    for p in write_set or ():
        s = str(p).strip().lstrip("./").rstrip()
        if not s:
            continue
        trailing = s.endswith("/")
        s = "/".join(part for part in Path(s).parts)
        out.add(s + "/" if trailing else s)
    return frozenset(out)


def _in_write_set(rel: str, write_set: frozenset[str]) -> bool:
    for w in write_set:
        if w.endswith("/"):
            if rel == w[:-1] or rel.startswith(w):
                return True
        elif rel == w:
            return True
    return False


def dirty_paths(repo: str | os.PathLike) -> list[str]:
    """All dirty worktree paths: tracked-modified (any status) + untracked."""
    r = _git(Path(repo), "status", "--porcelain=v1", "-uall")
    if r.returncode != 0:
        raise CanonicalGitError(f"git status failed: {r.stderr.strip()[:300]}")
    out = []
    for line in r.stdout.splitlines():
        if len(line) < 4:
            continue
        p = line[3:]
        if " -> " in p:  # rename/copy: the worktree side is what matters
            p = p.split(" -> ", 1)[1]
        out.append(p.strip('"'))
    return out


def check_write_set(repo: str | os.PathLike, write_set, *,
                    source: str = "", fire: bool = True,
                    inbox_dir: str | os.PathLike | None = None,
                    ) -> list[str]:
    """Diff dirty paths vs the writer's declared write-set.

    fire=True (writer path): foreign paths => inbox drop
    'canonical-foreign-dirty' + ForeignDirtyError, before anything is touched.
    fire=False (probe): just returns the foreign paths.
    """
    ws = normalize_write_set(write_set)
    foreign = sorted(p for p in dirty_paths(repo) if not _in_write_set(p, ws))
    if foreign and fire:
        drop = fire_failure_sink(
            SIGNAL_FOREIGN_DIRTY,
            reason=f"dirty paths outside write-set in {repo}",
            source=source or "check_write_set",
            extra={"foreign_paths": foreign,
                   "write_set": sorted(ws)},
            canonical=repo, inbox_dir=inbox_dir)
        raise ForeignDirtyError(
            f"canonical-foreign-dirty: {len(foreign)} path(s) outside the "
            f"declared write-set; aborted touching nothing", foreign,
            drop=drop)
    return foreign


# --------------------------------------------------------------------------
# Queue: naming, seq allocation (inside the lock, vs committed state)
# --------------------------------------------------------------------------
def format_seq(n: int) -> str:
    return f"{int(n):0{SEQ_WIDTH}d}"


def parse_seq(filename: str) -> int | None:
    m = re.match(r"^(\d+)-(?:content\.md|status\.json)$",
                 os.path.basename(filename))
    return int(m.group(1)) if m else None


def paths_for_seq(seq: int) -> tuple[str, str]:
    s = format_seq(seq)
    return (f"{QUEUE_CONTENT_DIR}/{s}{CONTENT_SUFFIX}",
            f"{QUEUE_STATUS_DIR}/{s}{STATUS_SUFFIX}")


def on_disk_status_exists(repo: str | os.PathLike, seq: int) -> bool:
    """True when a status file for seq exists in the working tree."""
    _, status_rel = paths_for_seq(seq)
    return (Path(repo) / status_rel).exists()


def _committed_queue_blobs(repo: Path, commit: str = "HEAD") -> list[str]:
    r = _git(repo, "ls-tree", "-r", "--name-only", commit, "--",
             QUEUE_CONTENT_DIR, QUEUE_STATUS_DIR)
    if r.returncode != 0:
        if commit == "HEAD" and "does not have any commits" in (r.stderr or ""):
            return []
        raise CanonicalGitError(
            f"ls-tree {commit} failed: {r.stderr.strip()[:300]}")
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def committed_max_seq(repo: str | os.PathLike, commit: str = "HEAD") -> int:
    """Max committed seq over BOTH queue dirs (0 when none)."""
    best = 0
    for blob in _committed_queue_blobs(Path(repo), commit):
        s = parse_seq(blob)
        if s is not None:
            best = max(best, s)
    return best


def allocate_next_seq(ctx: LockContext | None,
                      repo: str | os.PathLike | None = None) -> int:
    """Allocate next seq: max(committed queue seq)+1 over both queue dirs.

    MUST be called inside the held lock, after in-lock fetch+rebase, against
    COMMITTED tree state (git ls-tree HEAD) — never a pre-lock snapshot, no
    counter files. The returned seq must be written and consumed in the same
    atomic commit.
    """
    require_held(ctx, "allocate_next_seq")
    root = ctx.repo or (Path(repo) if repo else None)
    if root is None:
        raise CanonicalGitError("allocate_next_seq: no canonical repo")
    return committed_max_seq(root) + 1


def validate_status(status: str) -> str:
    if status not in QUEUE_STATUSES:
        raise InvalidStatusError(
            f"status {status!r} not in {QUEUE_STATUSES}")
    return status


def validate_status_transition(old: str | None, new: str) -> None:
    validate_status(new)
    if old is None:
        return  # fresh entry creation accepts any valid initial status
    validate_status(old)
    if new not in STATUS_TRANSITIONS[old]:
        raise InvalidStatusTransitionError(
            f"illegal queue status transition {old!r} -> {new!r} "
            f"(allowed from {old!r}: {sorted(STATUS_TRANSITIONS[old])})")


def _atomic_write(repo: Path, rel: str, content: str | bytes) -> Path:
    target = repo / rel
    if ".." in Path(rel).parts or Path(rel).is_absolute():
        raise QueueIntegrityError(f"refusing to write outside repo: {rel}")
    target.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8") if isinstance(content, str) else content
    tmp = target.parent / f".{target.name}.tmp.{os.getpid()}.{threading.get_ident()}"
    tmp.write_bytes(data)
    os.replace(tmp, target)
    return target


# --------------------------------------------------------------------------
# The writer session: lock acquired once, passed down as held context
# --------------------------------------------------------------------------
class WriterSession:
    """One writer sequence on the canonical checkout.

    Created by begin_writer_sequence (which resolves+verifies canonical,
    acquires the named lock ONCE, and runs the foreign-dirt check against the
    declared write-set). Every mutating method raises LockNotHeldError if the
    context is gone. Use as a context manager so the lock releases on exit:

        with begin_writer_sequence(["prompt-writing/references/x.md"]) as s:
            seq = s.allocate_seq()
            cpath, spath = s.write_entry(seq, "# lesson", {"status": "queued"})
            s.commit_and_push("prompt-writing: capture lesson", [cpath, spath])
    """

    def __init__(self, *, repo: Path, lock: LockContext,
                 write_set: frozenset[str], remote: str, branch: str,
                 inbox_dir: str | os.PathLike | None,
                 sleep=time.sleep,
                 identity: tuple[str, str] | None = None):
        self.repo = repo
        self.lock = lock
        self.write_set = write_set
        self.remote = remote
        self.branch = branch
        self.inbox_dir = inbox_dir
        self._sleep = sleep
        self._identity = identity
        self.written: list[str] = []

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self) -> "WriterSession":
        return self

    def __exit__(self, *exc) -> bool:
        self.release()
        return False

    def release(self) -> None:
        self.lock.release()

    def require_held(self, op: str) -> None:
        require_held(self.lock, op)

    def _assert_in_write_set(self, rel: str) -> None:
        if not _in_write_set(rel, self.write_set):
            raise PathOutsideWriteSetError(
                f"{rel}: not inside the declared write-set of this sequence")

    # -- queue reads (committed state) --------------------------------------
    def read_committed(self, rel: str, commit: str = "HEAD") -> str | None:
        r = _git(self.repo, "show", f"{commit}:{rel}")
        if r.returncode != 0:
            return None
        return r.stdout

    def list_queue(self, statuses: tuple[str, ...] | None = None,
                   commit: str = "HEAD") -> list[dict]:
        """Queue entries from COMMITTED state: [{seq, status, entry}]."""
        blobs = _committed_queue_blobs(self.repo, commit)
        by_seq: dict[int, dict] = {}
        for blob in blobs:
            s = parse_seq(blob)
            if s is None:
                continue
            item = by_seq.setdefault(s, {"seq": s, "status": None,
                                         "content_committed": False})
            if blob.endswith(STATUS_SUFFIX):
                raw = self.read_committed(blob, commit)
                try:
                    obj = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    obj = {"status": None, "_unparsable": True}
                item["entry"] = obj
                item["status"] = obj.get("status")
                item["status_path"] = blob
            elif blob.endswith(CONTENT_SUFFIX):
                item["content_committed"] = True
                item["content_path"] = blob
        out = [it for it in sorted(by_seq.values(), key=lambda x: x["seq"])]
        if statuses is not None:
            wanted = set(statuses)
            for s in wanted:
                validate_status(s)
            out = [it for it in out if it.get("status") in wanted]
        return out

    def read_non_terminal(self, commit: str = "HEAD") -> list[dict]:
        """Entries every fire re-admits (non-terminal statuses)."""
        return self.list_queue(statuses=NON_TERMINAL_STATUSES, commit=commit)

    # -- seq + writes (all require the held lock) ----------------------------
    def _sync_to_origin(self, where: str) -> None:
        """In-lock fetch+rebase so seq allocation sees committed origin state.

        Contract rule 3: allocation happens INSIDE the held lock after an
        in-lock fetch+rebase. Conflicts keep the same discipline as push:
        abort, keep local commits, fire 'canonical-divergence', never force.
        Persistent transient failure -> 'push-failed' sink (pre-commit variant).
        """
        self.require_held(where)
        last = None
        for attempt in range(1, RETRY_ATTEMPTS + 1):
            pr = _git(self.repo, "-c", "rebase.autoStash=true", "pull",
                      "--rebase", self.remote, self.branch)
            if pr.returncode == 0:
                return
            in_rebase = any(
                (self.repo / ".git" / d).exists()
                for d in ("rebase-merge", "rebase-apply"))
            if in_rebase:
                _git(self.repo, "rebase", "--abort")
                drop = fire_failure_sink(
                    SIGNAL_DIVERGENCE,
                    reason=f"rebase conflict during in-lock sync before {where}; "
                           f"local commits kept, nothing forced",
                    source=where,
                    extra={"attempt": attempt, "remote": self.remote,
                           "branch": self.branch,
                           "stderr": pr.stderr.strip()[:600]},
                    canonical=self.repo, inbox_dir=self.inbox_dir)
                raise RebaseConflictError(
                    f"canonical-divergence: in-lock sync conflict; local "
                    f"commits kept — owner-tier resolution required",
                    drop=drop)
            last = f"pull rc={pr.returncode}: {pr.stderr.strip()[:300]}"
            if attempt < RETRY_ATTEMPTS:
                self._sleep(min(BACKOFF_BASE_S * (2 ** (attempt - 1)),
                                BACKOFF_CAP_S))
        drop = fire_failure_sink(
            "push-failed",
            reason=f"in-lock sync (fetch+rebase) before {where} failed after "
                   f"{RETRY_ATTEMPTS} attempts: {last}",
            source=where,
            extra={"stage": "pre-commit-sync", "remote": self.remote,
                   "branch": self.branch},
            canonical=self.repo, inbox_dir=self.inbox_dir)
        raise PushFailedError(
            f"pre-commit sync failed before {where}: {last}", drop=drop)

    def allocate_seq(self) -> int:
        """Allocate the next seq INSIDE the held lock, after in-lock
        fetch+rebase, against committed tree state; consume it in the same
        atomic commit (write_entry + commit_and_push in this sequence)."""
        self._sync_to_origin("allocate_seq")
        return allocate_next_seq(self.lock, self.repo)

    def write_path(self, rel: str, content: str | bytes, *,
                   must_be_new: bool = False) -> str:
        """Write a file inside the declared write-set (atomic)."""
        self.require_held("write_path")
        self._assert_in_write_set(rel)
        if must_be_new and ((self.repo / rel).exists()
                            or self.read_committed(rel) is not None):
            raise QueueIntegrityError(f"{rel} already exists; content is immutable")
        _atomic_write(self.repo, rel, content)
        self.written.append(rel)
        return rel

    def write_entry(self, seq: int, content: str,
                    status: dict | None = None) -> tuple[str, str]:
        """Create the <seq>-content.md + <seq>-status.json pair.

        Content is immutable: raises QueueIntegrityError if a content file for
        this seq already exists (committed or on disk). The pair must be
        committed by commit_and_push in THIS same sequence (consume in the
        same atomic commit).
        """
        self.require_held("write_entry")
        status = dict(status or {})
        st = validate_status(status.get("status", "queued"))
        status["status"] = st
        status.setdefault("seq", int(seq))
        if status["seq"] != int(seq):
            raise QueueIntegrityError(
                f"status seq {status['seq']!r} != entry seq {seq!r}")
        status.setdefault("updated_at_utc",
                          datetime.now(timezone.utc).isoformat())
        content_rel, status_rel = paths_for_seq(seq)
        if (self.repo / content_rel).exists() or \
                self.read_committed(content_rel) is not None:
            raise QueueIntegrityError(
                f"content for seq {seq} already exists — content files are "
                f"immutable; allocate a new seq instead")
        if on_disk_status_exists(self.repo, seq):
            raise QueueIntegrityError(
                f"status for seq {seq} already exists without content — "
                f"corrupt queue pair; refusing to clobber")
        self.write_path(content_rel, content, must_be_new=True)
        self.write_path(status_rel,
                        json.dumps(status, indent=2, sort_keys=True) + "\n")
        return content_rel, status_rel

    def write_status(self, seq: int, new_status: str,
                     **fields) -> str:
        """Rewrite <seq>-status.json with a validated transition."""
        self.require_held("write_status")
        _, status_rel = paths_for_seq(seq)
        old_obj = None
        on_disk = self.repo / status_rel
        if on_disk.exists():
            try:
                old_obj = json.loads(on_disk.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                old_obj = None
        if old_obj is None:
            raw = self.read_committed(status_rel)
            old_obj = json.loads(raw) if raw else None
        old = old_obj.get("status") if old_obj else None
        validate_status_transition(old, new_status)
        obj = dict(old_obj or {})
        obj.update(fields)
        obj["seq"] = int(seq)
        obj["status"] = new_status
        obj["updated_at_utc"] = datetime.now(timezone.utc).isoformat()
        return self.write_path(
            status_rel, json.dumps(obj, indent=2, sort_keys=True) + "\n")

    # -- commit + push (bounded retry) ---------------------------------------
    def _commit_identity_args(self) -> list[str]:
        if self._identity:
            return ["-c", f"user.name={self._identity[0]}",
                    "-c", f"user.email={self._identity[1]}"]
        cfg = _git(self.repo, "config", "user.email")
        if cfg.returncode == 0 and cfg.stdout.strip():
            return []
        return ["-c", "user.name=prompt-writing-bot",
                "-c", "user.email=prompt-writing-bot@aios.local"]

    def commit(self, message: str, paths: list[str] | tuple[str, ...]) -> str:
        """Stage the given paths and commit. Nothing staged -> error.

        Re-runs the foreign-dirt check first: mid-sequence dirt outside the
        write-set aborts the commit touching nothing.
        """
        self.require_held("commit")
        paths = list(paths)
        if not paths:
            raise QueueIntegrityError("commit: no paths declared")
        for rel in paths:
            self._assert_in_write_set(rel)
        check_write_set(self.repo, self.write_set,
                        source="WriterSession.commit",
                        inbox_dir=self.inbox_dir)
        _git(self.repo, "add", "--", *paths, check=True)
        staged = _git(self.repo, "diff", "--cached", "--name-only",
                      check=True).stdout.split()
        if not staged:
            raise QueueIntegrityError(
                f"commit: nothing staged for {paths} (no changes?)")
        _git(self.repo, *self._commit_identity_args(), "commit", "-m",
             message, check=True)
        return _git(self.repo, "rev-parse", "HEAD", check=True).stdout.strip()

    def pull_rebase_push(self) -> dict:
        """pull --rebase then push: 4 attempts, exponential backoff 2s..60s.

        Rebase conflict -> abort, KEEP local commits, never reset/force-push,
        drop 'canonical-divergence', raise RebaseConflictError.
        Push still rejected after all attempts -> drop 'push-failed', raise.
        """
        self.require_held("pull_rebase_push")
        last = None
        for attempt in range(1, RETRY_ATTEMPTS + 1):
            pr = _git(self.repo, "-c", "rebase.autoStash=true", "pull",
                      "--rebase", self.remote, self.branch)
            if pr.returncode != 0:
                in_rebase = any(
                    (self.repo / ".git" / d).exists()
                    for d in ("rebase-merge", "rebase-apply"))
                if in_rebase:
                    _git(self.repo, "rebase", "--abort")
                    head = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
                    drop = fire_failure_sink(
                        SIGNAL_DIVERGENCE,
                        reason="rebase conflict during write-commit-pull-push; "
                               "local commits kept, rebase aborted, nothing "
                               "forced",
                        source="WriterSession.pull_rebase_push",
                        extra={"attempt": attempt,
                               "remote": self.remote, "branch": self.branch,
                               "stderr": pr.stderr.strip()[:600]},
                        canonical=self.repo, inbox_dir=self.inbox_dir)
                    raise RebaseConflictError(
                        f"canonical-divergence: rebase conflict on "
                        f"{self.remote}/{self.branch}; local commit {head[:9]} "
                        f"kept — owner-tier resolution required", drop=drop)
                last = f"pull rc={pr.returncode}: {pr.stderr.strip()[:300]}"
            else:
                ps = _git(self.repo, "push", self.remote, self.branch)
                if ps.returncode == 0:
                    return {"attempts": attempt, "pushed": True}
                last = f"push rc={ps.returncode}: {ps.stderr.strip()[:300]}"
            if attempt < RETRY_ATTEMPTS:
                self._sleep(min(BACKOFF_BASE_S * (2 ** (attempt - 1)),
                                BACKOFF_CAP_S))
        drop = fire_failure_sink(
            "push-failed",
            reason=f"push to {self.remote}/{self.branch} failed after "
                   f"{RETRY_ATTEMPTS} attempts (backoff {BACKOFF_BASE_S}s"
                   f"..{BACKOFF_CAP_S}s); last error: {last}",
            source="WriterSession.pull_rebase_push",
            extra={"remote": self.remote, "branch": self.branch},
            canonical=self.repo, inbox_dir=self.inbox_dir)
        raise PushFailedError(
            f"push failed after {RETRY_ATTEMPTS} attempts: {last}", drop=drop)

    def commit_and_push(self, message: str,
                        paths: list[str] | tuple[str, ...]) -> dict:
        """Atomic write-set commit, then pull --rebase + push with retry."""
        sha = self.commit(message, paths)
        res = self.pull_rebase_push()
        res["commit_sha"] = sha
        return res


def begin_writer_sequence(write_set, *, canonical: str | os.PathLike | None = None,
                          expected_origin: str = EXPECTED_ORIGIN_SUBSTRING,
                          remote: str = "origin", branch: str = "master",
                          lock_path: str | os.PathLike | None = None,
                          inbox_dir: str | os.PathLike | None = None,
                          sleep=time.sleep,
                          identity: tuple[str, str] | None = None,
                          ) -> WriterSession:
    """Open one writer sequence: resolve+verify canonical, acquire the named
    lock ONCE, foreign-dirt check vs the declared write-set, then hand down
    the already-held context. The queue dirs are always part of the effective
    write-set (they belong to this helper). Close with session.release() /
    `with`; if begin itself fails after acquiring, the lock is released.
    """
    if canonical is None:
        repo = resolve_canonical(env=os.environ,
                                 expected_origin=expected_origin,
                                 sink=True, inbox_dir=inbox_dir)
    else:
        try:
            repo = verify_aios_checkout(canonical,
                                        expected_origin=expected_origin)
        except CanonicalUnresolvableError as e:
            drop = fire_failure_sink(
                "canonical-unresolvable",
                reason=f"explicit canonical {canonical!r} failed aios "
                       f"checkout verification: {e}",
                source="begin_writer_sequence",
                canonical=canonical, inbox_dir=inbox_dir)
            raise CanonicalUnresolvableError(str(e), drop=drop) from None
    lock = acquire_lock(repo=repo, lock_path=lock_path,
                        inbox_dir=inbox_dir, sleep=sleep)
    try:
        effective = set(normalize_write_set(write_set))
        effective |= {QUEUE_CONTENT_DIR + "/", QUEUE_STATUS_DIR + "/",
                      QUEUE_DIR + "/"}
        check_write_set(repo, effective, source="begin_writer_sequence",
                        inbox_dir=inbox_dir)
        return WriterSession(repo=repo, lock=lock,
                             write_set=frozenset(effective), remote=remote,
                             branch=branch, inbox_dir=inbox_dir, sleep=sleep,
                             identity=identity)
    except BaseException:
        lock.release()
        raise


# --------------------------------------------------------------------------
# Read-only helpers (no lock; writers never use these for allocation)
# --------------------------------------------------------------------------
def read_queue(*, canonical: str | os.PathLike | None = None,
               statuses: tuple[str, ...] | None = None,
               commit: str = "HEAD",
               expected_origin: str = EXPECTED_ORIGIN_SUBSTRING) -> list[dict]:
    """List queue entries from committed state without taking the lock.
    Read-only convenience for reporters/checkers; writers use
    WriterSession.list_queue."""
    repo = (Path(canonical).expanduser() if canonical is not None
            else resolve_canonical(expected_origin=expected_origin))
    fake = WriterSession(repo=repo, lock=_NullLock(), write_set=frozenset(),
                         remote="origin", branch="master", inbox_dir=None)
    return fake.list_queue(statuses=statuses, commit=commit)


class _NullLock:
    held = False


def health_signals() -> tuple[str, str]:
    """The two named report/escalate health signals (never block capture)."""
    return (SIGNAL_FOREIGN_DIRTY, SIGNAL_DIVERGENCE)


# --------------------------------------------------------------------------
# Self-test (throwaway dirs + local bare repos as fake origin ONLY)
# --------------------------------------------------------------------------
def _selftest(workdir: str | None = None, keep: bool = False) -> list[dict]:
    results: list[dict] = []
    root = Path(tempfile.mkdtemp(prefix="pw-canonical-git-selftest.",
                                 dir=workdir))
    inbox = root / "inbox"
    lockp = root / "locks" / f"{LOCK_NAME}.lock"

    def record(name: str, fn):
        try:
            detail = fn()
            results.append({"name": name, "ok": True, "detail": detail})
        except Exception as e:  # noqa: BLE001 — report, do not crash
            results.append({"name": name, "ok": False,
                            "detail": f"{type(e).__name__}: {e}"})

    def sh(*args, cwd=None):
        p = subprocess.run(["git", *args], cwd=str(cwd) if cwd else None,
                           capture_output=True, text=True,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if p.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)}: {p.stderr[:300]}")
        return p.stdout.strip()

    origin = root / "origin" / "aios.git"   # name passes aios-substring check
    origin.mkdir(parents=True)
    sh("init", "--bare", "-b", "master", str(origin))

    def fresh_clone(name):
        c = root / name
        sh("clone", "-q", str(origin), str(c))
        sh("config", "user.email", "selftest@aios.local", cwd=c)
        sh("config", "user.name", "selftest", cwd=c)
        return c

    seed = fresh_clone("seed")
    sh("checkout", "-q", "-b", "master", cwd=seed)
    (seed / "README.md").write_text("# aios fake\n")
    sh("add", ".", cwd=seed)
    sh("commit", "-q", "-m", "seed", cwd=seed)
    sh("push", "-q", "origin", "master", cwd=seed)

    # 1. resolution + verification
    def t_resolve():
        ok = verify_aios_checkout(seed, expected_origin="aios")
        try:
            verify_aios_checkout(seed, expected_origin="no-such-repo")
        except CanonicalUnresolvableError:
            return f"verified {ok.name}; wrong-origin rejected"
        raise AssertionError("wrong-origin checkout was accepted")
    record("verify_aios_checkout", t_resolve)

    def t_unresolvable():
        try:
            resolve_canonical(env={CANONICAL_ENV: str(root / "nope")},
                              sink=True, inbox_dir=inbox)
        except CanonicalUnresolvableError as e:
            assert e.drop and e.drop.exists()
            return f"raised + inbox drop {e.drop.name}"
        raise AssertionError("unresolvable canonical did not raise")
    record("canonical_unresolvable_sink", t_unresolvable)

    # 2. capture pair lands; seq allocates vs committed state
    w1 = fresh_clone("w1")

    def t_capture():
        with begin_writer_sequence([], canonical=w1, lock_path=lockp,
                                   inbox_dir=inbox) as s:
            seq = s.allocate_seq()
            assert seq == 1, seq
            cp, sp = s.write_entry(seq, "# lesson one\n",
                                   {"status": "queued",
                                    "capture_id": next_capture_id()})
            res = s.commit_and_push(
                f"prompt-writing: capture {cp}", [cp, sp])
        assert res["pushed"] and res["commit_sha"]
        remote_head = sh("rev-parse", "master", cwd=origin)
        assert remote_head == res["commit_sha"]
        ls = sh("ls-tree", "-r", "--name-only", "master", "--",
                QUEUE_CONTENT_DIR, QUEUE_STATUS_DIR, cwd=origin)
        assert len(ls.splitlines()) == 2, ls
        return f"seq 1 pair committed+pushed ({res['commit_sha'][:9]})"
    record("capture_pair_atomic_commit_and_push", t_capture)

    # 3. concurrent captures -> distinct seqs, each lands exactly once
    w2, w3 = fresh_clone("w2"), fresh_clone("w3")

    def t_concurrent():
        def grab(clone, tag):
            with begin_writer_sequence([], canonical=clone, lock_path=lockp,
                                       inbox_dir=inbox) as s:
                seq = s.allocate_seq()
                cp, sp = s.write_entry(seq, f"# lesson {tag}\n",
                                       {"status": "queued"})
                s.commit_and_push(f"prompt-writing: capture {tag}", [cp, sp])
                return seq
        with ThreadPoolExecutor(max_workers=2) as ex:
            futs = [ex.submit(grab, w2, "A"), ex.submit(grab, w3, "B")]
            seqs = sorted(f.result() for f in futs)
        ls = sh("ls-tree", "-r", "--name-only", "master", "--",
                QUEUE_CONTENT_DIR, QUEUE_STATUS_DIR, cwd=origin)
        contents = [l for l in ls.splitlines() if l.endswith(CONTENT_SUFFIX)]
        assert seqs == [2, 3], seqs
        assert len(contents) == 3, contents
        return f"concurrent seqs {seqs}; 3 content blobs on origin"
    record("concurrent_capture_exactly_once", t_concurrent)

    # 4. foreign-dirty aborts touching nothing + drop + lock released
    w4 = fresh_clone("w4")

    def t_foreign():
        (w4 / "foreign.txt").write_text("not mine\n")
        before = sh("rev-parse", "HEAD", cwd=w4)
        try:
            begin_writer_sequence(["prompt-writing/references/x.md"],
                                  canonical=w4, lock_path=lockp,
                                  inbox_dir=inbox)
        except ForeignDirtyError as e:
            assert e.drop and "foreign.txt" in e.foreign
            assert sh("rev-parse", "HEAD", cwd=w4) == before
            drops = [f for f in inbox.iterdir()
                     if "foreign" in f.read_text()]
            assert drops, "no foreign-dirty inbox drop"
            # lock must be released: re-acquire proves it
            ctx = acquire_lock(lock_path=lockp, inbox_dir=inbox)
            ctx.release()
            return "aborted touching nothing; drop + lock released"
        raise AssertionError("foreign dirt was not rejected")
    record("foreign_dirty_abort", t_foreign)

    # 5. push contention: other writer pushes first -> rebase + retry wins
    w5 = fresh_clone("w5")

    def t_push_contention():
        other = fresh_clone("other")
        (other / "doc.md").write_text("from other\n")
        sh("add", ".", cwd=other)
        sh("commit", "-q", "-m", "other wins race", cwd=other)
        sh("push", "-q", "origin", "master", cwd=other)
        with begin_writer_sequence(["doc-b.md"], canonical=w5,
                                   lock_path=lockp, inbox_dir=inbox) as s:
            s.write_path("doc-b.md", "from writer\n")
            res = s.commit_and_push("writer commit", ["doc-b.md"])
        remote_log = sh("log", "--oneline", "master", cwd=origin)
        assert "other wins race" in remote_log and "writer commit" in remote_log
        return f"rebased over competing push (attempts={res['attempts']})"
    record("push_contention_rebase_retry", t_push_contention)

    # 6. rebase conflict -> divergence drop, local commits kept, no force
    w6 = fresh_clone("w6")

    def t_divergence():
        (w6 / "contested.md").write_text("base\n")
        sh("add", ".", cwd=w6)
        sh("commit", "-q", "-m", "base", cwd=w6)
        sh("push", "-q", "origin", "master", cwd=w6)
        other = fresh_clone("other2")
        (other / "contested.md").write_text("REMOTE version\n")
        sh("commit", "-aqm", "remote edit", cwd=other)
        sh("push", "-q", "origin", "master", cwd=other)
        with begin_writer_sequence(["contested.md"], canonical=w6,
                                   lock_path=lockp, inbox_dir=inbox) as s:
            s.write_path("contested.md", "LOCAL version\n")
            try:
                s.commit_and_push("local edit", ["contested.md"])
            except RebaseConflictError as e:
                assert e.drop and "divergence" in e.drop.read_text()
                assert not (w6 / ".git" / "rebase-merge").exists()
                ahead = sh("rev-list", "--count",
                           f"origin/master..master", cwd=w6).strip()
                remote_head_file = sh("show", "master:contested.md",
                                      cwd=origin)
                assert int(ahead) == 1, ahead
                assert remote_head_file == "REMOTE version"
                return "kept local commit, aborted rebase, divergence drop"
        raise AssertionError("divergence was not detected")
    record("rebase_conflict_divergence", t_divergence)

    # 7. lock exhaustion (held by ANOTHER process/thread) -> drop + raise
    def t_lock_exhaustion():
        holder = acquire_lock(lock_path=lockp, inbox_dir=inbox)
        outcome = {}

        def contend():
            try:
                acquire_lock(lock_path=lockp, inbox_dir=inbox,
                             sleep=lambda s: None)
                outcome["err"] = None
            except LockExhaustedError as e:
                outcome["err"] = e
        th = threading.Thread(target=contend)
        th.start()
        th.join()
        holder.release()
        e = outcome.get("err")
        if e is None:
            raise AssertionError("lock exhaustion not raised")
        assert e.drop and "lock-exhausted" in e.drop.read_text()
        return "4 attempts exhausted across processes; drop made"
    record("lock_exhaustion_sink", t_lock_exhaustion)

    # 8. re-acquire inside held sequence raises
    def t_reacquire_guard():
        ctx = acquire_lock(lock_path=lockp, inbox_dir=inbox)
        try:
            acquire_lock(lock_path=lockp, inbox_dir=inbox,
                         sleep=lambda s: None)
        except LockNotHeldError:
            return "re-acquire inside held sequence rejected"
        finally:
            ctx.release()
        raise AssertionError("re-acquire was allowed")
    record("no_reacquire_inside_sequence", t_reacquire_guard)

    # 9. unheld context rejected by helpers
    def t_unheld():
        ctx = acquire_lock(lock_path=lockp, inbox_dir=inbox)
        ctx.release()
        try:
            allocate_next_seq(ctx, w1)
        except LockNotHeldError:
            return "allocate_next_seq rejected released context"
        raise AssertionError("unheld context accepted")
    record("helpers_reject_unheld_context", t_unheld)

    # 10. immutable content + status transitions
    def t_immutability_and_status():
        with begin_writer_sequence([], canonical=w1, lock_path=lockp,
                                   inbox_dir=inbox) as s:
            my_seq = s.allocate_seq()
            s.write_entry(my_seq, "# imm\n", {"status": "queued"})
            try:
                s.write_entry(my_seq, "# rewritten\n", {"status": "queued"})
            except QueueIntegrityError:
                pass
            else:
                raise AssertionError("content overwrite allowed")
            s.commit_and_push("prompt-writing: capture imm",
                              list(paths_for_seq(my_seq)))
        with begin_writer_sequence([], canonical=w1, lock_path=lockp,
                                   inbox_dir=inbox) as s2:
            try:
                s2.write_status(my_seq, "bogus")
            except InvalidStatusError:
                pass
            else:
                raise AssertionError("invalid status accepted")
            s2.write_status(my_seq, "approved-pending-apply")
            try:
                s2.write_status(my_seq, "queued")  # late re-flip is illegal
            except InvalidStatusTransitionError:
                pass
            else:
                raise AssertionError("approved-pending-apply->queued allowed")
            s2.write_status(my_seq, "escalated")   # non-terminal hold
            s2.write_status(my_seq, "queued")      # re-admitted every fire
            s2.commit_and_push("prompt-writing: status",
                               [paths_for_seq(my_seq)[1]])
        with begin_writer_sequence([], canonical=w1, lock_path=lockp,
                                   inbox_dir=inbox) as s3:
            s3.write_status(my_seq, "applied")
            s3.commit_and_push("prompt-writing: apply",
                               [paths_for_seq(my_seq)[1]])
        with begin_writer_sequence([], canonical=w1, lock_path=lockp,
                                   inbox_dir=inbox) as s4:
            try:
                s4.write_status(my_seq, "queued")  # applied is terminal
            except InvalidStatusTransitionError:
                pass
            else:
                raise AssertionError("applied->queued allowed")
        entry = [e for e in read_queue(canonical=w1)
                 if e["seq"] == my_seq][0]
        assert entry["status"] == "applied"
        return (f"immutable content enforced; flip-once + escalation "
                f"round-trip + terminal guard (seq {my_seq})")
    record("immutable_content_and_status_machine", t_immutability_and_status)

    # 11. import side effects (subprocess with a pristine fake HOME)
    def t_import_purity():
        fake_home = root / "fakehome"
        fake_home.mkdir()
        p = subprocess.run(
            [sys.executable, "-c",
             "import canonical_git, os, pathlib;"
             "assert not pathlib.Path(os.path.expanduser('~/.hermes')).exists(),"
             " 'import must not create anything'"],
            cwd=str(Path(__file__).parent), capture_output=True, text=True,
            env={**os.environ, "HOME": str(fake_home),
                 "PYTHONDONTWRITEBYTECODE": "1"})
        if p.returncode != 0:
            raise AssertionError(p.stderr[-200:])
        leftovers = [q for q in fake_home.iterdir()]
        assert not leftovers, leftovers
        return "import created no dirs/files"
    record("import_side_effect_free", t_import_purity)

    if not keep:
        shutil.rmtree(root, ignore_errors=True)
    return results


# --------------------------------------------------------------------------
# Thin CLI
# --------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Shared canonical git-write helper for the prompt-writing "
                    "learning loop (queue reads + diagnostics; writes go "
                    "through the Python API).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("resolve", help="print resolved canonical + state as JSON")

    p_q = sub.add_parser("queue-list", help="list queue entries (committed)")
    p_q.add_argument("--statuses", nargs="*", choices=list(QUEUE_STATUSES))
    p_q.add_argument("--commit", default="HEAD")

    p_p = sub.add_parser("probe", help="report foreign dirty paths")
    p_p.add_argument("--write-set", action="append", default=[])

    p_s = sub.add_parser("selftest", help="throwaway-dir smoke scenarios")
    p_s.add_argument("--workdir", default=None)
    p_s.add_argument("--keep", action="store_true",
                     help="keep the temp sandbox for inspection")

    args = ap.parse_args(argv)

    if args.cmd == "resolve":
        try:
            repo = resolve_canonical()
        except CanonicalGitError as e:
            print(json.dumps({"ok": False, "failure": e.failure,
                              "error": str(e)}))
            return 3
        head = _git(repo, "rev-parse", "HEAD").stdout.strip()
        branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        origin = _git(repo, "remote", "get-url", "origin").stdout.strip()
        print(json.dumps({"ok": True, "canonical": str(repo),
                          "head": head, "branch": branch, "origin": origin,
                          "dirty": dirty_paths(repo),
                          "queue_committed_max_seq":
                              committed_max_seq(repo)}))
        return 0

    if args.cmd == "queue-list":
        try:
            entries = read_queue(statuses=args.statuses, commit=args.commit)
        except CanonicalGitError as e:
            print(json.dumps({"ok": False, "failure": e.failure,
                              "error": str(e)}))
            return 3
        print(json.dumps({"ok": True, "entries": entries}, indent=2))
        return 0

    if args.cmd == "probe":
        try:
            repo = resolve_canonical()
        except CanonicalGitError as e:
            print(json.dumps({"ok": False, "failure": e.failure,
                              "error": str(e)}))
            return 3
        foreign = check_write_set(repo, args.write_set, fire=False)
        print(json.dumps({"ok": True, "canonical": str(repo),
                          "write_set": sorted(normalize_write_set(
                              args.write_set)),
                          "foreign": foreign}))
        return 3 if foreign else 0

    if args.cmd == "selftest":
        results = _selftest(args.workdir, args.keep)
        print(json.dumps({"ok": all(r["ok"] for r in results),
                          "results": results}, indent=2))
        return 0 if all(r["ok"] for r in results) else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
