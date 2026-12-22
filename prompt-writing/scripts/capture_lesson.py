#!/usr/bin/env python3
"""capture_lesson.py — manual/session capture: the FIRST capture channel.

Validates field-lesson evidence (a run/session reference) or sweep-entry
provenance (a dated allow-listed source row), allocates a queue seq INSIDE
the aios-canonical-git lock, writes the immutable content + status pair
atomically, commits, pulls --rebase and pushes. On final push failure,
unresolvable canonical, lock exhaustion or a foreign-dirty abort it re-drops
the COMPLETE content+status payload — tagged with the unique capture id —
into the out-of-repo inbox ~/.hermes/prompt-writing-inbox/ and exits
non-fatally (exit 4). Foreign-dirty aborts additionally fire the
canonical-foreign-dirty signal (the shared helper drops that named failure
before anything is touched).

Scripts NEVER post to Telegram and NEVER call an LLM.

This module is also the shared entry-format library for the loop:
sweep_sources.py and drain_queue.py import build_entry_content /
parse_entry_content / parse_allowlist / tier_for / write_queue_entry.
Batch E inbox ingestion must reuse build_entry_content + write_queue_entry.

Entry content file = markdown body + one machine-readable metadata block:

    <!-- PW-ENTRY
    { ...json... }
    PW-ENTRY -->

CLI:
  capture_lesson.py lesson --run REF [--session REF] (--text TEXT | --text-file P)
      [--title T] [--target REL] [--action add-entry|skill-rule]
      [--source-url U --access-date D] [--corroborate U]... [--churn-note S]
      [--keywords w]... [--json]
  capture_lesson.py sweep-entry --source-url U --access-date D
      (--text TEXT | --text-file P) [--title T] [--target REL]
      [--keywords w]... [--json]
  capture_lesson.py show --seq N [--json]     # parsed entry + target excerpt

Exit codes: 0 captured+pushed | 2 usage/validation | 4 payload dropped to
inbox (non-fatal) | 1 unexpected error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canonical_git as cg  # noqa: E402  (shared helper; never reimplement)

SCRIPT = "capture_lesson.py"
SKILL_ROOT = "prompt-writing"
ALLOWLIST_REL = f"{SKILL_ROOT}/references/source-allowlist.md"
SKILL_MD_REL = f"{SKILL_ROOT}/SKILL.md"
ANNEX_REL = f"{SKILL_ROOT}/references/vendor-annex.md"

OWNER_TARGETS = {
    SKILL_MD_REL,
    ALLOWLIST_REL,
    f"{SKILL_ROOT}/references/learning-loop.md",
}
AUTONOMOUS_REF_PREFIXES = (f"{SKILL_ROOT}/references/",)
OWNER_ACTIONS = {"allowlist-edit", "skill-rule", "structure"}

STAMP_SEP = "\u00b7 accessed"  # "· accessed"
ENTRY_BLOCK_RE = re.compile(
    r"<!--\s*PW-ENTRY\s*(\{.*?\})\s*PW-ENTRY\s*-->", re.DOTALL)
STAMP_RE = re.compile(r"\[(https?://[^\s\]]+)\s+·\s+accessed\s+"
                      r"(\d{4}-\d{2}-\d{2})\]")
FIELD_STAMP_RE = re.compile(r"\[((?:run|session):[^\s\]]+)\s+·\s+accessed\s+"
                            r"(\d{4}-\d{2}-\d{2})\]")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Deterministic negative-phrasing markers (lessons must be positive
# requirements; see learning-loop.md rule 7).
NEGATIVE_RE = re.compile(
    r"\b(do not|don't|dont|never|avoid|must not|should not|won't|cannot|"
    r"no matter what|nevertheless)\b", re.IGNORECASE)

_MULTI_PART_TLDS = {
    "co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "net.au", "org.au",
    "co.jp", "com.br", "co.nz", "com.sg", "com.hk", "com.tw", "co.kr",
    "com.mx", "co.za", "com.cn", "co.in",
}


# ---------------------------------------------------------------------------
# allow-list + stamp parsing (shared with sweep/drain)
# ---------------------------------------------------------------------------
def parse_allowlist(text: str) -> list[dict]:
    """Parse the 12-row table of references/source-allowlist.md."""
    rows = []
    for line in text.splitlines():
        m = re.match(r"^\|\s*(\d+)\s*\|\s*(\S+)\s*\|\s*(\w+)\s*\|\s*"
                     r"(\d{4}-\d{2}-\d{2})\s*\|\s*(\w+)\s*\|(.*)$", line)
        if m and m.group(2).startswith(("http://", "https://")):
            rows.append({
                "n": int(m.group(1)),
                "url": m.group(2),
                "publisher_type": m.group(3),
                "access_date": m.group(4),
                "status": m.group(5),
                "note": m.group(6).strip(),
            })
    return rows


def active_rows(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r["status"] == "active"]


def registrable_domain(url: str) -> str:
    """Naive registrable domain of a URL (deterministic corroboration rule)."""
    m = re.match(r"https?://([^/]+)", url.strip())
    host = (m.group(1) if m else url.strip()).lower().split(":")[0]
    labels = [p for p in host.split(".") if p]
    if not labels:
        return host
    if labels[-2:] and ".".join(labels[-2:]) in _MULTI_PART_TLDS and len(labels) >= 3:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


def is_dated(value: str | None) -> bool:
    if not value or not DATE_RE.match(value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# tier rules (target file decides autonomy; learning-loop.md §tiers)
# ---------------------------------------------------------------------------
def tier_for(target: str, action: str = "add-entry") -> str:
    """reference/annex tiers apply autonomously; owner tier goes to the gate."""
    if target in OWNER_TARGETS or action in OWNER_ACTIONS:
        return "owner"
    if target == ANNEX_REL:
        return "annex"
    if target.startswith(AUTONOMOUS_REF_PREFIXES):
        return "reference"
    return "owner"


# ---------------------------------------------------------------------------
# entry metadata block (immutable content file)
# ---------------------------------------------------------------------------
def build_meta(*, kind: str, action: str, target: str,
               entry_text: str, source: dict | None = None,
               run_ref: str | None = None, session_ref: str | None = None,
               corroborate: list[str] | None = None,
               keywords: list[str] | None = None,
               section: str | None = None,
               title: str | None = None,
               revision_context: dict | None = None,
               needs_judgment: bool = False,
               source_script: str = SCRIPT,
               origin: dict | None = None) -> dict:
    """Assemble the machine-readable entry metadata (validated shape)."""
    if kind not in ("field-lesson", "sweep-new", "revision"):
        raise ValueError(f"bad entry kind {kind!r}")
    if action not in ("add-entry", "restamp", "demote-to-annex", "retire",
                      "allowlist-edit", "skill-rule", "structure"):
        raise ValueError(f"bad entry action {action!r}")
    meta = {
        "kind": kind,
        "action": action,
        "target": target,
        "tier": tier_for(target, "skill-rule" if action == "skill-rule"
                         else action),
        "entry_text": entry_text.strip(),
        "keywords": [k.lower() for k in (keywords or [])],
        "source": source,
        "run_ref": run_ref,
        "session_ref": session_ref,
        "corroboration": list(corroborate or []),
        "section": section,
        "title": title or entry_text.strip().split("\n")[0][:72],
        "revision_context": revision_context,
        "needs_judgment": bool(needs_judgment),
        "origin": origin or {},
        "source_script": source_script,
        "captured_utc": datetime.now(timezone.utc).isoformat(),
    }
    return meta


def build_entry_content(meta: dict, body: str | None = None) -> str:
    """Render the immutable content file: metadata block + human body."""
    block = json.dumps(meta, indent=2, sort_keys=True)
    text = body if body is not None else (
        f"# {meta['title']}\n\n{meta['entry_text']}\n")
    text = text.rstrip("\n") + "\n"
    return f"<!-- PW-ENTRY\n{block}\nPW-ENTRY -->\n\n{text}"


def parse_entry_content(text: str) -> tuple[dict | None, str]:
    """Split a content file into (meta|None, human body)."""
    m = ENTRY_BLOCK_RE.search(text or "")
    if not m:
        return None, text or ""
    try:
        meta = json.loads(m.group(1))
    except json.JSONDecodeError:
        return None, text or ""
    body = ENTRY_BLOCK_RE.sub("", text, count=1).strip("\n")
    return meta, body


# ---------------------------------------------------------------------------
# committed-state reads / listings via the shared helper (never raw git)
# ---------------------------------------------------------------------------
def _reader(repo: Path) -> cg.WriterSession:
    return cg.WriterSession(repo=Path(repo), lock=cg._NullLock(),  # type: ignore[arg-type]
                            write_set=frozenset(), remote="origin",
                            branch="master", inbox_dir=None)


def committed_read(repo, rel: str, commit: str = "HEAD") -> str | None:
    """Read a committed file without taking the lock (helper plumbing)."""
    return _reader(repo).read_committed(rel, commit)


def committed_ls(repo, prefix: str, commit: str = "HEAD") -> list[str]:
    """List committed blobs under a repo-relative prefix (helper plumbing)."""
    r = cg._git(Path(repo), "ls-tree", "-r", "--name-only", commit, "--",
                prefix)
    if r.returncode != 0:
        return []
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def resolve_repo(cli_canonical: str | None) -> Path:
    if cli_canonical:
        return cg.verify_aios_checkout(cli_canonical)
    return cg.resolve_canonical(env=dict(os.environ))  # type: ignore[arg-type]


def load_allowlist(repo) -> list[dict]:
    text = committed_read(repo, ALLOWLIST_REL)
    if text is None:
        raise cg.CanonicalUnresolvableError(
            f"allow-list {ALLOWLIST_REL} not found in committed state")
    return parse_allowlist(text)


# ---------------------------------------------------------------------------
# stamp helpers (drain builds stamps on apply; sweep scans stamped entries)
# ---------------------------------------------------------------------------
def stamp_line(meta: dict) -> str:
    """The bracketed stamp an applied entry carries, per allow-list rules."""
    parts = []
    src = meta.get("source") or {}
    if src.get("url"):
        parts.append(f"[{src['url']} {STAMP_SEP} {src['access_date']}]")
    if meta.get("run_ref"):
        parts.append(f"[run:{meta['run_ref']} {STAMP_SEP} "
                     f"{src.get('access_date') or today()}]")
    if meta.get("session_ref") and not meta.get("run_ref"):
        parts.append(f"[session:{meta['session_ref']} {STAMP_SEP} "
                     f"{src.get('access_date') or today()}]")
    return " \u00b7 ".join(parts)


def entry_markdown_line(meta: dict) -> str:
    stamp = stamp_line(meta)
    body = " ".join(meta["entry_text"].split())
    churn = (meta.get("source") or {}).get("churn_note")
    line = f"- {body}." if not body.endswith((".", "!", "?")) else f"- {body}"
    if stamp:
        line = f"{line} {stamp}"
    if churn:
        line = f"{line}\n  Churn note: {churn}"
    return line


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------
def _safe_rows(args) -> list[dict] | None:
    """Allow-list rows from committed state, or None when canonical/allow-list
    is unreadable — capture then defers stamp validation to the queue write,
    which sinks the full payload into the inbox on canonical failure."""
    try:
        return load_allowlist(resolve_repo(args.canonical))
    except cg.CanonicalGitError:
        return None


def validate_lesson(args, rows: list[dict] | None) -> tuple[dict, list[str]]:
    """Field-lesson capture: evidence = run/session reference (or dated URL)."""
    problems = []
    entry_text = _read_text(args)
    if not entry_text or not entry_text.strip():
        problems.append("lesson text is empty")
    if not (args.run or args.session):
        problems.append("field lesson requires --run or --session evidence")
    source = None
    if args.source_url:
        if rows is None:
            source = {"url": args.source_url, "publisher_type": "unknown",
                      "access_date": args.access_date or "",
                      "churn_note": args.churn_note,
                      "allowlist_check": "deferred"}
        else:
            row = next((r for r in active_rows(rows)
                        if r["url"] == args.source_url), None)
            if row is None:
                problems.append(f"--source-url {args.source_url!r} is not an "
                                f"active allow-list row")
            elif not is_dated(args.access_date):
                problems.append("--access-date must be a real YYYY-MM-DD date")
            else:
                source = {"url": row["url"],
                          "publisher_type": row["publisher_type"],
                          "access_date": args.access_date,
                          "churn_note": args.churn_note}
    elif not is_dated(args.access_date or today()):
        problems.append("field stamp needs a valid --access-date")
    target = args.target or f"{SKILL_ROOT}/references/techniques.md"
    action = "skill-rule" if args.action == "skill-rule" else "add-entry"
    if action == "skill-rule" and args.corroborate and rows is not None:
        doms = {registrable_domain(u) for u in args.corroborate}
        academic = [r for r in active_rows(rows)
                    if r["publisher_type"] == "academic"
                    and any(registrable_domain(u) == registrable_domain(r["url"])
                            for u in args.corroborate)]
        if len(doms) < 2 and not academic:
            problems.append("SKILL.md rule needs two independent registrable "
                            "domains or one academic-basis row "
                            "(learning-loop.md)")
    needs_judgment = bool(NEGATIVE_RE.search(entry_text or "")) or \
        action == "skill-rule"
    meta = build_meta(
        kind="field-lesson", action=action, target=target,
        entry_text=entry_text or "", source=source, run_ref=args.run,
        session_ref=args.session, corroborate=args.corroborate,
        keywords=args.keywords or [], section=args.section,
        title=args.title, needs_judgment=needs_judgment,
        origin={"channel": "manual/session capture"})
    return meta, problems


def validate_sweep_entry(args, rows: list[dict] | None) -> tuple[dict, list[str]]:
    """Sweep-entry capture: provenance = dated active allow-list row."""
    problems = []
    entry_text = _read_text(args)
    if not entry_text or not entry_text.strip():
        problems.append("entry text is empty")
    if not args.source_url:
        problems.append("sweep-entry requires --source-url")
    if not is_dated(args.access_date):
        problems.append("sweep-entry requires a dated --access-date")
    source = None
    if args.source_url and is_dated(args.access_date):
        if rows is None:
            source = {"url": args.source_url, "publisher_type": "unknown",
                      "access_date": args.access_date,
                      "churn_note": args.churn_note,
                      "allowlist_check": "deferred"}
        else:
            row = next((r for r in active_rows(rows)
                        if r["url"] == args.source_url), None)
            if row is None:
                problems.append(f"--source-url {args.source_url!r} is not an "
                                f"active allow-list row (new sources enter only "
                                f"through a queued owner-approved row edit)")
            else:
                source = {"url": row["url"],
                          "publisher_type": row["publisher_type"],
                          "access_date": args.access_date,
                          "churn_note": args.churn_note}
    target = args.target or (
        ANNEX_REL if (source or {}).get("publisher_type") == "vendor_doc_hub"
        else f"{SKILL_ROOT}/references/techniques.md")
    meta = build_meta(
        kind="sweep-new", action="add-entry", target=target,
        entry_text=entry_text or "", source=source,
        keywords=args.keywords or [], section=args.section,
        title=args.title, needs_judgment=True,
        origin={"channel": "web sweep entry (re-read of allow-listed source)"})
    return meta, problems


def _read_text(args) -> str:
    if getattr(args, "text", None):
        return args.text
    if getattr(args, "text_file", None):
        return Path(args.text_file).expanduser().read_text(encoding="utf-8")
    return ""


# ---------------------------------------------------------------------------
# the writer: seq in-lock, atomic pair write, commit, pull --rebase, push;
# terminal failure => full payload re-drop into the inbox, non-fatal exit.
# ---------------------------------------------------------------------------
def write_queue_entry(*, meta: dict, body: str | None = None, canonical=None,
                      lock_path=None, inbox_dir=None,
                      source_script: str = SCRIPT) -> dict:
    """Queue one entry exactly once; inbox re-drop on terminal failure."""
    capture_id = cg.next_capture_id()
    content = build_entry_content(meta, body)
    status = {
        "status": "queued",
        "capture_id": capture_id,
        "kind": meta["kind"],
        "action": meta["action"],
        "target": meta["target"],
        "tier": meta["tier"],
        "needs_judgment": meta["needs_judgment"],
        "source_script": source_script,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    payload = {"content": content, "status": status,
               "target": meta["target"], "tier": meta["tier"],
               "action": meta["action"], "kind": meta["kind"]}
    seq = content_rel = status_rel = res = None
    try:
        with cg.begin_writer_sequence([meta["target"]], canonical=canonical,
                                      lock_path=lock_path,
                                      inbox_dir=inbox_dir) as s:
            seq = s.allocate_seq()
            status["seq"] = seq
            content_rel, status_rel = s.write_entry(seq, content, status)
            res = s.commit_and_push(f"prompt-writing: capture {seq}",
                                    [content_rel, status_rel])
        assert seq is not None and res is not None
        return {"result": "committed", "seq": seq,
                "capture_id": capture_id, "content_path": content_rel,
                "status_path": status_rel, "commit_sha": res["commit_sha"],
                "pushed": res["pushed"], "attempts": res["attempts"]}
    except cg.CanonicalGitError as e:
        failure = getattr(e, "failure", "capture-failed")
        foreign = list(getattr(e, "foreign", []) or [])
        drop = cg.fire_failure_sink(
            failure, payload=payload, reason=str(e)[:800],
            source=source_script,
            extra={"capture_id": capture_id, "re_drop": True,
                   **({"foreign_paths": foreign} if foreign else {})},
            canonical=str(canonical) if canonical else None,
            inbox_dir=inbox_dir)
        return {"result": "inbox-drop", "failure": failure,
                "capture_id": capture_id, "drop": str(drop),
                "foreign": foreign}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _common(p):
    p.add_argument("--canonical", help="override canonical checkout "
                   "(default: AIOS_CANONICAL_CHECKOUT, then fixed fallback)")
    p.add_argument("--lock-path", help="test override: lock file path")
    p.add_argument("--inbox-dir", help="test override: inbox dir")
    p.add_argument("--json", action="store_true", help="machine-readable JSON")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="capture_lesson.py",
        description="Manual/session capture — the first capture channel of "
                    "the prompt-writing learning loop.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("lesson", help="capture a field lesson (run/session "
                       "reference required)")
    p.add_argument("--run", help="run reference (evidence)")
    p.add_argument("--session", help="session reference (evidence)")
    p.add_argument("--text")
    p.add_argument("--text-file")
    p.add_argument("--title")
    p.add_argument("--target", help="repo-relative target file "
                   "(default references/techniques.md)")
    p.add_argument("--action", choices=["add-entry", "skill-rule"],
                   default="add-entry")
    p.add_argument("--section", help="heading to insert under on apply")
    p.add_argument("--source-url", help="optional allow-listed corroboration")
    p.add_argument("--access-date")
    p.add_argument("--corroborate", action="append",
                   help="allow-listed URL corroborating a SKILL.md rule")
    p.add_argument("--keywords", nargs="*")
    p.add_argument("--churn-note")
    _common(p)

    p = sub.add_parser("sweep-entry", help="capture a sweep candidate with "
                       "dated allow-list provenance")
    p.add_argument("--source-url", required=True)
    p.add_argument("--access-date", required=True)
    p.add_argument("--text")
    p.add_argument("--text-file")
    p.add_argument("--title")
    p.add_argument("--target")
    p.add_argument("--section")
    p.add_argument("--keywords", nargs="*")
    p.add_argument("--churn-note")
    _common(p)

    p = sub.add_parser("show", help="print a queue entry's parsed metadata")
    p.add_argument("--seq", type=int, required=True)
    _common(p)

    args = ap.parse_args(argv)

    if args.cmd == "lesson":
        meta, problems = validate_lesson(args, _safe_rows(args))
    elif args.cmd == "sweep-entry":
        meta, problems = validate_sweep_entry(args, _safe_rows(args))
    elif args.cmd == "show":
        return _show(args)
    else:  # pragma: no cover — argparse enforces
        return 2

    if problems:
        print(json.dumps({"result": "validation-error",
                          "problems": problems}, indent=2))
        return 2
    res = write_queue_entry(meta=meta, canonical=args.canonical,
                            lock_path=args.lock_path,
                            inbox_dir=args.inbox_dir)
    print(json.dumps(res, indent=2))
    return 0 if res["result"] == "committed" else 4


def _show(args) -> int:
    try:
        repo = resolve_repo(args.canonical)
    except cg.CanonicalGitError as e:
        print(json.dumps({"error": str(e)}))
        return 3
    entries = cg.read_queue(canonical=repo)
    item = next((it for it in entries if it["seq"] == args.seq), None)
    if not item:
        print(json.dumps({"error": f"seq {args.seq} not in committed queue"}))
        return 2
    content = committed_read(repo, item["content_path"]) \
        if item.get("content_path") else None
    meta, body = parse_entry_content(content or "")
    target_text = committed_read(repo, meta["target"]) if meta \
        and meta.get("target") else None
    out = {"seq": item["seq"], "status": item["status"],
           "queue_entry": item.get("entry"), "meta": meta, "body": body,
           "target_exists": target_text is not None,
           "target_lines": len(target_text.splitlines())
           if target_text else None}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
