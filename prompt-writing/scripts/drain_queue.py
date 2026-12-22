#!/usr/bin/env python3
"""drain_queue.py — nightly applier of the prompt-writing learning loop.

On EVERY fire `run` re-runs admission on every non-terminal queue entry
(queued, approved-pending-apply, escalated-cap, escalated) from committed
state, then:

  * applies reference/annex-tier entries AUTONOMOUSLY only when every
    admission check passes: dated allow-listed source (or dated field
    evidence), positive phrasing, fresh-context dedup/contradiction
    pre-checks against the target file clean, and the target file under its
    line budget (SKILL.md 220 / each references file 150);
  * routes SKILL.md rule changes, allow-list edits and budget/structure
    changes to the EXISTING Telegram owner gate by emitting a structured
    escalation list on stdout (this script NEVER posts to Telegram; the
    felix nightly agent posts the items and calls `flip` on the reply);
  * cap-blocked applications take the distinct `escalated-cap` status,
    unblocked only by `unblock` recording an owner-approved split/rotate
    (within class); the next drain's admission re-run then applies.

The nightly is the named applier within 24h of the kept reply-time stamp
(approved-unapplied breach is reported when it slips).

Fresh-context LLM judgment is NOT performed here (scripts cannot call an
LLM): deterministic pre-checks (exact/near-duplicate text, contradiction
markers) run inline; entries that need real judgment stay in `pending_
judgment`. The nightly agent reads the entry (`capture_lesson.py show`),
judges against the target file, and calls `judge` — the admission CLI —
which records the verdict; the next `run` applies what passes.

Status flips use the helper's transition-validated write_status; the
queued -> approved-pending-apply flip happens EXACTLY ONCE (first responder
wins — whether the felix agent handling the Telegram reply or this nightly
ingesting gate replies; late/duplicate flips are no-ops keeping the first
reply-time stamp).

CLI:
  drain_queue.py run [--json] [--report-out PATH] [--now ISO]
      [--state-dir DIR] [--sweep-cache DIR] [--canonical P] [--lock-path P]
      [--inbox-dir D]
  drain_queue.py judge --seq N --verdict dedup-ok|duplicate|contradicts
      [--by NAME] [--note S] [--no-apply] (plus common flags)
  drain_queue.py flip --seq N --decision approve|reject|escalate
      --reply-ts ISO [--by NAME] (plus common flags)
  drain_queue.py unblock --seq N --structure split|rotate --reply-ts ISO
      [--by NAME] (plus common flags)
  drain_queue.py report [--json] [--report-out PATH] (pure read)
  drain_queue.py escalations [--json]   # owner-tier items awaiting the gate

Exit codes: 0 ok (idle/noop included) | 2 usage/validation | 4 a write
landed in the inbox instead (non-fatal) | 1 unexpected.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canonical_git as cg  # noqa: E402
import capture_lesson as cl  # noqa: E402

SCRIPT = "drain_queue.py"
DEFAULT_STATE = "~/.hermes/prompt-writing-drain/"
APPLIER = "drain_queue.py nightly"
CONTRADICTION_MARKERS = re.compile(
    r"\b(always|never|only|must|require|forbid|prohibit|mandatory|optional)\b",
    re.IGNORECASE)


def now_iso(dt=None) -> str:
    return (dt or datetime.now(timezone.utc)).isoformat()


def parse_iso(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


# --------------------------------------------------------------------------
# line budgets
# --------------------------------------------------------------------------
def line_budget(rel: str) -> int | None:
    if rel == cl.SKILL_MD_REL:
        return cg.SKILL_MD_LINE_BUDGET
    if rel.startswith(f"{cl.SKILL_ROOT}/references/"):
        return cg.REFERENCES_FILE_LINE_BUDGET
    return None  # files without a fixed budget are owner-tier anyway


# --------------------------------------------------------------------------
# deterministic dedup / contradiction pre-checks (script side only)
# --------------------------------------------------------------------------
def _norm(text: str) -> str:
    text = re.sub(r"\[[^\]]*·\s*accessed[^\]]*\]", " ", text)
    text = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    return " ".join(w for w in text.split()
                     if w not in ("the", "a", "an", "to", "of", "and", "or",
                                  "in", "for", "on", "is", "are", "it"))


def dedup_precheck(entry_text: str, target_text: str) -> dict:
    t = _norm(entry_text)
    if len(t) < 15:
        return {"duplicate_suspected": False, "matched_line": None}
    for line in (target_text or "").splitlines():
        c = _norm(line)
        if len(c) < 15:
            continue
        if t == c:
            return {"duplicate_suspected": True, "matched_line": line.strip(),
                    "exact": True}
    # cheap containment check after normalization
    if t and f" {t} " in f" {_norm(target_text or '')} ":
        return {"duplicate_suspected": True, "matched_line": None,
                "containment": True}
    return {"duplicate_suspected": False, "matched_line": None}


def contradiction_precheck(entry_text: str, target_text: str) -> dict:
    t_markers = {m.group(1).lower() for m in CONTRADICTION_MARKERS.finditer(
        entry_text)}
    if not t_markers:
        return {"contradiction_suspected": False, "matched_line": None}
    positive = {"always", "must", "require", "mandatory"}
    negative = {"never", "only", "forbid", "prohibit", "optional"}
    for line in (target_text or "").splitlines():
        l_markers = {m.group(1).lower() for m in
                     CONTRADICTION_MARKERS.finditer(line)}
        if not l_markers:
            continue
        shared = t_markers & l_markers
        opposing = ((t_markers & positive and l_markers & negative)
                    or (t_markers & negative and l_markers & positive))
        base_t, base_l = _norm(entry_text), _norm(line)
        if len(base_t) > 15 and len(base_l) > 15:
            overlap = len(set(base_t.split()) & set(base_l.split()))
            if opposing and overlap >= max(3, len(set(base_t.split())) // 3):
                return {"contradiction_suspected": True,
                        "matched_line": line.strip(), "markers": shared}
    return {"contradiction_suspected": False, "matched_line": None}


# --------------------------------------------------------------------------
# admission (re-run on every fire for every non-terminal entry)
# --------------------------------------------------------------------------
def admit(repo, item: dict, meta: dict, status_obj: dict, now: datetime,
          rows: list[dict]) -> dict:
    """Deterministic admission; NEVER an LLM. Returns checks + decision."""
    checks: dict = {}
    reasons: list[str] = []
    status = status_obj.get("status")
    action = meta.get("action", "add-entry")
    target = meta.get("target", "")
    approved = status == "approved-pending-apply"

    # 1. dated allow-listed source / dated field evidence
    src = meta.get("source") or {}
    ctx = meta.get("revision_context") or {}
    evidence_url = src.get("url") or (
        ctx.get("url") if meta.get("kind") == "revision" else None)
    if evidence_url:
        row = next((r for r in rows if r["url"] == evidence_url), None)
        if row is None or row["status"] not in ("active", "retired"):
            checks["dated_allowlisted_source"] = "fail"
            reasons.append(f"stamp URL {evidence_url} is not an "
                           f"allow-list row (checker-blocking defect)")
        elif not cl.is_dated(src.get("access_date")) and action \
                in ("add-entry", "skill-rule", "demote-to-annex"):
            checks["dated_allowlisted_source"] = "fail"
            reasons.append("stamp lacks a valid access_date")
        else:
            checks["dated_allowlisted_source"] = "pass"
    elif meta.get("kind") == "field-lesson" and (meta.get("run_ref")
                                                 or meta.get("session_ref")):
        checks["dated_allowlisted_source"] = "pass(field)"
    else:
        checks["dated_allowlisted_source"] = "fail"
        reasons.append("entry has neither an allow-listed stamp nor a "
                       "run/session field reference")

    # 1b. SKILL.md corroboration threshold (learning-loop.md)
    if action == "skill-rule":
        urls = list(meta.get("corroboration") or [])
        if evidence_url:
            urls.append(evidence_url)
        doms = {cl.registrable_domain(u) for u in urls}
        academic = any(r["publisher_type"] == "academic"
                       and r["url"] in urls for r in cl.active_rows(rows))
        checks["corroboration"] = ("pass" if (len(doms) >= 2 or academic)
                                   else "fail")
        if checks["corroboration"] == "fail":
            reasons.append("universal SKILL.md claim needs two independent "
                           "registrable domains or one academic-basis row")

    # 2. positive phrasing (text-entering actions only)
    if action in ("add-entry", "demote-to-annex", "skill-rule"):
        bad = cl.NEGATIVE_RE.search(meta.get("entry_text", ""))
        checks["positive_phrasing"] = "fail" if bad else "pass"
        if bad:
            reasons.append(f"negative phrasing marker {bad.group(0)!r}; "
                           f"lessons must be positive requirements")

    # 3. fresh-context dedup / contradiction pre-checks vs receiving file
    receiving = target
    target_text = cl.committed_read(repo, receiving) or ""
    if action in ("add-entry", "demote-to-annex"):
        dd = dedup_precheck(meta.get("entry_text", ""), target_text)
        cc = contradiction_precheck(meta.get("entry_text", ""), target_text)
        checks["dedup"] = "fail" if dd["duplicate_suspected"] else "pass"
        checks["contradiction"] = ("fail" if cc["contradiction_suspected"]
                                   else "pass")
        if dd["duplicate_suspected"]:
            reasons.append("near-duplicate of existing target text")
        if cc["contradiction_suspected"]:
            reasons.append("contradiction markers clash with target text")
    else:
        checks["dedup"] = checks["contradiction"] = "n/a"

    # 4. judgment gate (the LLM step belongs to the nightly agent)
    judgment = status_obj.get("judgment")
    verdict = (judgment or {}).get("verdict")
    judgment_required = bool(meta.get("needs_judgment")) or \
        checks.get("dedup") == "fail" or checks.get("contradiction") == "fail"
    if verdict == "duplicate":
        checks["judgment"] = "rejected"
        reasons.append("fresh-context judgment: duplicate")
    elif verdict == "contradicts":
        checks["judgment"] = "rejected"
        reasons.append("fresh-context judgment: contradicts target")
    elif judgment_required and verdict != "dedup-ok":
        checks["judgment"] = "pending"
        if approved:
            # owner approval via the Telegram gate supersedes the LLM
            # judgment gate (the gate reply IS the fresh-context review)
            checks["judgment"] = "pass(gate-approved)"
            judgment_required = False
    else:
        checks["judgment"] = "n/a" if not judgment_required else "ok"
    if verdict == "dedup-ok":
        if checks.get("dedup") == "fail":
            checks["dedup"] = "pass(judged)"
        if checks.get("contradiction") == "fail":
            checks["contradiction"] = "pass(judged)"

    # 5. target under cap
    budget = line_budget(target)
    cap_fail_target = None
    if budget:
        cur = len((cl.committed_read(repo, target) or "").splitlines())
        delta = _delta_lines(action, meta)
        if cur + delta > budget:
            checks["target_under_cap"] = "fail"
            cap_fail_target = target
            reasons.append(f"{target} at {cur}/{budget} lines; +{delta} "
                           f"would breach the budget")
        else:
            checks["target_under_cap"] = f"pass({cur}+{delta}/{budget})"
    else:
        checks["target_under_cap"] = "n/a(owner-tier file)"

    # 6. decision
    hard_reject = (checks["dated_allowlisted_source"] == "fail"
                   or checks["judgment"] == "rejected")
    blocking = [k for k, v in checks.items()
                if v in ("fail", "pending") and k != "target_under_cap"]
    tier = cl.tier_for(target, meta.get("action", "add-entry"))

    if status == "escalated-cap":
        approved_structure = bool(status_obj.get("structure_approved_by"))
        if cap_fail_target is None and approved_structure:
            decision = "cap-release"
        else:
            decision = "cap-hold"
            if not approved_structure:
                reasons.append("escalated-cap unblocks only via an "
                               "owner-approved split/rotate (drain_queue.py "
                               "unblock)")
    elif status == "escalated":
        decision = "wait-gate"
    elif hard_reject:
        decision = "reject"
    elif checks.get("target_under_cap") == "fail":
        decision = "cap-escalate"
    elif approved:
        decision = "apply" if not blocking else "hold"
    elif tier == "owner":
        decision = "escalate"
    elif blocking:
        decision = "hold"
    else:
        decision = "apply"
    return {"seq": item["seq"], "status": status, "tier": tier,
            "action": action, "target": target,
            "kind": meta.get("kind"), "decision": decision,
            "checks": checks, "reasons": reasons,
            "summary": (meta.get("entry_text") or "")[:140],
            "approved_unapplied_hours": (
                (now - parse_iso(status_obj.get("reply_ts_utc"))
                 ).total_seconds() / 3600.0
                if approved and status_obj.get("reply_ts_utc") else None)}


ADDITIVE_ACTIONS = ("add-entry", "skill-rule", "demote-to-annex")


def _delta_lines(action: str, meta: dict) -> int:
    if action not in ADDITIVE_ACTIONS:
        return 0  # restamp/retire/allowlist-edit never add lines
    line = cl.entry_markdown_line(meta)
    return len(line.splitlines()) + 1  # + blank separator


# ---------------------------------------------------------------------------
# promotion version bump (learning-loop.md rule 7 — BINDING)
# ---------------------------------------------------------------------------
_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---", re.DOTALL)
_VERSION_LINE_RE = re.compile(
    r"(?m)^version:\s*['\"]?(\d+)\.(\d+)\.(\d+)['\"]?\s*$")


def _bump_level(applied: list[dict]) -> str:
    """patch = reference fix/re-stamp; minor = new rule/entry; major =
    structure/budget/contradiction rewrite (plan step mapping, rule 7)."""
    actions = {a.get("action") for a in applied}
    if "structure" in actions:
        return "major"
    if actions & {"skill-rule", "allowlist-edit"}:
        return "minor"
    return "patch"


def _version_bump_edits(working, applied: list[dict]) -> dict:
    """Bump the SKILL.md frontmatter version and reconcile the README
    version-table row in the SAME apply commit (contract rule 7). Returns
    {rel: new_text}; returns {} when the fire applied nothing or the
    frontmatter version is unparsable (never crash a fire over formatting).
    """
    edits: dict[str, str] = {}
    if not applied:
        return edits
    skill = working(cl.SKILL_MD_REL)
    m = _FRONTMATTER_RE.search(skill)
    if not m:
        return edits
    block = m.group(1)
    mv = _VERSION_LINE_RE.search(block)
    if not mv:
        return edits
    x, y, z = int(mv.group(1)), int(mv.group(2)), int(mv.group(3))
    level = _bump_level(applied)
    if level == "major":
        x, y, z = x + 1, 0, 0
    elif level == "minor":
        y, z = y + 1, 0
    else:
        z += 1
    new_ver = f"{x}.{y}.{z}"
    new_block = block[:mv.start()] + f"version: {new_ver}" + block[mv.end():]
    edits[cl.SKILL_MD_REL] = skill[:m.start(1)] + new_block + skill[m.end(1):]
    # README version-table row -> new version (first '|' row mentioning
    # prompt-writing/, mirroring check_skill.check_frontmatter_vs_readme)
    readme = working("README.md")
    lines = readme.splitlines()
    reconciled = False
    for i, line in enumerate(lines):
        if "prompt-writing/" in line and line.strip().startswith("|"):
            cells = line.split("|")
            for j, c in enumerate(cells):
                if re.fullmatch(r"\s*\d+\.\d+(\.\d+)?\s*", c):
                    cells[j] = f" {new_ver} "
                    lines[i] = "|".join(cells)
                    reconciled = True
                    break
            break
    if reconciled:
        edits["README.md"] = "\n".join(lines) + "\n"
    return edits


# --------------------------------------------------------------------------
# mutation builders (deterministic text surgery)
# --------------------------------------------------------------------------
def apply_add(text: str, meta: dict) -> str:
    block = cl.entry_markdown_line(meta)
    section = meta.get("section")
    lines = text.rstrip("\n").splitlines()
    if section:
        for i, ln in enumerate(lines):
            if ln.lstrip("# ").strip().lower() == section.strip().lower() \
                    and ln.lstrip().startswith("#"):
                j = i + 1
                while j < len(lines) and not re.match(r"^#{1,3}\s", lines[j]):
                    j += 1
                while j > i + 1 and not lines[j - 1].strip():
                    j -= 1
                lines[j:j] = ["", block] if j < len(lines) else [block]
                return "\n".join(lines) + "\n"
    lines += ["", block] if lines and lines[-1].strip() else [block]
    return "\n".join(lines) + "\n"


def apply_restamp(text: str, url: str, new_date: str) -> tuple[str, bool]:
    pat = re.compile(r"(" + re.escape(url) +
                     r"\s+·\s+accessed\s+)\d{4}-\d{2}-\d{2}")
    new_text, n = pat.subn(r"\g<1>" + new_date, text)
    return new_text, n > 0


def apply_retire(text: str, url: str) -> tuple[str, bool]:
    lines = text.splitlines()
    out, i, removed = [], 0, False
    while i < len(lines):
        if url in lines[i]:
            removed = True
            i += 1
            while i < len(lines) and lines[i].startswith(("  ", "\t")) \
                    and lines[i].strip():
                i += 1
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out) + "\n", removed


def apply_allowlist_type(text: str, url: str, new_type: str) -> str | None:
    """Owner-approved publisher_type cell rewrite for one allow-list row."""
    if new_type not in ("vendor_doc_hub", "academic", "practitioner"):
        return None
    for line in text.splitlines():
        m = re.match(r"^(\|\s*\d+\s*\|\s*" + re.escape(url) +
                     r"\s*\|\s*)(\w+)(\s*\|)", line)
        if m:
            return text.replace(line, m.group(1) + new_type + m.group(3))
    return None


# --------------------------------------------------------------------------
# fire planning + execution
# --------------------------------------------------------------------------
def gather(repo, now: datetime):
    rows = cl.load_allowlist(repo)
    items = cg.read_queue(canonical=repo,
                          statuses=cg.NON_TERMINAL_STATUSES)
    planned = []
    for item in items:
        content = cl.committed_read(repo, item["content_path"]) \
            if item.get("content_path") else None
        meta, _body = cl.parse_entry_content(content or "")
        if meta is None:
            planned.append({"seq": item["seq"], "decision": "reject",
                            "reasons": ["content file has no PW-ENTRY "
                                        "metadata block"],
                            "status": item.get("status")})
            continue
        adm = admit(repo, item, meta, item.get("entry") or {}, now, rows)
        adm["meta"] = meta
        planned.append(adm)
    return rows, planned


def execute(repo, planned, *, canonical, lock_path, inbox_dir) -> dict:
    """One writer sequence: file surgery + status flips + one commit/push."""
    file_edits: dict[str, str] = {}
    flips: list[tuple[int, str, dict]] = []
    outcome = {"applied": [], "escalated": [], "rejected": [],
               "cap_escalated": [], "cap_held": [], "cap_released": [],
               "hold": [], "wait_gate": [], "inbox_drops": []}

    def working(rel: str) -> str:
        return file_edits.get(rel, cl.committed_read(repo, rel) or "")

    for adm in planned:
        seq, decision, meta = adm["seq"], adm["decision"], adm.get("meta") or {}
        st = adm["status"]
        action = adm["action"]
        target = adm["target"]
        if decision == "apply":
            if action in ("add-entry", "skill-rule"):
                new = apply_add(working(target), meta)
                budget = line_budget(target)
                if budget and len(new.splitlines()) > budget:
                    flips.append((seq, "escalated-cap",
                                  {"cap_reason": "budget breached",
                                   "cap_checked_utc": now_iso()}))
                    outcome["cap_escalated"].append(
                        {"seq": seq, "target": target})
                    continue
                file_edits[target] = new
            elif action == "restamp":
                url = (meta.get("revision_context") or {}).get("url")
                if not url:
                    flips.append((seq, st, {
                        "admission_note": "restamp entry lacks "
                                          "revision_context.url",
                        "restamp_failed_utc": now_iso()}))
                    outcome["hold"].append({"seq": seq,
                                            "reason": "restamp-no-url"})
                    continue
                nd = (meta.get("source") or {}).get("access_date") or cl.today()
                new, ok = apply_restamp(working(target), url, nd)
                if not ok:
                    flips.append((seq, st, {
                        "admission_note": f"stamp for {url} not found in "
                                           f"{target}; held for review",
                        "restamp_failed_utc": now_iso()}))
                    outcome["hold"].append({"seq": seq, "reason": "stamp-not-found"})
                    continue
                file_edits[target] = new
            elif action == "retire":
                url = (meta.get("revision_context") or {}).get("url")
                if not url:
                    flips.append((seq, st, {
                        "admission_note": "retire entry lacks "
                                          "revision_context.url",
                        "retire_failed_utc": now_iso()}))
                    outcome["hold"].append({"seq": seq,
                                            "reason": "retire-no-url"})
                    continue
                new, ok = apply_retire(working(target), url)
                if not ok:
                    flips.append((seq, st, {
                        "admission_note": f"stamped entry for {url} already "
                                           f"absent from {target}",
                        "retire_failed_utc": now_iso()}))
                    outcome["hold"].append({"seq": seq,
                                            "reason": "entry-absent"})
                    continue
                file_edits[target] = new
            elif action == "demote-to-annex":
                old_target = (meta.get("revision_context") or {}).get(
                    "old_target") or target
                url = (meta.get("revision_context") or {}).get("url")
                if not url:
                    flips.append((seq, st, {
                        "admission_note": "demote entry lacks "
                                          "revision_context.url",
                        "demote_failed_utc": now_iso()}))
                    outcome["hold"].append({"seq": seq,
                                            "reason": "demote-no-url"})
                    continue
                new_old, ok = apply_retire(working(old_target), url)
                if not ok:
                    flips.append((seq, st, {
                        "admission_note": f"solely-vendor entry not found in "
                                           f"{old_target}",
                        "demote_failed_utc": now_iso()}))
                    outcome["hold"].append({"seq": seq,
                                            "reason": "demote-source-absent"})
                    continue
                annex_text = apply_add(working(cl.ANNEX_REL), meta)
                budget = line_budget(cl.ANNEX_REL)
                if budget and len(annex_text.splitlines()) > budget:
                    flips.append((seq, "escalated-cap",
                                  {"cap_reason": "annex budget breached",
                                   "cap_checked_utc": now_iso()}))
                    outcome["cap_escalated"].append(
                        {"seq": seq, "target": cl.ANNEX_REL})
                    continue
                file_edits[old_target] = new_old
                file_edits[cl.ANNEX_REL] = annex_text
            elif action == "allowlist-edit":
                url = (meta.get("revision_context") or {}).get("url")
                new_type = (meta.get("revision_context") or {}).get(
                    "new_publisher_type")
                new = apply_allowlist_type(working(target), url or "",
                                           new_type or "")
                if new is None:
                    flips.append((seq, st, {
                        "admission_note": f"allow-list row {url} not found "
                                           f"for type edit",
                        "edit_failed_utc": now_iso()}))
                    outcome["hold"].append({"seq": seq,
                                            "reason": "row-edit-not-found"})
                    continue
                file_edits[target] = new
            flips.append((seq, "applied",
                          {"applied_at_utc": now_iso(),
                           "applied_by": APPLIER,
                           "target": target, "action": action}))
            outcome["applied"].append({"seq": seq, "action": action,
                                       "target": target})
        elif decision == "escalate":
            outcome["escalated"].append(escalation_item(adm))
        elif decision == "reject":
            flips.append((seq, "rejected",
                          {"rejected_at_utc": now_iso(),
                           "rejected_by": APPLIER,
                           "reason": "; ".join(adm["reasons"])[:500]}))
            outcome["rejected"].append({"seq": seq,
                                        "reasons": adm["reasons"]})
        elif decision == "cap-escalate":
            flips.append((seq, "escalated-cap",
                          {"cap_reason": "; ".join(adm["reasons"])[:400],
                           "cap_checked_utc": now_iso()}))
            outcome["cap_escalated"].append({"seq": seq, "target": target})
        elif decision == "cap-hold":
            outcome["cap_held"].append({"seq": seq, "target": target})
        elif decision == "cap-release":
            flips.append((seq, "queued",
                          {"cap_unblocked_utc": now_iso(),
                           "note": "owner-approved structure change "
                                   "confirmed; next drain applies"}))
            outcome["cap_released"].append({"seq": seq, "target": target})
        elif decision == "wait-gate":
            outcome["wait_gate"].append({"seq": seq})
        elif decision == "hold":
            if adm["checks"].get("judgment") == "pending":
                outcome["hold"].append({"seq": seq,
                                        "reason": "pending-judgment",
                                        "summary": adm["summary"]})
            else:
                outcome["hold"].append({"seq": seq,
                                        "reasons": adm["reasons"]})

    # learning-loop.md rule 7: every promotion bumps the skill version and
    # reconciles the README row in the SAME commit (patch for reference-tier
    # adds/restamps, minor for owner-tier rule/row edits, major for structure)
    if outcome["applied"]:
        file_edits.update(_version_bump_edits(working, outcome["applied"]))

    if not file_edits and not flips:
        return outcome
    write_set = sorted(set(file_edits))
    try:
        with cg.begin_writer_sequence(write_set, canonical=canonical,
                                      lock_path=lock_path,
                                      inbox_dir=inbox_dir) as s:
            for rel, new in file_edits.items():
                s.write_path(rel, new)
            for seq, new_status, fields in flips:
                s.write_status(seq, new_status, **fields)
            paths = list(file_edits) + [
                cg.paths_for_seq(seq)[1] for seq, _, _ in flips]
            s.commit_and_push(f"prompt-writing: apply "
                              f"({len(outcome['applied'])} applied, "
                              f"{len(flips)} status)", paths)
    except cg.CanonicalGitError as e:
        drop = cg.fire_failure_sink(
            getattr(e, "failure", "drain-failed"),
            payload={"file_edits": file_edits,
                     "flips": [{"seq": sq, "status": stt, "fields": fd}
                               for sq, stt, fd in flips]},
            reason=str(e)[:800], source=SCRIPT,
            extra={"re_drop": True, "capture_id": cg.next_capture_id()},
            canonical=str(repo), inbox_dir=inbox_dir)
        outcome["inbox_drops"].append({"failure": e.failure,
                                       "drop": str(drop)})
    return outcome


def escalation_item(adm: dict) -> dict:
    """Machine-readable owner-gate item for the felix nightly agent to post.
    drain NEVER posts itself."""
    meta = adm.get("meta") or {}
    return {"seq": adm["seq"], "tier": adm["tier"], "target": adm["target"],
            "action": adm["action"], "kind": adm["kind"],
            "summary": adm["summary"],
            "checks": adm["checks"], "reasons": adm["reasons"],
            "recommended": "approve",
            "posted": False, "telegram_post_id": None,
            "gate": "telegram-owner"}


# --------------------------------------------------------------------------
# state + report (report-on-idle; every fire writes one)
# --------------------------------------------------------------------------
def state_dir(cli: str | None) -> Path:
    raw = cli or os.environ.get("AIOS_PW_DRAIN_STATE_DIR") or DEFAULT_STATE
    return Path(raw).expanduser()


def load_state(sd: Path) -> dict:
    f = sd / "state.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def save_state(sd: Path, st: dict) -> None:
    sd.mkdir(parents=True, exist_ok=True)
    tmp = sd / f".state.json.tmp.{os.getpid()}"
    tmp.write_text(json.dumps(st, indent=2, sort_keys=True) + "\n",
                   encoding="utf-8")
    os.replace(tmp, sd / "state.json")


def build_report(repo, planned, outcome, now: datetime, sd: Path,
                 sweep_cache: str | None) -> dict:
    st = load_state(sd)
    lines_md: list[str] = []

    def add(s: str = "") -> None:
        lines_md.append(s)

    add("# prompt-writing nightly drain report")
    add()
    add(f"fire_utc: {now_iso(now)}")
    add(f"last_drain_utc: {st.get('last_drain_utc', 'never')}")
    add("schedule: per felix cron entry (hour binding lives in the job)")
    add()
    add("## Fixed health constants (contract literals)")
    add()
    add("| constant | value |")
    add("|---|---|")
    add(f"| SKILL.md line budget | {cg.SKILL_MD_LINE_BUDGET} |")
    add(f"| each references file | {cg.REFERENCES_FILE_LINE_BUDGET} |")
    add(f"| stale queue | >{cg.STALE_QUEUE_DAYS} days |")
    add(f"| approved-unapplied | >{cg.APPROVED_UNAPPLIED_HOURS}h |")
    add(f"| budget headroom alert | >{cg.BUDGET_HEADROOM_ALERT_PCT}% |")
    add(f"| lock name | {cg.LOCK_NAME} |")
    add(f"| inbox | {cg.INBOX_DIR} |")
    add(f"| push/lock retry attempts | {cg.RETRY_ATTEMPTS} "
        f"(backoff {cg.BACKOFF_BASE_S}s→{cg.BACKOFF_CAP_S}s) |")
    add(f"| sweep interval vendor_doc_hub | "
        f"{cg.SWEEP_INTERVAL_DAYS['vendor_doc_hub']} days |")
    add(f"| sweep interval default | "
        f"{cg.SWEEP_INTERVAL_DAYS['default']} days |")
    add(f"| sweep interval academic | "
        f"{cg.SWEEP_INTERVAL_DAYS['academic']} days |")
    add()

    entries = cg.read_queue(canonical=repo)
    non_terminal = [e for e in entries
                    if e.get("status") in cg.NON_TERMINAL_STATUSES]
    stale = []
    for e in non_terminal:
        created = (e.get("entry") or {}).get("created_at_utc")
        if created and parse_iso(created) < now - timedelta(
                days=cg.STALE_QUEUE_DAYS):
            stale.append(e["seq"])
    approved_late = [a["seq"] for a in planned
                     if a.get("approved_unapplied_hours") is not None
                     and a["approved_unapplied_hours"]
                     > cg.APPROVED_UNAPPLIED_HOURS]

    counts = {
        "queue_total": len(entries),
        "captured_pending": len([e for e in non_terminal
                                 if e.get("status") == "queued"]),
        "drained": len(outcome["applied"]),
        "promoted": len([a for a in outcome["applied"]
                         if a["action"] == "add-entry"]),
        "revised": len([a for a in outcome["applied"]
                        if a["action"] in ("restamp", "retire",
                                           "demote-to-annex")]),
        "pending": len(non_terminal),
        "rejected": len(outcome["rejected"]),
        "cap_escalated": len(outcome["cap_escalated"])
        + len(outcome["cap_held"]),
        "escalated_owner_gate": len(outcome["escalated"])
        + len(outcome["wait_gate"]),
        "stale_over_7d": stale,
        "approved_unapplied_over_24h": approved_late,
    }
    add("## Counts")
    add()
    add(json.dumps(counts, indent=2))
    add()

    add("## Per-file budget utilization")
    add()
    alerts = []
    for rel in [cl.SKILL_MD_REL] + [
            f for f in cl.committed_ls(repo, f"{cl.SKILL_ROOT}/references")
            if f.endswith(".md") and f != f"{cl.SKILL_ROOT}/references"
            "/README.md"]:
        budget = line_budget(rel)
        if not budget:
            continue
        n = len((cl.committed_read(repo, rel) or "").splitlines())
        pct = round(100.0 * n / budget)
        flag = " ALERT>90%" if pct > cg.BUDGET_HEADROOM_ALERT_PCT else ""
        if flag:
            alerts.append(rel)
        add(f"- {rel}: {n}/{budget} ({pct}%){flag}")
    add()

    add("## Per-source last sweep")
    add()
    cache = Path((sweep_cache or os.environ.get("AIOS_PW_SWEEP_CACHE_DIR")
                  or "~/.hermes/prompt-writing-sweep/")).expanduser()
    try:
        rows = cl.load_allowlist(repo)
        for r in rows:
            meta_f = cache / "snap" / \
                f"{hashlib.sha256(r['url'].encode()).hexdigest()}.meta.json"
            last = None
            if meta_f.exists():
                try:
                    last = json.loads(
                        meta_f.read_text(encoding="utf-8")).get("fetched_utc")
                except json.JSONDecodeError:
                    last = None
            add(f"- row {r['n']} ({r['publisher_type']}): access_date "
                f"{r['access_date']}, last_sweep {last or 'never'}")
    except cg.CanonicalUnresolvableError:
        add("- allow-list unavailable")
    add()

    add("## Health signals")
    add()
    add(f"- named signals: {', '.join(cg.health_signals())}")
    if outcome["inbox_drops"]:
        add(f"- this fire made {len(outcome['inbox_drops'])} inbox drop(s) "
            f"under {cg.INBOX_DIR}")
    add(f"- install drift: NOT checked here — check_skill.py ship mode "
        f"asserts every install clean and at origin/master")
    add("- a missing report is itself an unhealthy signal (felix posts "
        "final report placement per learning-loop.md)")

    return {"counts": counts, "alerts": {"budget_over_90pct": alerts,
                                          "stale": stale,
                                          "approved_unapplied_late":
                                              approved_late},
            "markdown": "\n".join(lines_md) + "\n"}


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------
def cmd_run(args) -> int:
    now = parse_iso(args.now)
    try:
        repo = cl.resolve_repo(args.canonical)
    except cg.CanonicalGitError as e:
        print(json.dumps({"result": "error", "failure": e.failure,
                          "reason": str(e)}))
        return 4
    rows, planned = gather(repo, now)
    outcome = execute(repo, planned, canonical=args.canonical,
                      lock_path=args.lock_path, inbox_dir=args.inbox_dir)
    sd = state_dir(args.state_dir)
    st = load_state(sd)
    idle = not any(outcome[k] for k in ("applied", "rejected",
                                        "cap_escalated", "cap_released"))
    st.update({"last_fire_utc": now_iso(now),
               "last_drain_utc": st.get("last_drain_utc"),
               "last_idle": idle})
    if not idle:
        st["last_drain_utc"] = now_iso(now)
    hist = st.get("history", [])[-30:]
    hist.append({"fire_utc": now_iso(now), "idle": idle,
                 "applied": len(outcome["applied"]),
                 "rejected": len(outcome["rejected"]),
                 "escalated": len(outcome["escalated"]),
                 "cap_escalated": len(outcome["cap_escalated"])})
    st["history"] = hist[-31:]
    report = build_report(repo, planned, outcome, now, sd, args.sweep_cache)
    save_state(sd, st)
    rp = Path(args.report_out).expanduser() if args.report_out \
        else sd / "report-latest.md"
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(report["markdown"], encoding="utf-8")
    out = {"result": "ok", "fire_utc": now_iso(now), "idle": idle,
           "applied": outcome["applied"],
           "escalations": outcome["escalated"],
           "pending_judgment": [h for h in outcome["hold"]
                                if h.get("reason") == "pending-judgment"],
           "hold": outcome["hold"], "rejected": outcome["rejected"],
           "cap_escalated": outcome["cap_escalated"],
           "cap_held": outcome["cap_held"],
           "cap_released": outcome["cap_released"],
           "wait_gate": outcome["wait_gate"],
           "inbox_drops": outcome["inbox_drops"],
           "report": str(rp), "report_alerts": report["alerts"]}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 4 if outcome["inbox_drops"] else 0


def _single_entry_admit(repo, seq: int, now: datetime):
    rows = cl.load_allowlist(repo)
    items = cg.read_queue(canonical=repo, statuses=cg.NON_TERMINAL_STATUSES)
    item = next((it for it in items if it["seq"] == seq), None)
    if item is None:
        return None, rows
    content = cl.committed_read(repo, item["content_path"]) \
        if item.get("content_path") else None
    meta, _ = cl.parse_entry_content(content or "")
    if meta is None:
        return {"seq": seq, "decision": "reject",
                "reasons": ["missing PW-ENTRY metadata"],
                "status": item.get("status")}, rows
    adm = admit(repo, item, meta, item.get("entry") or {}, now, rows)
    adm["meta"] = meta
    return adm, rows


def cmd_judge(args) -> int:
    now = parse_iso(args.now)
    repo = cl.resolve_repo(args.canonical)
    try:
        with cg.begin_writer_sequence([], canonical=args.canonical,
                                      lock_path=args.lock_path,
                                      inbox_dir=args.inbox_dir) as s:
            items = s.list_queue(statuses=cg.NON_TERMINAL_STATUSES)
            item = next((it for it in items if it["seq"] == args.seq), None)
            if item is None:
                print(json.dumps({"result": "noop",
                                  "reason": f"seq {args.seq} not non-terminal"}))
                return 2
            status_rel = s.write_status(
                args.seq, item["status"],
                judgment={"verdict": args.verdict, "by": args.by or "nightly-agent",
                          "note": args.note or "", "ts_utc": now_iso(now)})
            s.commit_and_push(f"prompt-writing: judgment {args.seq} "
                              f"{args.verdict}", [status_rel])
    except cg.CanonicalGitError as e:
        print(json.dumps({"result": "error", "failure": e.failure,
                          "reason": str(e)}, indent=2))
        return 4
    result = {"result": "recorded", "seq": args.seq,
              "verdict": args.verdict}
    if not args.no_apply:
        adm, _rows = _single_entry_admit(repo, args.seq, now)
        if adm and adm["decision"] == "apply":
            outcome = execute(repo, [adm], canonical=args.canonical,
                              lock_path=args.lock_path,
                              inbox_dir=args.inbox_dir)
            result["applied"] = outcome["applied"]
            result["note"] = "admission passed; applied in this call"
        else:
            result["note"] = ("admission not yet passable; next drain run "
                              "re-admits")
            result["decision"] = adm["decision"] if adm else "gone"
    print(json.dumps(result, indent=2))
    return 0


def cmd_flip(args) -> int:
    """Queued -> approved-pending-apply (approve) EXACTLY ONCE.

    First responder wins: the first flip writes reply_ts_utc; later or
    duplicate flips are no-ops that KEEP the first reply-time stamp.
    Callable by the felix agent handling a Telegram reply or by the nightly
    ingesting gate replies — identical semantics either way.
    """
    target_map = {"approve": "approved-pending-apply",
                  "reject": "rejected", "escalate": "escalated"}
    new_status = target_map[args.decision]
    current = res = None
    try:
        with cg.begin_writer_sequence([], canonical=args.canonical,
                                      lock_path=args.lock_path,
                                      inbox_dir=args.inbox_dir) as s:
            items = s.list_queue()
            item = next((it for it in items if it["seq"] == args.seq), None)
            if item is None:
                print(json.dumps({"result": "noop",
                                  "reason": f"seq {args.seq} not in queue"}))
                return 0
            obj = item.get("entry") or {}
            current = obj.get("status")
            if current != "queued":
                print(json.dumps({
                    "result": "noop", "seq": args.seq,
                    "reason": f"first responder already acted (status "
                              f"{current!r}); first reply-time stamp kept",
                    "reply_ts_utc": obj.get("reply_ts_utc")}, indent=2))
                return 0
            fields = {"reply_ts_utc": args.reply_ts, "gate": "telegram-owner",
                      "acted_by": args.by or "owner",
                      "acted_at_utc": now_iso()}
            if new_status == "approved-pending-apply":
                fields["approved_by"] = args.by or "owner"
            elif new_status == "rejected":
                fields["rejected_by"] = args.by or "owner"
                fields["reason"] = args.note or "owner rejected via gate"
            status_rel = s.write_status(args.seq, new_status, **fields)
            res = s.commit_and_push(f"prompt-writing: status {args.seq} "
                                    f"{args.decision}", [status_rel])
        print(json.dumps({"result": "flipped", "seq": args.seq,
                          "from": current, "to": new_status,
                          "reply_ts_utc": args.reply_ts,
                          "commit_sha": (res or {}).get("commit_sha")},
                         indent=2))
        return 0
    except cg.CanonicalGitError as e:
        print(json.dumps({"result": "error", "failure": e.failure,
                          "reason": str(e)}, indent=2))
        return 4


def cmd_unblock(args) -> int:
    """escalated-cap -> queued, gated on an owner-approved structure change.

    The named unblock is an owner-approved split/rotate of the over-cap
    file WITHIN its class; recording it here lets the NEXT drain's admission
    re-run apply the entry (this fire does not apply).
    """
    try:
        with cg.begin_writer_sequence([], canonical=args.canonical,
                                      lock_path=args.lock_path,
                                      inbox_dir=args.inbox_dir) as s:
            items = s.list_queue()
            item = next((it for it in items if it["seq"] == args.seq), None)
            if item is None:
                print(json.dumps({"result": "noop",
                                  "reason": f"seq {args.seq} not in queue"}))
                return 0
            obj = item.get("entry") or {}
            if obj.get("status") != "escalated-cap":
                print(json.dumps({
                    "result": "noop", "seq": args.seq,
                    "reason": f"status is {obj.get('status')!r}, not "
                              f"escalated-cap"}, indent=2))
                return 0
            if not args.reply_ts or not args.by:
                print(json.dumps({
                    "result": "validation-error",
                    "problem": "unblock requires --reply-ts and --by "
                               "(owner-approved split/rotate via the gate)"},
                    indent=2))
                return 2
            status_rel = s.write_status(
                args.seq, "queued",
                structure_change=args.structure,
                structure_approved_by=args.by,
                structure_reply_ts_utc=args.reply_ts,
                unblocked_by=APPLIER)
            s.commit_and_push(f"prompt-writing: status {args.seq} "
                              f"cap-unblock ({args.structure})", [status_rel])
        print(json.dumps({"result": "unblocked", "seq": args.seq,
                          "structure": args.structure,
                          "note": "next drain applies"}, indent=2))
        return 0
    except cg.CanonicalGitError as e:
        print(json.dumps({"result": "error", "failure": e.failure,
                          "reason": str(e)}, indent=2))
        return 4


def cmd_report(args) -> int:
    now = parse_iso(args.now)
    repo = cl.resolve_repo(args.canonical)
    _rows, planned = gather(repo, now)
    empty = {k: [] for k in ("applied", "escalated", "rejected",
                             "cap_escalated", "cap_held", "cap_released",
                             "hold", "wait_gate", "inbox_drops")}
    report = build_report(repo, planned, empty, now, state_dir(args.state_dir),
                          args.sweep_cache)
    if args.report_out:
        rp = Path(args.report_out).expanduser()
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(report["markdown"], encoding="utf-8")
    if args.json:
        print(json.dumps({"counts": report["counts"],
                          "alerts": report["alerts"]}, indent=2,
                         ensure_ascii=False))
    else:
        print(report["markdown"])
    return 0


def cmd_escalations(args) -> int:
    now = parse_iso(args.now)
    repo = cl.resolve_repo(args.canonical)
    _rows, planned = gather(repo, now)
    items = [escalation_item(a) for a in planned
             if a["decision"] == "escalate" or a["status"] == "escalated"]
    print(json.dumps({"gate": "telegram-owner", "posted_by": "felix nightly "
                      "(scripts never post)", "items": items}, indent=2,
                     ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="drain_queue.py",
        description="Nightly applier + owner-gate escalation source for the "
                    "prompt-writing learning loop.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--canonical")
        p.add_argument("--lock-path")
        p.add_argument("--inbox-dir")
        p.add_argument("--json", action="store_true")

    p = sub.add_parser("run", help="full nightly fire: re-admit everything "
                       "non-terminal, apply what passes, emit escalations")
    p.add_argument("--report-out")
    p.add_argument("--now")
    p.add_argument("--state-dir")
    p.add_argument("--sweep-cache")
    common(p)

    p = sub.add_parser("judge", help="admission CLI: record the fresh-context "
                       "LLM judgment made by the nightly agent")
    p.add_argument("--seq", type=int, required=True)
    p.add_argument("--verdict", required=True,
                   choices=["dedup-ok", "duplicate", "contradicts"])
    p.add_argument("--by")
    p.add_argument("--note")
    p.add_argument("--no-apply", action="store_true",
                   help="record the judgment only; next drain applies")
    p.add_argument("--now")
    common(p)

    p = sub.add_parser("flip", help="gate reply: queued -> "
                       "approved-pending-apply exactly once "
                       "(first responder wins)")
    p.add_argument("--seq", type=int, required=True)
    p.add_argument("--decision", required=True,
                   choices=["approve", "reject", "escalate"])
    p.add_argument("--reply-ts", required=True,
                   help="reply-time stamp of the FIRST reply (kept forever)")
    p.add_argument("--by")
    p.add_argument("--note")
    common(p)

    p = sub.add_parser("unblock", help="record owner-approved split/rotate "
                       "that unblocks escalated-cap")
    p.add_argument("--seq", type=int, required=True)
    p.add_argument("--structure", required=True, choices=["split", "rotate"])
    p.add_argument("--reply-ts", required=True)
    p.add_argument("--by")
    common(p)

    p = sub.add_parser("report", help="write the health report without "
                       "mutating the queue")
    p.add_argument("--report-out")
    p.add_argument("--now")
    p.add_argument("--state-dir")
    p.add_argument("--sweep-cache")
    common(p)

    p = sub.add_parser("escalations", help="current owner-tier items for the "
                       "felix agent to post to the Telegram gate")
    p.add_argument("--now")
    common(p)

    args = ap.parse_args(argv)
    handlers = {"run": cmd_run, "judge": cmd_judge, "flip": cmd_flip,
                "unblock": cmd_unblock, "report": cmd_report,
                "escalations": cmd_escalations}
    try:
        return handlers[args.cmd](args)
    except cg.CanonicalGitError as e:
        print(json.dumps({"result": "error", "failure": e.failure,
                          "reason": str(e)[:400],
                          "drop": str(e.drop) if e.drop else None}, indent=2))
        return 4
    except FileNotFoundError as e:
        print(json.dumps({"result": "validation-error",
                          "problem": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
