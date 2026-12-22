#!/usr/bin/env python3
"""Gate checker for the prompt-writing skill (v2.0.0 self-honing contract).

Two assertion classes, per references/learning-loop.md and the run plan:

  BLOCKING content-integrity (exit 1 on any finding):
    frontmatter-version   SKILL.md frontmatter version == README table row
    stamp-*               evidence stamps well-formed: [URL · accessed DATE]
                          or [run:REF · accessed DATE] / [session:REF · ...]
    stamp-off-allowlist   stamped URLs resolve to an ACTIVE allow-list row
    vendor-scope          vendor/model names only in per-file allowed scope
                          (universal files: SKILL.md, techniques.md,
                          pitfalls.md; annex + harvest + allow-list carry them)
    dory-rule9            the DORY-RULE-9 block is byte-equal to the fixture
    do-not-cite           the researcher-banned ID appears in no scanned file

  REPORT/ESCALATE health (never blocks; --strict promotes to exit 1):
    stale queue entries > cg.STALE_QUEUE_DAYS days
    approved-pending-apply unapplied > cg.APPROVED_UNAPPLIED_HOURS h
    cap-blocked (escalated-cap) present
    canonical-foreign-dirty  (dirty paths outside prompt-writing/)
    canonical-divergence     (HEAD vs origin/master)
    budget headroom > cg.BUDGET_HEADROOM_ALERT_PCT %, budgets SKILL.md 220 /
                       each references file 150 (read from canonical_git)

Modes:
  full        both classes, content checks included (default)
  queue-only  queue-integrity + health only — content checks skipped
              (for commits that touch only queue pairs)
  ship        full + every live aios install clean and at origin/master
  report      compose the health report; self-grep its own output for the
              banned patterns before writing anything (--report-out)

Exit codes: 0 ok · 1 blocking finding (--strict: or health alert) ·
2 usage · 3 report self-grep failed (report NOT written).

Do-not-cite implementation: the banned arXiv ID literal is NEVER stored in
this file (or any repo file); it is reconstructed at runtime from digit
parts and matched exactly. The exact-file exemption list applies to the
do-not-cite assertion ONLY — never to any other check.

Stdlib only; import side-effect free; reads the working tree for content
checks and COMMITTED state for queue checks (via canonical_git.read_queue).
Never writes except --report-out (atomic tmp + os.replace).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import canonical_git as cg  # noqa: E402  (batch-C shared helper)

# ---------------------------------------------------------------------------
# Layout constants (repo-relative) — file placement, not health thresholds.
# All HEALTH constants come from canonical_git (zero new literals).
# ---------------------------------------------------------------------------
SKILL_REL = "prompt-writing/SKILL.md"
REFERENCES_DIR = "prompt-writing/references"
FIXTURES_DIR = "prompt-writing/references/fixtures"
HARVEST_DIR = "prompt-writing/references/harvest"
RULE9_FIXTURE = "prompt-writing/references/fixtures/dory_rule9.txt"
ALLOWLIST_FILE = "prompt-writing/references/source-allowlist.md"
README_REL = "README.md"
SKILL_SUBREADME = "prompt-writing/queue/README.md"
REPORTS_DIR = "prompt-writing/reports"
SCRIPTS_DIR = "prompt-writing/scripts"

# Universal files: vendor/model names forbidden outside stamps/code/URLs.
UNIVERSAL_FILES = [
    SKILL_REL,
    f"{REFERENCES_DIR}/techniques.md",
    f"{REFERENCES_DIR}/pitfalls.md",
]
# Files whose evidence stamps are checked (the register/contract define the
# stamp format itself; they are not stamped evidence).
STAMPED_FILES = UNIVERSAL_FILES + [
    f"{REFERENCES_DIR}/vendor-annex.md",
]
STAMP_SEP = "\u00b7 accessed"  # the allow-list separator ("· accessed")
RULE9_BEGIN = "<!-- BEGIN DORY-RULE-9 -->"
RULE9_END = "<!-- END DORY-RULE-9 -->"
ENTRY_BLOCK_RE = re.compile(
    r"<!--\s*PW-ENTRY\s*(\{.*?\})\s*PW-ENTRY\s*-->", re.DOTALL)

# Exact-file allow-list exemption — applies to the do-not-cite assertion ONLY.
# Checker/test tooling files only; no content file may ever be added.
DO_NOT_CITE_EXEMPT = frozenset({
    "prompt-writing/scripts/check_skill.py",
    "prompt-writing/scripts/test_check_skill.py",
})

# Case-sensitive vendor/model tokens scanned in universal-file prose after
# stripping stamps, inline code, fenced blocks, and URLs.
VENDOR_TOKENS = [
    "OpenAI", "Anthropic", "Claude", "ChatGPT", "GPT", "Gemini", "Copilot",
    "Llama", "Mistral", "DeepSeek", "Grok", "Bard", "PaLM", "Google",
    "Sonnet", "Opus", "Cursor", "Windsurf", "Perplexity", "Cohere",
]
_VENDOR_RE = re.compile(
    r"\b(" + "|".join(re.escape(t) for t in VENDOR_TOKENS) + r")\b")

_PUBLISHER_TYPES = {"vendor_doc_hub", "academic", "practitioner"}


def _banned_id_parts() -> tuple[str, str]:
    """Reconstruct the banned arXiv ID from digit parts at runtime.

    No file in the repo (this one included) contains the literal ID; it is
    assembled here from separate digit groups so the token is never present
    in any checked-in file. Digits verified against the run's feasibility
    researcher flag (token-free everywhere else, per learning-loop.md).
    """
    head = "".join(["2", "3", "0", "3"])
    tail = "".join(["1", "2", "0", "1", "4"])
    return head, tail


def banned_patterns() -> list[re.Pattern]:
    """Compiled patterns matching the banned ID (dotted and undotted)."""
    head, tail = _banned_id_parts()
    dotted = f"{head}.{tail}"
    plain = f"{head}{tail}"
    return [re.compile(re.escape(dotted)), re.compile(re.escape(plain))]


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _read(repo: Path, rel: str) -> str | None:
    p = repo / rel
    try:
        return p.read_text(encoding="utf-8") if p.is_file() else None
    except (OSError, UnicodeDecodeError):
        return None


def _git(repo: Path, *args: str) -> tuple[int, str]:
    r = subprocess.run(["git", "-C", str(repo), *args],
                       capture_output=True, text=True)
    return r.returncode, (r.stdout or "").strip()


def _parse_iso(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _finding(check: str, file: str | None, detail: str) -> dict:
    return {"class": "blocking", "check": check, "file": file,
            "detail": detail}


def _reason_suffix(entry: dict) -> str:
    """Echo a status-file reason into the report line. This is the realistic
    banned-token leak vector (LLM-authored field), which the report
    self-grep exists to catch before any write/commit."""
    reason = entry.get("reason")
    if isinstance(reason, str) and reason.strip():
        return f"; reason: {reason.strip()[:200]}"
    return ""


def _alert(check: str, detail: str, **extra) -> dict:
    out = {"class": "health", "check": check, "detail": detail}
    out.update(extra)
    return out


# ---------------------------------------------------------------------------
# allow-list parsing
# ---------------------------------------------------------------------------
def parse_allowlist(repo: Path) -> tuple[dict[str, dict], list[dict]]:
    """Return ({url: row}, alerts). row: publisher_type/access_date/status."""
    text = _read(repo, ALLOWLIST_FILE)
    alerts: list[dict] = []
    rows: dict[str, dict] = {}
    if text is None:
        alerts.append(_alert("allowlist-missing",
                             f"{ALLOWLIST_FILE} not found in repo"))
        return rows, alerts
    for line in text.splitlines():
        s = line.strip()
        if not (s.startswith("|") and s.endswith("|")):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 5 or not re.fullmatch(r"\d+", cells[0]):
            continue
        url = cells[1]
        if not url.startswith("http"):
            continue
        row = {"publisher_type": cells[2], "access_date": cells[3],
               "status": cells[4]}
        if row["publisher_type"] and row["publisher_type"] not in _PUBLISHER_TYPES:
            alerts.append(_alert(
                "allowlist-publisher-type", f"row for {url} has "
                f"publisher_type {row['publisher_type']!r} outside the "
                f"shared enum (sweep will treat it as default)"))
        rows[url] = row
    if not rows:
        alerts.append(_alert("allowlist-empty",
                             "no parseable allow-list rows found"))
    return rows, alerts


# ---------------------------------------------------------------------------
# blocking content-integrity checks
# ---------------------------------------------------------------------------
def check_frontmatter_vs_readme(repo: Path) -> list[dict]:
    out: list[dict] = []
    skill = _read(repo, SKILL_REL)
    readme = _read(repo, README_REL)
    if skill is None:
        return [_finding("frontmatter-version", SKILL_REL, "SKILL.md missing")]
    if readme is None:
        return [_finding("frontmatter-version", README_REL,
                         "repo README.md missing")]
    m = re.search(r"^---\s*\n(.*?)\n---", skill, re.DOTALL)
    fm = m.group(1) if m else ""
    mv = re.search(r"^version:\s*['\"]?([^\s'\"]+)", fm, re.MULTILINE)
    skill_version = mv.group(1) if mv else None
    row_version = None
    for line in readme.splitlines():
        if "prompt-writing/" in line and line.strip().startswith("|"):
            cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
            for c in cells:
                if re.fullmatch(r"\d+\.\d+(\.\d+)?", c):
                    row_version = c
                    break
            if row_version:
                break
    if skill_version is None:
        out.append(_finding("frontmatter-version", SKILL_REL,
                            "frontmatter has no version: field"))
    if row_version is None:
        out.append(_finding("frontmatter-version", README_REL,
                            "no version-table row for prompt-writing found"))
    if skill_version and row_version and skill_version != row_version:
        out.append(_finding("frontmatter-version", README_REL,
                            f"SKILL.md frontmatter version {skill_version!r} "
                            f"!= README row {row_version!r} (contract rule 7: "
                            f"version bump + README reconcile in the same "
                            f"commit)"))
    return out


_STAMP_INNER_RE = re.compile(
    r"^(?P<what>\S+)\s+" + re.escape(STAMP_SEP) + r"\s+(?P<date>\d{4}-\d{2}-\d{2})$")


def _strip_non_prose(text: str) -> str:
    """Remove fenced blocks, inline code, stamps, and URLs (for vendor scan)."""
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`[^`\n]*`", " ", text)
    text = re.sub(r"\[[^\[\]]*\]", " ", text)          # stamps / bracket runs
    text = re.sub(r"https?://\S+", " ", text)            # bare URLs
    return text


def check_stamps_and_vendor(repo: Path) -> tuple[list[dict], list[dict]]:
    """Stamp well-formedness + allow-list membership + vendor scope."""
    blocking: list[dict] = []
    health: list[dict] = []
    rows, row_alerts = parse_allowlist(repo)
    health.extend(row_alerts)
    active_urls = {u for u, r in rows.items() if r["status"] == "active"}
    all_urls = set(rows)

    stamp_files = list(STAMPED_FILES)
    harv = repo / HARVEST_DIR
    if harv.is_dir():
        stamp_files += [f"{HARVEST_DIR}/{p.name}"
                        for p in sorted(harv.glob("*.md"))]

    for rel in stamp_files:
        text = _read(repo, rel)
        if text is None:
            if rel in STAMPED_FILES:
                blocking.append(_finding("stamp-file-missing", rel,
                                         "expected evidence file missing"))
            continue
        for line in text.splitlines():
            for m in re.finditer(r"\[([^\[\]]+)\]", line):
                inner = m.group(1).strip()
                if STAMP_SEP not in inner and "accessed" not in inner:
                    continue
                sm = _STAMP_INNER_RE.match(inner)
                if not sm:
                    blocking.append(_finding(
                        "stamp-malformed", rel,
                        f"stamp not `[URL{STAMP_SEP} YYYY-MM-DD]` (or "
                        f"run:/session: form): {inner[:90]!r}"))
                    continue
                what, date = sm.group("what"), sm.group("date")
                try:
                    datetime.strptime(date, "%Y-%m-%d")
                except ValueError:
                    blocking.append(_finding("stamp-malformed", rel,
                                             f"invalid access date {date!r}"))
                    continue
                if what.startswith(("run:", "session:")):
                    if not what.split(":", 1)[1].strip():
                        blocking.append(_finding(
                            "stamp-malformed", rel,
                            f"empty run/session reference in {inner[:90]!r}"))
                elif what.startswith(("http://", "https://")):
                    if what not in active_urls:
                        reason = ("row is retired/inactive" if what in all_urls
                                  else "URL is not on the allow-list")
                        blocking.append(_finding(
                            "stamp-off-allowlist", rel,
                            f"stamped URL {what} is not an ACTIVE allow-list "
                            f"row ({reason})"))
                else:
                    blocking.append(_finding(
                        "stamp-malformed", rel,
                        f"stamp subject {what[:60]!r} is neither a URL nor a "
                        f"run:/session: reference"))

    # bare URLs in SKILL.md prose (contract: SKILL.md URLs live in stamps)
    skill = _read(repo, SKILL_REL)
    if skill:
        stripped = re.sub(r"```.*?```", " ", skill, flags=re.DOTALL)
        stripped = re.sub(r"`[^`\n]*`", " ", stripped)
        stripped = re.sub(r"\[[^\[\]]*\]", " ", stripped)
        if re.search(r"https?://\S+", stripped):
            health.append(_alert("bare-url-in-skillmd",
                                 "SKILL.md carries a URL outside a stamp/"
                                 "code context (citations belong in stamps)"))

    # vendor scope over universal files
    for rel in UNIVERSAL_FILES:
        text = _read(repo, rel)
        if text is None:
            continue
        prose = _strip_non_prose(text)
        hits = sorted(set(_VENDOR_RE.findall(prose)))
        if hits:
            blocking.append(_finding(
                "vendor-scope", rel,
                f"vendor/model names outside allowed scope: {hits} — "
                f"vendor guidance lives in vendor-annex.md / harvest notes"))
    return blocking, health


def check_dory_rule9(repo: Path) -> list[dict]:
    skill = _read(repo, SKILL_REL)
    fixture = _read(repo, RULE9_FIXTURE)
    if fixture is None:
        return [_finding("dory-rule9", RULE9_FIXTURE, "fixture missing")]
    if skill is None:
        return [_finding("dory-rule9", SKILL_REL, "SKILL.md missing")]
    if RULE9_BEGIN not in skill or RULE9_END not in skill:
        return [_finding("dory-rule9", SKILL_REL,
                         "DORY-RULE-9 markers missing from SKILL.md")]
    interior = skill.split(RULE9_BEGIN, 1)[1].split(RULE9_END, 1)[0]
    expected = "\n" + fixture.rstrip("\n") + "\n"
    if interior != expected:
        return [_finding("dory-rule9", SKILL_REL,
                         "block between DORY-RULE-9 markers is not byte-equal "
                         "to " + RULE9_FIXTURE)]
    return []


def check_do_not_cite(repo: Path) -> list[dict]:
    """Ban scan: SKILL.md, references/**, reports/, queue README, root README
    (+ drain reports). Exact-file exemption list applies to THIS check only."""
    blocking: list[dict] = []
    pats = banned_patterns()
    files: list[str] = [README_REL, SKILL_REL, SKILL_SUBREADME]
    for base in (REFERENCES_DIR, REPORTS_DIR, SCRIPTS_DIR,
                 "prompt-writing/queue"):
        d = repo / base
        if d.is_dir():
            files += [f"{base}/{p.relative_to(d)}"
                      for p in sorted(d.rglob("*"))
                      if p.is_file() and p.suffix in (".md", ".txt", ".py",
                                                      ".json")]
    # drain reports live outside the repo (env-overridable, like drain_queue)
    sd = Path(os.environ.get("AIOS_PW_DRAIN_STATE_DIR")
              or "~/.hermes/prompt-writing-drain").expanduser()
    external = [p for p in (sorted(sd.glob("report*.md"))
                            if sd.is_dir() else [])]

    def scan(rel: str, text: str) -> None:
        if rel in DO_NOT_CITE_EXEMPT:
            return
        for pat in pats:
            if pat.search(text):
                blocking.append(_finding(
                    "do-not-cite", rel,
                    "banned source ID present in a scanned file "
                    "(exact-file tooling exemption not applicable)"))
                return

    for rel in files:
        text = _read(repo, rel)
        if text is not None:
            scan(rel, text)
    for p in external:
        try:
            scan(f"drain-report:{p.name}",
                 p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pass
    return blocking


# ---------------------------------------------------------------------------
# queue integrity (blocking) + health (report/escalate)
# ---------------------------------------------------------------------------
def check_queue(repo: Path, now: datetime) -> tuple[list[dict], list[dict], dict]:
    blocking: list[dict] = []
    health: list[dict] = []
    entries = cg.read_queue(canonical=repo)
    seen_capture: dict[str, int] = {}
    counts = {"total": len(entries), "by_status": {}}
    for item in entries:
        seq = item.get("seq")
        if seq is None:  # list_queue always sets an int; defensive
            continue
        entry = item.get("entry") or {}
        status = item.get("status")
        key = str(status)
        counts["by_status"][key] = counts["by_status"].get(key, 0) + 1
        if not item.get("content_committed"):
            blocking.append(_finding("queue-orphan-status",
                                     item.get("status_path"),
                                     f"seq {seq}: status file with no content "
                                     f"file (corrupt pair)"))
        elif not item.get("status_path"):
            blocking.append(_finding("queue-orphan-content",
                                     item.get("content_path"),
                                     f"seq {seq}: content with no status "
                                     f"file (corrupt pair)"))
        if entry.get("_unparsable"):
            blocking.append(_finding("queue-invalid-status",
                                     item.get("status_path"),
                                     f"seq {seq}: status JSON unparsable"))
        elif status is not None and status not in cg.QUEUE_STATUSES:
            blocking.append(_finding("queue-invalid-status",
                                     item.get("status_path"),
                                     f"seq {seq}: status {status!r} outside "
                                     f"the fixed enum"))
        if entry.get("seq") is not None and entry["seq"] != seq:
            blocking.append(_finding("queue-seq-mismatch",
                                     item.get("status_path"),
                                     f"status carries seq {entry['seq']}, "
                                     f"filename seq {seq}"))
        # capture-id integrity only applies where a status blob exists and
        # parsed (an orphan pair / corrupt status already fired above)
        if item.get("status_path") and not entry.get("_unparsable"):
            cap = entry.get("capture_id")
            if not cap:
                blocking.append(_finding(
                    "queue-missing-capture-id", item.get("status_path"),
                    f"seq {seq}: no capture_id — the double-ingest guard "
                    f"cannot work"))
            elif cap in seen_capture:
                blocking.append(_finding(
                    "queue-duplicate-capture-id", item.get("status_path"),
                    f"seq {seq} shares capture_id with seq "
                    f"{seen_capture[cap]} (double ingest)"))
            else:
                seen_capture[cap] = seq

        created = _parse_iso(entry.get("created_at_utc")
                             or entry.get("updated_at_utc"))
        if status in cg.NON_TERMINAL_STATUSES and created is not None:
            age_d = (now - created).total_seconds() / 86400.0
            if age_d > cg.STALE_QUEUE_DAYS:
                health.append(_alert(
                    "stale-queue",
                    f"seq {seq} status {status!r} open for {age_d:.1f} days "
                    f"(> {cg.STALE_QUEUE_DAYS})" + _reason_suffix(entry),
                    seq=seq))
        if status == "approved-pending-apply":
            rt = _parse_iso(entry.get("reply_ts_utc"))
            if rt is not None:
                age_h = (now - rt).total_seconds() / 3600.0
                if age_h > cg.APPROVED_UNAPPLIED_HOURS:
                    health.append(_alert(
                        "approved-unapplied-over-24h",
                        f"seq {seq} approved {age_h:.1f}h ago and still "
                        f"unapplied (named-applier window breached)"
                        + _reason_suffix(entry), seq=seq))
            elif created is not None:
                age_h = (now - created).total_seconds() / 3600.0
                if age_h > cg.APPROVED_UNAPPLIED_HOURS:
                    health.append(_alert(
                        "approved-unapplied-over-24h",
                        f"seq {seq} approved (no reply_ts recorded) "
                        f"{age_h:.1f}h ago and still unapplied"
                        + _reason_suffix(entry), seq=seq))
        if status == "escalated-cap":
            health.append(_alert("cap-blocked",
                                 f"seq {seq} is escalated-cap awaiting an "
                                 f"owner split/rotate unblock"
                                 + _reason_suffix(entry), seq=seq))
        if status == "escalated":
            health.append(_alert("escalated-wait-gate",
                                 f"seq {seq} escalated, waiting on the owner "
                                 f"gate reply" + _reason_suffix(entry),
                                 seq=seq))
    return blocking, health, counts


def check_budgets(repo: Path) -> list[dict]:
    health: list[dict] = []
    pairs = [(SKILL_REL, cg.SKILL_MD_LINE_BUDGET)]
    refs = repo / REFERENCES_DIR
    if refs.is_dir():
        for p in sorted(refs.rglob("*.md")):
            rel = f"{REFERENCES_DIR}/{p.relative_to(refs)}"
            if rel.startswith(FIXTURES_DIR + "/"):
                continue
            pairs.append((rel, cg.REFERENCES_FILE_LINE_BUDGET))
    for rel, budget in pairs:
        text = _read(repo, rel)
        if text is None:
            continue
        lines = len(text.splitlines())
        util = round(100.0 * lines / budget, 1)
        if lines > budget:
            health.append(_alert("budget-over",
                                 f"{rel}: {lines} lines > budget {budget}",
                                 file=rel, lines=lines, budget=budget))
        elif util > cg.BUDGET_HEADROOM_ALERT_PCT:
            health.append(_alert("budget-headroom",
                                 f"{rel}: {lines}/{budget} lines ({util}% — "
                                 f"headroom alert > "
                                 f"{cg.BUDGET_HEADROOM_ALERT_PCT}%)",
                                 file=rel, lines=lines, budget=budget))
    return health


def check_canonical(repo: Path) -> list[dict]:
    health: list[dict] = []
    foreign_sig, divergence_sig = cg.health_signals()
    try:
        dirty = cg.dirty_paths(repo)
    except Exception as exc:  # git failure -> report it, never crash
        health.append(_alert("git-unavailable", f"dirty_paths failed: {exc}"))
        return health
    foreign = [p for p in dirty if not p.startswith("prompt-writing/")]
    if foreign:
        health.append(_alert(foreign_sig,
                             f"dirty paths outside prompt-writing/: "
                             f"{foreign[:10]}"))
    rc, head = _git(repo, "rev-parse", "HEAD")
    rc2, origin_master = _git(repo, "rev-parse", "origin/master")
    rc3, origin_url = _git(repo, "remote", "get-url", "origin")
    if rc == 0 and rc2 == 0:
        if head != origin_master:
            rc4, counts = _git(repo, "rev-list", "--left-right", "--count",
                               "HEAD...origin/master")
            health.append(_alert(divergence_sig,
                                 f"HEAD {head[:9]} != origin/master "
                                 f"{origin_master[:9]} (ahead/behind "
                                 f"{counts or '?'})"))
    else:
        health.append(_alert(divergence_sig,
                             "cannot compare HEAD to origin/master (missing "
                             "ref or repo)"))
    if rc3 == 0 and cg.EXPECTED_ORIGIN_SUBSTRING not in origin_url:
        health.append(_alert("origin-mismatch",
                             f"origin {origin_url!r} lacks "
                             f"{cg.EXPECTED_ORIGIN_SUBSTRING!r}"))
    return health


# ---------------------------------------------------------------------------
# ship mode: install assertions (read-only)
# ---------------------------------------------------------------------------
def discover_installs() -> list[Path]:
    base = Path.home() / ".hermes"
    found: list[Path] = []
    cand = base / "skills" / "aios"
    if cand.is_dir():
        found.append(cand)
    profiles = base / "profiles"
    if profiles.is_dir():
        for prof in sorted(profiles.iterdir()):
            cand = prof / "skills" / "aios"
            if cand.is_dir():
                found.append(cand)
    return found


def check_installs(installs: list[Path]) -> list[dict]:
    """Blocking: every install clean and at its origin/master (ship only)."""
    blocking: list[dict] = []
    if not installs:
        blocking.append(_finding("ship-installs", None,
                                 "no aios installs found to assert"))
        return blocking
    for inst in installs:
        rc, _ = _git(inst, "rev-parse", "--git-dir")
        if rc != 0:
            blocking.append(_finding("ship-install-not-git", str(inst),
                                     "not a git worktree"))
            continue
        rc, dirty = _git(inst, "status", "--porcelain=v1", "-uall")
        if dirty:
            blocking.append(_finding(
                "ship-install-dirty", str(inst),
                f"working tree not clean: {dirty.splitlines()[:5]}"))
        rc, head = _git(inst, "rev-parse", "HEAD")
        rc2, om = _git(inst, "rev-parse", "origin/master")
        if rc != 0 or rc2 != 0:
            blocking.append(_finding("ship-install-ref", str(inst),
                                     "HEAD or origin/master unresolvable"))
        elif head != om:
            blocking.append(_finding(
                "ship-install-diverged", str(inst),
                f"HEAD {head[:9]} != origin/master {om[:9]} (sync is "
                f"fetch + merge --ff-only only)"))
    return blocking


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------
def build_report_text(mode: str, repo: Path, now: datetime,
                      blocking: list[dict], health: list[dict],
                      queue_counts: dict, budgets: list[dict],
                      installs: list[dict]) -> str:
    L: list[str] = []
    L.append("# prompt-writing check_skill report")
    L.append("")
    L.append(f"- fire (UTC): {now.isoformat()}")
    L.append(f"- mode: {mode}")
    L.append(f"- repo: {repo}")
    L.append(f"- blocking findings: {len(blocking)} | health alerts: "
             f"{len(health)}")
    L.append(f"- queue: {queue_counts.get('total', 0)} committed entries "
             f"{queue_counts.get('by_status', {})}")
    L.append("")
    L.append("## Blocking findings")
    L.append("")
    if blocking:
        for f in blocking:
            L.append(f"- [{f['check']}] {f.get('file') or '-'}: {f['detail']}")
    else:
        L.append("- none")
    L.append("")
    L.append("## Health (report/escalate class — never blocks)")
    L.append("")
    if health:
        for a in health:
            L.append(f"- [{a['check']}] {a['detail']}")
    else:
        L.append("- none")
    L.append("")
    L.append("## Budget utilization")
    L.append("")
    L.append("| file | lines | budget |")
    L.append("|---|---|---|")
    for b in budgets:
        L.append(f"| {b['file']} | {b['lines']} | {b['budget']} |")
    if installs:
        L.append("")
        L.append("## Installs (ship mode)")
        L.append("")
        for i in installs:
            L.append(f"- {i['path']}: clean={i['clean']} "
                     f"head={str(i.get('head'))[:9]} "
                     f"origin/master={str(i.get('origin_master'))[:9]} "
                     f"ok={i['ok']}")
    L.append("")
    L.append(f"Fixed health constants (from canonical_git): SKILL.md "
             f"{cg.SKILL_MD_LINE_BUDGET} · references "
             f"{cg.REFERENCES_FILE_LINE_BUDGET} · stale >"
             f"{cg.STALE_QUEUE_DAYS}d · approved-unapplied >"
             f"{cg.APPROVED_UNAPPLIED_HOURS}h · headroom >"
             f"{cg.BUDGET_HEADROOM_ALERT_PCT}%")
    L.append("")
    return "\n".join(L)


def self_grep_report(text: str) -> list[str]:
    """Grep the composed report for banned patterns BEFORE any write."""
    hits: list[str] = []
    for pat in banned_patterns():
        if pat.search(text):
            hits.append(pat.pattern)
    return hits


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-check-",
                               suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# engine
# ---------------------------------------------------------------------------
def run_checks(mode: str, repo: Path, now: datetime,
               installs: list[Path] | None) -> dict:
    blocking: list[dict] = []
    health: list[dict] = []
    queue_blocking, queue_health, queue_counts = check_queue(repo, now)
    blocking += queue_blocking
    health += queue_health
    if mode in ("full", "ship", "report"):
        # 'report' shows every class (it is the human-facing gate report);
        # its exit code stays health-only in main() unless --strict.
        blocking += check_frontmatter_vs_readme(repo)
        sb, sh = check_stamps_and_vendor(repo)
        blocking += sb
        health += sh
        blocking += check_dory_rule9(repo)
        blocking += check_do_not_cite(repo)
    health += check_budgets(repo)
    health += check_canonical(repo)
    install_reports: list[dict] = []
    if mode == "ship":
        targets = installs if installs is not None else discover_installs()
        for inst in targets:
            _, head = _git(inst, "rev-parse", "HEAD")
            _, om = _git(inst, "rev-parse", "origin/master")
            _, dirty = _git(inst, "status", "--porcelain=v1", "-uall")
            install_reports.append({"path": str(inst), "clean": not dirty,
                                    "head": head or None,
                                    "origin_master": om or None,
                                    "ok": (not dirty and bool(head)
                                           and head == om)})
        blocking += check_installs(targets)

    # budget table for the report (independent of the alerts above)
    budget_rows: list[dict] = []
    pairs = [(SKILL_REL, cg.SKILL_MD_LINE_BUDGET)]
    refs = repo / REFERENCES_DIR
    if refs.is_dir():
        pairs += [(f"{REFERENCES_DIR}/{p.relative_to(refs)}",
                   cg.REFERENCES_FILE_LINE_BUDGET)
                  for p in sorted(refs.rglob("*.md"))
                  if not f"{REFERENCES_DIR}/{p.relative_to(refs)}".startswith(
                      FIXTURES_DIR + "/")]
    for rel, budget in pairs:
        text = _read(repo, rel)
        if text is not None:
            budget_rows.append({"file": rel, "lines": len(text.splitlines()),
                                "budget": budget})

    return {"mode": mode, "repo": str(repo), "now_utc": now.isoformat(),
            "blocking": blocking, "health": health,
            "queue": queue_counts, "budgets": budget_rows,
            "installs": install_reports}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="check_skill.py",
        description="prompt-writing gate checker (full / queue-only / ship / "
                    "report)")
    ap.add_argument("mode", nargs="?", default="full",
                    choices=["full", "queue-only", "ship", "report"])
    ap.add_argument("--repo", default=None,
                    help="repo root (default: canonical_git canonical "
                         "resolution)")
    ap.add_argument("--now", default=None,
                    help="ISO UTC now override (deterministic tests)")
    ap.add_argument("--json", action="store_true", help="machine output")
    ap.add_argument("--report-out", default=None,
                    help="write the report here (self-grepped before write)")
    ap.add_argument("--install", action="append", default=None,
                    help="explicit install path (repeatable; ship mode)")
    ap.add_argument("--strict", action="store_true",
                    help="health alerts also exit non-zero")
    args = ap.parse_args(argv)

    if args.repo:
        repo = Path(args.repo).expanduser().resolve()
        if not (repo / SKILL_REL).exists():
            print(f"error: {repo} has no {SKILL_REL}", file=sys.stderr)
            return 2
    else:
        try:
            repo = cg.resolve_canonical()
        except Exception as exc:
            print(f"error: canonical unresolvable: {exc}", file=sys.stderr)
            return 2
    now = _parse_iso(args.now) or datetime.now(timezone.utc)
    installs = ([Path(p).expanduser() for p in args.install]
                if args.install else None)

    result = run_checks(args.mode, repo, now, installs)
    report_text = build_report_text(
        args.mode, repo, now, result["blocking"], result["health"],
        result["queue"], result["budgets"], result["installs"])

    grep_hits = self_grep_report(report_text)
    if grep_hits and (args.mode == "report" or args.report_out):
        # a report is about to be emitted/committed — refuse it (gate modes
        # without a report write surface the leak via the do-not-cite
        # blocking finding instead)
        print("error: composed report matches banned do-not-cite pattern(s)"
              f" — report NOT written ({grep_hits})", file=sys.stderr)
        return 3

    if args.report_out:
        try:
            _atomic_write(Path(args.report_out).expanduser(), report_text)
        except OSError as exc:
            print(f"error: report write failed: {exc}", file=sys.stderr)
            return 2

    if args.mode == "report" and not args.strict:
        ok = True  # reporters never gate; gate modes are full/queue-only/ship
    else:
        ok = not result["blocking"] and (not args.strict
                                         or not result["health"])
    result["ok"] = ok
    if args.json:
        result["report_ready"] = bool(report_text)
        print(json.dumps(result, ensure_ascii=False, default=str))
    else:
        print(report_text)
        if result["blocking"]:
            print(f"\nBLOCKING: {len(result['blocking'])} finding(s)",
                  file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
