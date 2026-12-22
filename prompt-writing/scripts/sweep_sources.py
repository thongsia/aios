#!/usr/bin/env python3
"""sweep_sources.py — bidirectional sweep of the source allow-list.

The sweep is NOT a free crawl: it re-reads only allow-list rows whose
watermark (last verified date) has aged past their publisher_type interval
(vendor_doc_hub 14d / default 30d / academic 90d; per-source override is an
owner-tier row note). Behind the watermark cursor it queues, in both
directions:

  * new candidates from material newer than the snapshot, and
  * revision candidates — restamp, demote-to-annex, retire-proposal — for
    every committed entry stamped from the re-read row whose guidance
    changed, went unreachable, or was retired. Revisions are handled at
    their TARGET FILE's tier (retiring a SKILL.md rule is owner-tier) and
    counted as `revised` in the report.

A publisher_type flip queues the owner-tier row edit PLUS tier-routed
per-stamped-entry revisions covering all six enum transitions:

  vendor_doc_hub -> academic      upgrade: owner-only (restamp via gate)
  academic       -> vendor_doc_hub SKILL.md rules below threshold ->
                                   owner-tier retire-proposal; reference
                                   entries resting solely on this row ->
                                   demote-to-annex
  academic       -> practitioner  SKILL.md rules below threshold ->
                                   owner-tier retire-proposal; reference restamp
  vendor_doc_hub -> practitioner  restamp (SKILL.md edits owner-tier anyway)
  practitioner   -> vendor_doc_hub reference entries resting solely on this
                                   row / now vendor-specific -> demote-to-annex
  practitioner   -> academic      upgrade: owner-only (restamp via gate)

Annex entries survive any flip (no per-entry candidate). Keeping an entry
requires it still qualifies under its target file's tier rule with the new
type.

Fetching is stdlib urllib WITH a stub layer for tests (no mandatory live
network): a fixture file <cache>/<sha256(url)>.fixture (raw text or JSON
{status,last_modified,text}) short-circuits the network; `--offline` forces
fixture/cache-only semantics. All network happens OUTSIDE the writer lock;
each queued candidate lands through its own writer sequence (capture_lesson.
write_queue_entry). Scripts never post to Telegram, never call an LLM.

CLI:
  sweep_sources.py run [--now ISO] [--url U]... [--rows N...] [--offline]
      [--dry-run] [--max-new N] [--flip URL=TYPE]... [--force] [--no-new]
      [--cache-dir DIR] [--timeout S] [--canonical P] [--lock-path P]
      [--inbox-dir D] [--json]
  sweep_sources.py status [--cache-dir DIR] [--json]

Exit codes: 0 ok (incl. idle) | 2 usage | 4 a candidate landed in the inbox
(non-fatal) | 1 unexpected.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canonical_git as cg  # noqa: E402
import capture_lesson as cl  # noqa: E402  (shared entry format + writer)

SCRIPT = "sweep_sources.py"
DEFAULT_CACHE = "~/.hermes/prompt-writing-sweep/"

SWEEP_FILES = (
    cl.SKILL_MD_REL,
    f"{cl.SKILL_ROOT}/references/techniques.md",
    f"{cl.SKILL_ROOT}/references/pitfalls.md",
    cl.ANNEX_REL,
)
PROMPT_TOKEN_RE = re.compile(
    r"prompt|example|output|context|instruct|chain|decompos|format|eval|",
    re.IGNORECASE)
VENDOR_TOKEN_RE = re.compile(
    r"\b(claude|gpt|gemini|openai|anthropic|copilot|vertex|bedrock)\b",
    re.IGNORECASE)
STOPWORDS = set(
    "the a an and or but with from that this these those into your its are "
    "was were will can should use using when while for to of in on as by "
    "not which what how".split())


# --------------------------------------------------------------------------
# cache / watermark plumbing
# --------------------------------------------------------------------------
def cache_root(cli_dir: str | None) -> Path:
    raw = cli_dir or os.environ.get("AIOS_PW_SWEEP_CACHE_DIR") or DEFAULT_CACHE
    return Path(raw).expanduser()


def url_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def parse_iso(value: str) -> date:
    return date.fromisoformat(value[:10])


def row_watermark(row: dict, meta: dict | None) -> date:
    dates = []
    if row.get("access_date"):
        try:
            dates.append(parse_iso(row["access_date"]))
        except ValueError:
            pass
    if meta and meta.get("fetched_utc"):
        try:
            dates.append(parse_iso(meta["fetched_utc"]))
        except ValueError:
            pass
    return max(dates) if dates else date(1970, 1, 1)


def sweep_interval_days(publisher_type: str) -> int:
    return cg.SWEEP_INTERVAL_DAYS.get(publisher_type,
                                      cg.SWEEP_INTERVAL_DAYS["default"])


def is_due(row: dict, meta: dict | None, now: date) -> tuple[bool, int]:
    interval = sweep_interval_days(row.get("publisher_type", ""))
    age_days = (now - row_watermark(row, meta)).days
    return age_days >= interval, interval


# --------------------------------------------------------------------------
# fetch layer (stdlib urllib + fixture stub; never inside the lock)
# --------------------------------------------------------------------------
def fetch(url: str, *, cache: Path, offline: bool, timeout: float) -> dict:
    """Return {ok, status, text, sha256, last_modified, via, error}."""
    fixture = cache / f"{url_key(url)}.fixture"
    if fixture.exists():
        raw = fixture.read_text(encoding="utf-8")
        status, text, last_mod = 200, raw, None
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and "text" in obj:
                status = int(obj.get("status", 200))
                text = obj.get("text", "")
                last_mod = obj.get("last_modified")
        except json.JSONDecodeError:
            pass
        return _fetch_result(status, text, last_mod, "fixture")
    if offline:
        return {"ok": False, "status": 0, "text": None, "sha256": None,
                "last_modified": None, "via": "offline",
                "error": "offline mode and no fixture"}
    req = urllib.request.Request(
        url, headers={"User-Agent": "prompt-writing-sweep/2.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            last_mod = resp.headers.get("Last-Modified")
            return _fetch_result(resp.status, body, last_mod, "network")
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "text": None, "sha256": None,
                "last_modified": None, "via": "network",
                "error": f"HTTP {e.code}"}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {"ok": False, "status": 0, "text": None, "sha256": None,
                "last_modified": None, "via": "network", "error": str(e)[:200]}


def _fetch_result(status: int, text: str, last_mod, via: str) -> dict:
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return {"ok": 200 <= status < 300, "status": status, "text": text,
            "sha256": sha, "last_modified": last_mod, "via": via, "error": None}


def load_snapshot(cache: Path, url: str) -> tuple[str | None, dict | None]:
    key = url_key(url)
    snap = cache / "snap" / f"{key}.md"
    meta = cache / "snap" / f"{key}.meta.json"
    if not snap.exists():
        return None, None
    obj = None
    if meta.exists():
        try:
            obj = json.loads(meta.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            obj = None
    return snap.read_text(encoding="utf-8"), obj


def save_snapshot(cache: Path, url: str, text: str, fetched: dict) -> None:
    (cache / "snap").mkdir(parents=True, exist_ok=True)
    key = url_key(url)
    (cache / "snap" / f"{key}.md").write_text(text, encoding="utf-8")
    (cache / "snap" / f"{key}.meta.json").write_text(json.dumps({
        "fetched_utc": datetime.now(timezone.utc).isoformat(),
        "sha256": fetched["sha256"], "status": fetched["status"],
        "via": fetched["via"]}, indent=2) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------
# stamp scanning: committed entries stamped from a row's URL
# --------------------------------------------------------------------------
def content_files(repo) -> list[str]:
    files = [f for f in SWEEP_FILES if cl.committed_read(repo, f) is not None]
    files += [f for f in cl.committed_ls(repo, f"{cl.SKILL_ROOT}/references/harvest")
              if f.endswith(".md")]
    return files


def extract_item(lines: list[str], idx: int) -> tuple[list[str], int]:
    """Item = stamped line + following indented continuation lines."""
    item = [lines[idx]]
    j = idx + 1
    while j < len(lines):
        nxt = lines[j]
        if nxt.startswith(("  ", "\t")) and nxt.strip():
            item.append(nxt)
            j += 1
        else:
            break
    return item, j


def keywords_of(text: str, limit: int = 6) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9-]{3,}", text.lower())
    seen, out = set(), []
    for w in words:
        if w in STOPWORDS or w in seen:
            continue
        seen.add(w)
        out.append(w)
        if len(out) >= limit:
            break
    return out


def stamped_entries(repo, url: str) -> list[dict]:
    """All committed guidance items carrying a stamp for `url`."""
    out = []
    for rel in content_files(repo):
        text = cl.committed_read(repo, rel) or ""
        lines = text.splitlines()
        for i, line in enumerate(lines):
            stamps = cl.STAMP_RE.findall(line)
            if any(u == url for u, _ in stamps):
                item, _end = extract_item(lines, i)
                item_text = " ".join(l.strip() for l in item)
                out.append({
                    "target": rel, "line_no": i + 1, "item_text": item_text,
                    "stamps": [{"url": u, "date": d} for u, d in stamps],
                    "keywords": keywords_of(item_text),
                    "is_annex": rel == cl.ANNEX_REL,
                    "is_skill_md": rel == cl.SKILL_MD_REL,
                })
    return out


# --------------------------------------------------------------------------
# deterministic decision core (plan step 11 routing)
# --------------------------------------------------------------------------
def classify_fetch(fetched: dict) -> str:
    if fetched["ok"]:
        return "ok"
    if fetched["status"] in (404, 410, 40410):
        return "retired"
    return "unreachable"


def guidance_supported(item: dict, text: str) -> bool:
    """Deterministic check: does the fetched page still carry the guidance?"""
    kws = item.get("keywords") or keywords_of(item["item_text"])
    if not kws:
        return True
    low = text.lower()
    return any(k in low for k in kws)


def sole_support(item: dict, url: str) -> bool:
    return bool(item["stamps"]) and all(s["url"] == url for s in item["stamps"])


def skill_md_threshold_holds(repo, item: dict, url: str) -> bool:
    """SKILL.md rule stays if >=2 independent registrable domains remain or
    another academic stamp survives (learning-loop.md corroboration rule)."""
    urls = {s["url"] for s in item["stamps"] if s["url"] != url}
    if len({cl.registrable_domain(u) for u in urls}) >= 2:
        return True
    rows = cl.load_allowlist(repo)
    return any(r["publisher_type"] == "academic" and r["url"] in urls
               for r in cl.active_rows(rows))


def plan_revision_candidates(repo, row: dict, fetched: dict, state: str,
                             flipped_to: str | None) -> list[dict]:
    """Return candidate specs for stamped entries of `row` (no writes).

    state: 'ok' | 'changed' | 'unreachable' | 'retired' | 'unchanged'.
    flipped_to: new publisher_type when a flip was detected, else None.
    """
    url = row["url"]
    old_type = row.get("publisher_type", "")
    new_type = flipped_to or old_type
    entries = stamped_entries(repo, url)
    cands: list[dict] = []

    def base_ctx(reason, **extra):
        ctx = {"url": url, "row_n": row["n"], "reason": reason,
               "old_publisher_type": old_type,
               "new_publisher_type": new_type,
               "old_access_date": row.get("access_date"),
               "old_target": None,
               "fetched_utc": datetime.now(timezone.utc).isoformat()}
        ctx.update(extra)
        return ctx

    def candidate(action, item, reason, *, target=None, entry_text=None,
                  needs_judgment=None, ctx=None):
        target = target or item["target"]
        ctx = ctx or base_ctx(reason)
        ctx.setdefault("old_target", item["target"])
        churn = (f"revised by sweep {datetime.now(timezone.utc).date()} "
                 f"({reason}; source {old_type}"
                 + (f" -> {new_type} flip" if flipped_to else "") + ")")
        meta = cl.build_meta(
            kind="revision", action=action, target=target,
            entry_text=entry_text or item["item_text"],
            source={"url": url, "publisher_type": new_type,
                    "access_date": cl.today(), "churn_note": churn},
            keywords=item.get("keywords") or [],
            revision_context=ctx or base_ctx(reason),
            needs_judgment=(needs_judgment if needs_judgment is not None
                           else action in ("demote-to-annex", "retire")),
            source_script=SCRIPT,
            origin={"channel": "sweep", "sweep_row": row["n"]})
        cands.append({"meta": meta, "count": "revised"})

    for item in entries:
        if flipped_to is not None:
            cands.extend(_flip_routing(repo, item, row, flipped_to,
                                       base_ctx, candidate))
            continue
        if state in ("unchanged",):
            continue
        if item["is_annex"] and state == "changed":
            # annex rows are dated by design: a changed source re-stamps.
            candidate("restamp", item, "guidance changed",
                      needs_judgment=False)
            continue
        if state in ("unreachable", "retired"):
            # Annex entries survive flips; unreachable/retired annex rows get
            # a retire-PROPOSAL whose fate rests on the judgment gate.
            candidate("retire", item, state)
            continue
        # state == 'changed' and reachable
        if guidance_supported(item, fetched["text"] or ""):
            candidate("restamp", item, "guidance changed",
                      needs_judgment=False)
        else:
            candidate("retire", item, "guidance no longer present")
    return cands


def _flip_routing(repo, item, row, flipped_to, base_ctx, candidate):
    """The six-transition routing table; annex entries survive any flip."""
    url, old = row["url"], row.get("publisher_type", "")
    pair = (old, flipped_to)
    out: list[dict] = []

    def cand(action, reason, **kw):
        # candidate() appends; capture its side effect via closure
        candidate(action, item, reason, **kw)

    if item["is_annex"]:
        return out  # annex entries survive any publisher_type flip

    if item["is_skill_md"]:
        if old == "academic" and flipped_to in ("vendor_doc_hub",
                                                "practitioner"):
            if not skill_md_threshold_holds(repo, item, url):
                cand("retire", f"type flip {old}->{flipped_to} drops rule "
                               f"below universal threshold")
            else:
                cand("restamp", f"type flip {old}->{flipped_to}; corroboration "
                                f"still holds (owner-tier restamp)")
        elif flipped_to == "academic":
            # vendor-to-academic upgrades are owner-only
            cand("restamp", f"upgrade {old}->academic is owner-only; "
                            f"restamp via gate")
        else:
            cand("restamp", f"type flip {old}->{flipped_to} "
                            f"(SKILL.md edits are owner-tier)")
        return out

    # reference tier (techniques/pitfalls/harvest)
    if flipped_to == "vendor_doc_hub" and (
            sole_support(item, url) or VENDOR_TOKEN_RE.search(
                re.sub(r"\[[^\]]*\]", " ", item["item_text"]))):
        cand("demote-to-annex",
             f"entry rests solely on vendor_doc_hub evidence / is "
             f"vendor-specific after {old}->vendor_doc_hub",
             target=cl.ANNEX_REL,
             entry_text=strip_bullet(item["item_text"]),
             # base_ctx pre-sets old_target=None, so the candidate()
             # setdefault never fires: pass the source file explicitly or
             # apply-side retirement looks in the annex and holds
             # 'demote-source-absent' forever.
             ctx=base_ctx(
                 f"entry rests solely on vendor_doc_hub evidence / is "
                 f"vendor-specific after {old}->vendor_doc_hub",
                 old_target=item["target"]))
        return out
    cand("restamp", f"type flip {old}->{flipped_to}; entry still qualifies")
    return out


def strip_bullet(text: str) -> str:
    text = re.sub(r"^[-*]\s*", "", text.strip())
    text = re.sub(r"\[[^\]]*·\s*accessed[^\]]*\]", "", text)  # re-stamped on apply
    return " ".join(text.split())


def heuristic_flip(row: dict, url: str) -> tuple[str, str] | None:
    """Conservative owner-confirmable classification drift detection."""
    path = re.sub(r"^https?://[^/]+", "", url)
    pt = row.get("publisher_type")
    if pt == "vendor_doc_hub" and re.search(r"/(blog|news|articles?)/", path):
        return ("practitioner", "path moved out of a doc hub")
    if pt == "practitioner" and re.search(r"/(docs|guides|reference)/", path):
        return ("vendor_doc_hub", "path moved into a doc hub")
    return None


def new_candidates(repo, row: dict, old_snapshot: str | None,
                   fetched: dict, max_new: int) -> list[dict]:
    """Bidirectional 'new' direction: material newer than the watermark.

    First-ever fetch (no snapshot): the whole fetched page is post-watermark
    material, so every qualifying bullet is a candidate (bounded by max_new).
    """
    if max_new <= 0:
        return []
    old_set = {l.strip() for l in (old_snapshot or "").splitlines()
               if l.strip()}
    target = (cl.ANNEX_REL
              if row.get("publisher_type") == "vendor_doc_hub"
              else f"{cl.SKILL_ROOT}/references/techniques.md")
    existing = (cl.committed_read(repo, target) or "")
    queued_blob = " ".join(
        (cl.committed_read(repo, it["content_path"]) or "").lower()
        for it in cg.read_queue(canonical=repo))
    out: list[dict] = []
    for line in (fetched["text"] or "").splitlines():
        s = line.strip().strip("#* ").strip()
        if len(s) < 40 or len(s) > 400 or s in old_set:
            continue
        if not PROMPT_TOKEN_RE.search(s):
            continue
        if near_duplicate(s, existing) or s.lower() in queued_blob:
            continue
        meta = cl.build_meta(
            kind="sweep-new", action="add-entry", target=target,
            entry_text=strip_bullet(s),
            source={"url": row["url"],
                    "publisher_type": row.get("publisher_type", ""),
                    "access_date": cl.today()},
            keywords=keywords_of(s), needs_judgment=True,
            source_script=SCRIPT,
            origin={"channel": "sweep new-candidate", "sweep_row": row["n"]})
        out.append({"meta": meta, "count": "new"})
        if len(out) >= max_new:
            break
    return out


def near_duplicate(text: str, corpus: str, threshold: float = 0.85) -> bool:
    t = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    t = " ".join(w for w in t.split() if w not in STOPWORDS)
    for line in corpus.splitlines():
        c = re.sub(r"[^a-z0-9 ]+", " ", line.lower())
        c = " ".join(w for w in c.split() if w not in STOPWORDS)
        if len(c) < 20 or len(t) < 20:
            continue
        if SequenceMatcher(None, t, c).ratio() >= threshold:
            return True
    return False


# --------------------------------------------------------------------------
# run
# --------------------------------------------------------------------------
def run(args) -> int:
    now = parse_iso(args.now) if args.now else \
        datetime.now(timezone.utc).date()
    cache = cache_root(args.cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    try:
        repo = cl.resolve_repo(args.canonical)
        rows = cl.load_allowlist(repo)
    except cg.CanonicalUnresolvableError as e:
        print(json.dumps({"result": "error", "failure": e.failure,
                          "reason": str(e)}))
        return 4
    flips = {}
    for spec in args.flip or []:
        u, _, t = spec.partition("=")
        if t not in ("vendor_doc_hub", "academic", "practitioner"):
            print(json.dumps({"result": "usage-error",
                              "problem": f"bad --flip {spec!r}"}))
            return 2
        flips[u] = t

    report = {"result": "ok", "now": now.isoformat(), "rows_checked": 0,
              "due": [], "skipped_not_due": [], "queued_new": [],
              "queued_revisions": [], "queued_row_edits": [],
              "fetch_failures": [], "inbox_drops": [], "dry_run": args.dry_run}
    any_drop = False

    for row in rows:
        if args.url and row["url"] not in args.url:
            continue
        if args.rows and row["n"] not in args.rows:
            continue
        if row["status"] != "active":
            continue
        report["rows_checked"] += 1
        _, meta = load_snapshot(cache, row["url"])
        due, interval = is_due(row, meta, now)
        if not (due or args.force or (args.url and row["url"] in args.url)):
            report["skipped_not_due"].append(
                {"row": row["n"], "url": row["url"], "interval_days": interval,
                 "watermark": row_watermark(row, meta).isoformat()})
            continue
        report["due"].append({"row": row["n"], "url": row["url"],
                              "interval_days": interval})
        fetched = fetch(row["url"], cache=cache, offline=args.offline,
                        timeout=args.timeout)
        old_snapshot, _ = load_snapshot(cache, row["url"])
        state = classify_fetch(fetched)
        if state == "ok" and old_snapshot is not None:
            if fetched["sha256"] == (meta or {}).get("sha256"):
                state = "unchanged"
            else:
                state = "changed"
        elif state == "ok":
            state = "changed"  # first fetch: full read, treat as material
        if not fetched["ok"]:
            report["fetch_failures"].append(
                {"row": row["n"], "url": row["url"], "state": state,
                 "error": fetched["error"]})

        flipped_to = flips.get(row["url"])
        if flipped_to is None and fetched["ok"]:
            h = heuristic_flip(row, row["url"])
            if h:
                flipped_to = h[0]
                report.setdefault("heuristic_flips", []).append(
                    {"row": row["n"], "url": row["url"], "to": h[0],
                     "signal": h[1]})
        if flipped_to is not None and state == "unchanged":
            state = "changed"  # a flip is a revision event even on stable text

        candidates: list[dict] = []
        if state in ("changed", "unreachable", "retired"):
            candidates += plan_revision_candidates(
                repo, row, fetched, state, flipped_to)
            if state == "changed" and not args.no_new:
                candidates += new_candidates(
                    repo, row, old_snapshot, fetched,
                    0 if args.dry_run else args.max_new)
        if flipped_to is not None:
            candidates.insert(0, {
                "meta": cl.build_meta(
                    kind="revision", action="allowlist-edit",
                    target=cl.ALLOWLIST_REL,
                    entry_text=(f"publisher_type for {row['url']}: "
                                f"{row['publisher_type']} -> {flipped_to} "
                                f"(owner-tier row edit; detection: "
                                f"{'operator --flip' if row['url'] in flips else 'sweep heuristic'})"),
                    source=None,
                    revision_context={"url": row["url"], "row_n": row["n"],
                                      "reason": "publisher_type-change",
                                      "old_publisher_type":
                                          row["publisher_type"],
                                      "new_publisher_type": flipped_to},
                    needs_judgment=False, source_script=SCRIPT,
                    origin={"channel": "sweep flip row-edit",
                            "sweep_row": row["n"]}),
                "count": "row_edit"})

        for cand in candidates:
            meta = cand["meta"]
            key = {"new": "queued_new", "revised": "queued_revisions",
                   "row_edit": "queued_row_edits"}[cand["count"]]
            if args.dry_run:
                report[key].append({"target": meta["target"],
                                    "action": meta["action"],
                                    "tier": meta["tier"], "dry_run": True,
                                    "kind": meta["kind"]})
                continue
            res = cl.write_queue_entry(
                meta=meta, canonical=args.canonical,
                lock_path=args.lock_path, inbox_dir=args.inbox_dir,
                source_script=SCRIPT)
            item = {"seq": res.get("seq"), "target": meta["target"],
                    "action": meta["action"], "tier": meta["tier"],
                    "reason": (meta.get("revision_context") or {}).get("reason"),
                    "capture_id": res.get("capture_id")}
            if res["result"] == "committed":
                report[key].append(item)
            else:
                any_drop = True
                report["inbox_drops"].append({**item,
                                              "failure": res.get("failure"),
                                              "drop": res.get("drop")})
        if fetched["ok"] and not args.dry_run:
            save_snapshot(cache, row["url"], fetched["text"], fetched)

    report["counts"] = {
        "due": len(report["due"]),
        "new_queued": len(report["queued_new"]),
        "revised": len(report["queued_revisions"]),
        "row_edits_queued": len(report["queued_row_edits"]),
        "fetch_failures": len(report["fetch_failures"]),
        "inbox_drops": len(report["inbox_drops"]),
    }
    print(json.dumps(report, indent=2))
    return 4 if any_drop else 0


def status(args) -> int:
    cache = cache_root(args.cache_dir)
    try:
        repo = cl.resolve_repo(args.canonical)
        rows = cl.load_allowlist(repo)
    except cg.CanonicalUnresolvableError as e:
        print(json.dumps({"result": "error", "failure": e.failure,
                          "reason": str(e)}))
        return 4
    now = datetime.now(timezone.utc).date()
    out = []
    for row in rows:
        _, meta = load_snapshot(cache, row["url"])
        due, interval = is_due(row, meta, now)
        out.append({"row": row["n"], "url": row["url"],
                    "publisher_type": row["publisher_type"],
                    "access_date": row["access_date"],
                    "watermark": row_watermark(row, meta).isoformat(),
                    "last_sweep_utc": (meta or {}).get("fetched_utc"),
                    "interval_days": interval, "due": due})
    print(json.dumps({"result": "ok", "sources": out}, indent=2))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="sweep_sources.py",
        description="Bidirectional watermark-windowed sweep of the "
                    "prompt-writing source allow-list.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="re-read due rows; queue new + revision "
                       "candidates")
    p.add_argument("--now", help="ISO date override for due math")
    p.add_argument("--url", action="append", help="restrict/sweep these URLs")
    p.add_argument("--rows", type=int, nargs="*", help="restrict to row #s")
    p.add_argument("--offline", action="store_true",
                   help="fixture/cache only; fetch failure => unreachable")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--force", action="store_true", help="ignore watermarks")
    p.add_argument("--max-new", type=int, default=4)
    p.add_argument("--no-new", action="store_true",
                   help="revisions only (still bidirectional on the "
                        "revision side)")
    p.add_argument("--flip", action="append", metavar="URL=TYPE",
                   help="operator-declared publisher_type change")
    p.add_argument("--cache-dir")
    p.add_argument("--timeout", type=float, default=20.0)
    p.add_argument("--canonical")
    p.add_argument("--lock-path")
    p.add_argument("--inbox-dir")
    p.add_argument("--json", action="store_true")
    q = sub.add_parser("status", help="per-source last-sweep / due report")
    q.add_argument("--cache-dir")
    q.add_argument("--canonical")
    q.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "run":
            return run(args)
        if args.cmd == "status":
            return status(args)
    except cg.CanonicalGitError as e:  # unexpected writer failure
        print(json.dumps({"result": "error", "failure": e.failure,
                          "reason": str(e)[:400],
                          "drop": str(e.drop) if e.drop else None},
                         indent=2))
        return 4
    return 2


if __name__ == "__main__":
    sys.exit(main())
