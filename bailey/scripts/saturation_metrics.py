#!/usr/bin/env python3
"""Bailey deterministic prepass.

Computes the mechanical facts Bailey must not re-derive by hand:
prompt diff (raw added/removed lines as Tier-1 CANDIDATES only — Bailey
classifies each), line budget, review similarity, all-clear presence,
churn candidates, per-category mechanical counters from the previous
codebook, and the per-iteration verdict history.

Emits <task_folder>/metrics_N.json. Deterministic, stdlib-only, no LLM.
Exit 0 on success, 2 on missing required artifacts.
"""
import argparse
import difflib
import json
import os
import re
import sys
from datetime import datetime, timezone

ALL_CLEAR = "No new issues"
LINE_BUDGET = 100


def read(p):
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


def norm(line):
    return re.sub(r"\s+", " ", line.strip().lower())


def content_lines(text):
    return [l for l in text.splitlines() if l.strip() and not re.match(r"^===.*===$", l.strip())]


def diff_lines(old, new):
    added, removed = [], []
    for l in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm=""):
        if l.startswith("+") and not l.startswith("+++") and l[1:].strip():
            added.append(l[1:].strip())
        elif l.startswith("-") and not l.startswith("---") and l[1:].strip():
            removed.append(l[1:].strip())
    return added, removed


def similarity(a, b):
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    wa, wb = set(norm(w) for w in a.split()), set(norm(w) for w in b.split())
    jac = len(wa & wb) / len(wa | wb) if (wa | wb) else 1.0
    return round(ratio, 3), round(jac, 3)


def extract_findings(review_text):
    """Severity-tagged bullets from a review file — data for Bailey, not a verdict."""
    out = []
    for m in re.finditer(r"^\s*[-*]\s*(?:\[(Critical|High|Low)\]\s*)?(.+)$",
                         review_text, re.M | re.I):
        out.append({"severity": m.group(1) or "unlabeled", "text": m.group(2).strip()[:200]})
    return out[:40]


def category_mechanics(prev_codebook, plan_text):
    if not prev_codebook:
        return None
    cats = []
    plan_sections = re.findall(r"^#{1,3}\s+(.+)$", plan_text or "", re.M)
    raw_cats = prev_codebook.get("categories", [])
    if isinstance(raw_cats, dict):
        # judge may emit categories as a mapping name -> data
        items = [{"name": k, **(v if isinstance(v, dict) else {})}
                 for k, v in raw_cats.items()]
    else:
        items = [c if isinstance(c, dict) else {"name": str(c)} for c in raw_cats]
    for c in items:
        name = c.get("name", "")
        breadth = sum(1 for s in plan_sections if norm(name) in norm(s)) if plan_sections else None
        cats.append({
            "name": name,
            "density": len(c.get("spec_lines", [])),
            "breadth_sections": breadth,
            "linked_categories": len(c.get("mechanical", {}).get("linked_categories", []))
                                 if isinstance(c.get("mechanical"), dict) else 0,
            "state_prev": c.get("state"),
        })
    return cats


def history(task_folder, n):
    hist = []
    for i in range(1, n):
        p = os.path.join(task_folder, f"saturation_{i}.json")
        t = read(p)
        if not t:
            continue
        try:
            j = json.loads(t)
            hist.append({
                "iteration": i,
                "decision": j.get("decision"),
                "new_spec_count": len([s for s in j.get("new_specs", [])
                                       if s.get("kind") in ("structural", "operational")]),
                "thin": len(j.get("thin_categories", [])),
                "nc_failed": len([x for x in j.get("negative_cases", []) if not x.get("pass")]),
            })
        except json.JSONDecodeError:
            continue
    return hist


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-folder", required=True)
    ap.add_argument("--iteration", required=True, type=int)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    tf, n = os.path.abspath(os.path.expanduser(args.task_folder)), args.iteration

    req = {f: read(os.path.join(tf, f)) for f in
           (f"prompt_{n-1}.txt", f"prompt_{n}.txt", f"review_{n}.txt", f"plan_{n}.txt")}
    missing = [k for k, v in req.items() if v is None]
    if missing:
        print(f"ERROR missing required artifacts: {missing}", file=sys.stderr)
        return 2
    text_prev = str(req[f"prompt_{n-1}.txt"])
    text_cur = str(req[f"prompt_{n}.txt"])
    review_cur = str(req[f"review_{n}.txt"])
    plan_cur = str(req[f"plan_{n}.txt"])

    prev_rev = read(os.path.join(tf, f"review_{n-1}.txt")) if n > 1 else None
    prev3 = read(os.path.join(tf, f"prompt_{n-2}.txt")) if n >= 2 else None

    added, removed = diff_lines(text_prev, text_cur)
    sim_ratio, sim_jac = similarity(prev_rev or "", review_cur) if prev_rev else (None, None)

    churn = []
    if prev3 and n >= 2:
        s_prev3 = {norm(l) for l in content_lines(prev3)}
        s_prev = {norm(l) for l in content_lines(text_prev)}
        s_cur = {norm(l) for l in content_lines(text_cur)}
        churn = sorted(s_prev3 & s_cur - s_prev)[:10]

    prev_codebook = None
    cb = read(os.path.join(tf, f"codebook_{n-1}.json"))
    if cb:
        try:
            prev_codebook = json.loads(cb)
        except json.JSONDecodeError:
            prev_codebook = None

    out = {
        "iteration": n,
        "ts": datetime.now(timezone.utc).isoformat(),
        "task_folder": tf,
        "prompt_lines": {f"prompt_{n-1}": len(text_prev.splitlines()),
                          f"prompt_{n}": len(text_cur.splitlines())},
        "budget": {"limit": LINE_BUDGET,
                   "over": len(text_cur.splitlines()) > LINE_BUDGET},
        "added_lines_raw": {"count": len(added), "quotes": [a[:120] for a in added[:20]]},
        "removed_lines_raw": {"count": len(removed), "quotes": [r[:120] for r in removed[:10]]},
        "review_similarity_prev": {"ratio": sim_ratio, "jaccard_words": sim_jac},
        "review_all_clear_line": ALL_CLEAR in review_cur,
        "churn_candidates": churn,
        "findings": extract_findings(review_cur),
        "category_mechanics": category_mechanics(prev_codebook, plan_cur),
        "first_round": prev_codebook is None,
        "history": history(tf, n),
    }
    path = args.out or os.path.join(tf, f"metrics_{n}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
    os.replace(tmp, path)
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
