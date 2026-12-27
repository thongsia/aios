"""Throwaway sandbox harness for the prompt-writing loop tests.

Every test runs against a private copy of the canonical repo under the
scratch dir (TMPDIR) with a FAKE LOCAL BARE origin — never
github.com/thongsia/aios — and every external state path (locks, inbox,
sweep cache, drain state) is redirected into that sandbox via the helper's
documented env overrides (AIOS_CANONICAL_CHECKOUT / AIOS_PW_LOCK_DIR /
AIOS_PW_INBOX_DIR / AIOS_PW_SWEEP_CACHE_DIR / AIOS_PW_DRAIN_STATE_DIR) or
the documented CLI overrides (--canonical / --lock-path / --inbox-dir).
HOME is sandboxed too, so the real ~/.hermes/** dirs are never touched.

Git runs via subprocess (kakis/scripts house style); stdlib only.
"""
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# NEVER leave .pyc behind in the real repo/scripts dir.
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

REAL_REPO = Path(os.environ.get(
    "PW_TESTS_REPO", os.path.expanduser("~/workspace/refs/aios"))).resolve()
SCRIPTS_DIR = REAL_REPO / "prompt-writing" / "scripts"
SKILL_MD_REL = "prompt-writing/SKILL.md"
README_REL = "README.md"
QUEUE_CONTENT_REL = "prompt-writing/queue/captures"
QUEUE_STATUS_REL = "prompt-writing/queue/status"

sys.path.insert(0, str(SCRIPTS_DIR))
import canonical_git as cg  # noqa: E402  (import-side-effect-free, verified by batch C selftest)

# Proven allow-list rows (source-allowlist.md rows 3/6/7/8, all active).
URL_VENDOR = "https://platform.openai.com/docs/guides/prompt-engineering"   # row 3 vendor_doc_hub
URL_GUIDE = "https://promptingguide.ai"                                     # row 6 practitioner
URL_ARXIV_A = "https://arxiv.org/abs/2302.11382"                            # row 7 academic
URL_ARXIV_B = "https://arxiv.org/abs/2406.06608"                            # row 8 academic

# Field-tested entry texts (same texts batch D used for clean admission).
TEXT_REF = ("Prefer a single measurable acceptance target over vague "
            "quality adjectives.")
TEXT_RULE = "State the measurable acceptance target inside the prompt itself."
TEXT_ANNEX = "Attach the failing artifact verbatim to every debugging prompt."
TEXT_EXTRA = "Pin the model snapshot before comparing prompt versions."


def now_utc():
    return datetime.now(timezone.utc)


def iso(dt=None):
    return (dt or now_utc()).isoformat()


def banned_literal():
    """The do-not-cite arXiv ID, ASSEMBLED AT RUNTIME (never stored as a
    contiguous literal in any repo file — batch E invariant)."""
    return "2303" + "." + "12014"


class LoopSandbox:
    """One private world: repo copy + fake bare origin + redirected state."""

    def __init__(self, tag="t", align_readme=False, seed_stamps=False):
        root = os.environ.get("TMPDIR") or tempfile.gettempdir()
        self.root = Path(tempfile.mkdtemp(prefix=f"pw-tests-{tag}-", dir=root))
        self.repo = self.root / "aios"
        self.origin = self.root / "origin.aios.git"
        self.home = self.root / "home"
        self.locks = self.root / "locks"
        self.inbox = self.root / "inbox"
        self.sweep = self.root / "sweep"
        self.drain_state = self.root / "drain"
        self.lock_file = self.locks / "aios-canonical-git.lock"
        self.home.mkdir()
        self._env = self._build_env()
        self._setup_repo(align_readme=align_readme, seed_stamps=seed_stamps)

    # -- environment ------------------------------------------------------
    def _build_env(self):
        e = dict(os.environ)
        for k in ("AIOS_CANONICAL_CHECKOUT", "AIOS_PW_LOCK_DIR",
                  "AIOS_PW_INBOX_DIR", "AIOS_PW_SWEEP_CACHE_DIR",
                  "AIOS_PW_DRAIN_STATE_DIR", "GIT_DIR", "GIT_WORK_TREE",
                  "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                  "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_QUARANTINE_PATH"):
            e.pop(k, None)
        e["HOME"] = str(self.home)
        e["PYTHONDONTWRITEBYTECODE"] = "1"
        e["GIT_TERMINAL_PROMPT"] = "0"
        e["GIT_CONFIG_GLOBAL"] = str(self.home / ".gitconfig")
        e["GIT_CONFIG_SYSTEM"] = os.devnull
        e["AIOS_CANONICAL_CHECKOUT"] = str(self.repo)
        e["AIOS_PW_LOCK_DIR"] = str(self.locks)
        e["AIOS_PW_INBOX_DIR"] = str(self.inbox)
        e["AIOS_PW_SWEEP_CACHE_DIR"] = str(self.sweep)
        e["AIOS_PW_DRAIN_STATE_DIR"] = str(self.drain_state)
        return e

    @property
    def env(self):
        return dict(self._env)

    # -- git plumbing -----------------------------------------------------
    def git(self, *args, cwd=None, env=None):
        p = subprocess.run(["git", *[str(a) for a in args]],
                           cwd=str(cwd or self.repo), env=env or self.env,
                           capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(
                f"git {' '.join(map(str,args))} rc={p.returncode} "
                f"cwd={cwd or self.repo}\n{p.stdout[:400]}\n{p.stderr[:400]}")
        return p.stdout.strip()

    # -- setup ------------------------------------------------------------
    def _setup_repo(self, align_readme, seed_stamps):
        subprocess.run(["git", "init", "--bare", "-b", "master",
                        str(self.origin)], env=self.env,
                       capture_output=True, text=True, check=True)
        shutil.copytree(REAL_REPO, self.repo, symlinks=True)
        self.git("remote", "set-url", "origin", str(self.origin))
        self.git("config", "user.email", "pw-tests@aios.local")
        self.git("config", "user.name", "pw-tests")
        if align_readme:
            self.align_readme_version()
        if seed_stamps:
            self._seed_stamped_lines()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "seed prompt-writing test sandbox")
        self.git("push", "-q", "origin", "master")

    def skill_frontmatter_version(self):
        text = self.git("show", f"HEAD:{SKILL_MD_REL}")
        m = re.search(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
        mv = re.search(r"^version:\s*['\"]?([^\s'\"]+)", m.group(1) if m else "",
                       re.MULTILINE)
        return mv.group(1) if mv else None

    def align_readme_version(self):
        """Make the README version-table row equal the SKILL.md frontmatter
        version (the state batch H produces for the first v2.0.0 commit)."""
        p = self.repo / README_REL
        text = p.read_text(encoding="utf-8")
        ver = None
        m = re.search(r"^---\s*\n(.*?)\n---", text, re.DOTALL)  # not the skill's
        skill = (self.repo / SKILL_MD_REL).read_text(encoding="utf-8")
        fm = re.search(r"^---\s*\n(.*?)\n---", skill, re.DOTALL)
        mv = re.search(r"^version:\s*['\"]?([^\s'\"]+)",
                       fm.group(1) if fm else "", re.MULTILINE)
        ver = mv.group(1) if mv else "2.0.0"
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if "prompt-writing/" in line and line.strip().startswith("|"):
                cells = line.split("|")
                for j, c in enumerate(cells):
                    if re.fullmatch(r"\s*\d+\.\d+(\.\d+)?\s*", c):
                        cells[j] = f" {ver} "
                        break
                lines[i] = "|".join(cells)
                break
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return ver

    def _seed_stamped_lines(self):
        """Deterministic stamped lines for sweep revision routing (same
        shape the batch-D smoke used; all stamp URLs are active rows)."""
        d = "2026-11-01"
        tech = self.repo / "prompt-writing/references/techniques.md"
        skill = self.repo / SKILL_MD_REL
        rows = [
            f"- Sole-vendor anchor rule for sweep testing with decomposition examples. [{URL_VENDOR} \u00b7 accessed {d}]",
            f"- Sole-academic anchor rule for sweep testing with decomposition examples. [{URL_ARXIV_A} \u00b7 accessed {d}]",
            f"- Sole-practitioner anchor rule for sweep testing with decomposition examples. [{URL_GUIDE} \u00b7 accessed {d}]",
            f"- Multi-support anchor rule for sweep testing. [{URL_VENDOR} \u00b7 accessed {d}] \u00b7 [{URL_GUIDE} \u00b7 accessed {d}]",
            f"- Multi-academic anchor rule for sweep testing. [{URL_ARXIV_A} \u00b7 accessed {d}] \u00b7 [{URL_VENDOR} \u00b7 accessed {d}]",
        ]
        tech.write_text(tech.read_text(encoding="utf-8")
                        + "\n## Tests sweep fixtures\n\n" + "\n".join(rows) + "\n",
                        encoding="utf-8")
        skill.write_text(
            skill.read_text(encoding="utf-8")
            + f"\n### T1 \u2014 academic-only anchored test rule\n\n"
              f"Decomposition examples for sweep testing stay measurable and "
              f"verifiable. [{URL_ARXIV_A} \u00b7 accessed {d}]\n",
            encoding="utf-8")

    # -- script runner ----------------------------------------------------
    def run_script(self, script, args, env=None, timeout=180, cwd=None,
                   scripts_dir=None):
        base = Path(scripts_dir) if scripts_dir else SCRIPTS_DIR
        p = subprocess.run(
            [sys.executable, str(base / script),
             *[str(a) for a in args]],
            cwd=str(cwd or self.repo), env=env or self.env,
            capture_output=True, text=True, timeout=timeout)
        data = None
        try:
            data = json.loads(p.stdout)
        except (json.JSONDecodeError, TypeError):
            pass
        return p.returncode, data, p.stdout, p.stderr

    # -- common loop ops --------------------------------------------------
    def capture(self, extra_args, env=None):
        return self.run_script("capture_lesson.py",
                               ["lesson", "--json", *extra_args], env=env)

    def drain(self, extra_args=()):
        return self.run_script("drain_queue.py",
                               ["run", "--json", *extra_args])

    def flip(self, seq, decision, reply_ts, by="owner"):
        return self.run_script("drain_queue.py",
                               ["flip", "--seq", seq, "--decision", decision,
                                "--reply-ts", reply_ts, "--by", by, "--json"])

    def unblock(self, seq, structure="split", reply_ts=None, by="owner"):
        return self.run_script("drain_queue.py",
                               ["unblock", "--seq", seq, "--structure",
                                structure, "--reply-ts",
                                reply_ts or iso(), "--by", by, "--json"])

    def judge(self, seq, verdict="dedup-ok", by="tests-agent", extra=()):
        return self.run_script("drain_queue.py",
                               ["judge", "--seq", seq, "--verdict", verdict,
                                "--by", by, "--json", *extra])

    def checker(self, mode="full", extra=()):
        return self.run_script("check_skill.py",
                               [mode, "--repo", str(self.repo), "--json",
                                *extra])

    def queue_on_origin(self):
        """Committed queue pairs on the fake origin, parsed."""
        out = self.git("ls-tree", "-r", "--name-only", "master", "--",
                       "prompt-writing/queue", cwd=self.origin)
        contents = sorted(f for f in out.splitlines()
                          if f.endswith(cg.CONTENT_SUFFIX))
        statuses = sorted(f for f in out.splitlines()
                          if f.endswith(cg.STATUS_SUFFIX))
        parsed = []
        for s in statuses:
            raw = self.git("show", f"master:{s}", cwd=self.origin)
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                obj = {"_unparsable": True}
            parsed.append({"status_file": s, "entry": obj,
                           "status": obj.get("status"),
                           "capture_id": obj.get("capture_id")})
        return contents, parsed

    def committed(self, rel, ref="HEAD"):
        return self.git("show", f"{ref}:{rel}")

    def commit_paths(self, ref="HEAD"):
        out = self.git("show", "--name-only", "--format=", ref)
        return sorted(l for l in out.splitlines() if l.strip())

    def fixture(self, url, text, status=200):
        """Offline sweep fixture: <sha256(url)>.fixture in the sweep cache."""
        self.sweep.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(url.encode()).hexdigest()
        (self.sweep / f"{key}.fixture").write_text(
            json.dumps({"status": status, "text": text}), encoding="utf-8")

    def make_install(self, name="install"):
        inst = self.root / name
        self.git("clone", "-q", str(self.origin), str(inst), cwd=self.root)
        self.git("config", "user.email", "pw-tests@aios.local", cwd=inst)
        self.git("config", "user.name", "pw-tests", cwd=inst)
        return inst

    # -- inbox ingestion (agent-side nightly step, per learning-loop.md
    #    rule 5 + batch-C/E contract: dedupe by capture_id, delete drop only
    #    after the ingest commit lands; writes only via begin_writer_sequence)
    def ingest_inbox(self):
        ingested, skipped = [], []
        if not self.inbox.is_dir():
            return ingested, skipped
        entries = cg.read_queue(canonical=str(self.repo))
        have = {(e.get("entry") or {}).get("capture_id") for e in entries}
        for drop in sorted(self.inbox.glob("cap-*.json")):
            try:
                rec = json.loads(drop.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                skipped.append((drop.name, "unparsable-drop"))
                continue
            payload = rec.get("payload") or {}
            status = dict(payload.get("status") or {})
            cid = ((rec.get("extra") or {}).get("capture_id")
                   or status.get("capture_id"))
            content = payload.get("content") or ""
            if not cid or not content.startswith("<!-- PW-ENTRY"):
                skipped.append((drop.name, "malformed-or-no-payload"))
                continue
            if cid in have:
                drop.unlink()          # its commit already landed: exactly-once
                skipped.append((drop.name, cid))
                continue
            target = payload.get("target") \
                or "prompt-writing/references/techniques.md"
            with cg.begin_writer_sequence([target], canonical=str(self.repo),
                                          lock_path=str(self.lock_file),
                                          inbox_dir=str(self.inbox)) as s:
                seq = s.allocate_seq()
                status["seq"] = seq
                status["ingested_from_inbox_utc"] = iso()
                c_rel, st_rel = s.write_entry(seq, content, status)
                res = s.commit_and_push(f"prompt-writing: ingest {seq}",
                                        [c_rel, st_rel])
            if res.get("commit_sha"):
                drop.unlink()          # delete only AFTER the commit landed
            have.add(cid)
            ingested.append(seq)
        return ingested, skipped

    # -- lock-contention probe (in-process, non-blocking flock) -----------
    def drain_lock_is_held(self):
        if not self.lock_file.exists():
            return False
        fd = os.open(str(self.lock_file), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        except OSError:
            return True
        finally:
            os.close(fd)

    def wait_until(self, pred, timeout=30.0, interval=0.02):
        """Bounded poll — never an unbounded sleep."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if pred():
                return True
            time.sleep(interval)
        return False

    # -- teardown ---------------------------------------------------------
    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


class LoopTestCase:
    """Mixin: fresh sandbox per test method (never shared mutable state)."""

    align_readme = False
    seed_stamps = False
    tag = "t"

    def new_sandbox(self, seed_stamps=None, align_readme=None):
        self.sb = LoopSandbox(
            tag=self.tag,
            align_readme=self.align_readme if align_readme is None
            else align_readme,
            seed_stamps=self.seed_stamps if seed_stamps is None
            else seed_stamps)
        self.addCleanup(self.sb.cleanup)
        return self.sb
