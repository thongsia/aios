"""Checker guarantees: the blocking class passes the first v2.0.0 commit
(sandboxed) with the exact-path tooling exemption — enforcer files legal, a
content file carrying the literal ban token rejected — and every health
constant in canonical_git equals the operator-contract string in
references/learning-loop.md.

The ban token is assembled at RUNTIME from split digit parts, so this file
(like every repo file) never contains the dotted or undotted literal.
"""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _sandbox import LoopTestCase, banned_literal  # noqa: E402
from _sandbox import cg  # in-process frozen helper (read-only usage)  # noqa: E402

SKILL_REL = "prompt-writing/SKILL.md"
PITFALLS_REL = "prompt-writing/references/pitfalls.md"
CHECKER_REL = "prompt-writing/scripts/check_skill.py"
LEARNING_LOOP_REL = "prompt-writing/references/learning-loop.md"


class CheckSkillTests(LoopTestCase, unittest.TestCase):
    tag = "check"

    # -- guarantee 18 -----------------------------------------------------
    def test_blocking_class_passes_first_v200_commit_with_tooling_exemption(self):
        """G18: the checker's blocking class passes the first v2.0.0 commit
        (README row reconciled), the exact-path tooling exemption keeps the
        enforcer's own file legal, and a content file carrying the literal
        ban token is rejected."""
        sb = self.new_sandbox(align_readme=True)   # batch-H first-commit state
        self.assertEqual(sb.skill_frontmatter_version(), "2.0.0")
        # 1) clean first v2.0.0 commit passes the blocking class
        rc, d, out, err = sb.checker("full")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(d["blocking"], [],
                         f"first v2.0.0 commit must pass: {d['blocking']}")
        self.assertEqual(d["ok"], True)
        # this very test file carries no contiguous ban literal either
        own_src = Path(__file__).read_text(encoding="utf-8")
        self.assertNotIn(banned_literal(), own_src)
        self.assertNotIn(banned_literal().replace(".", ""), own_src)
        # 2) tooling-exemption variant: the SAME literal inside the exact
        #    exempt enforcer path stays legal (both when a pristine checker
        #    scans it and when the planted file itself is the enforcer)
        token = banned_literal()
        planted = (sb.repo / CHECKER_REL)
        text = planted.read_text(encoding="utf-8")
        planted.write_text(text + f"\n# fixture note citing {token} once\n",
                           encoding="utf-8")
        rc, d, out, err = sb.checker("full")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(d["blocking"], [],
                         "exact-file tooling exemption must keep the "
                         "enforcer's own file legal")
        rc, d, out, err = sb.run_script(
            "check_skill.py", ["full", "--repo", str(sb.repo), "--json"],
            scripts_dir=sb.repo / "prompt-writing" / "scripts")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(d["blocking"], [],
                         "the exempt enforcer file may itself carry the "
                         "token and still pass")
        # 3) the same literal in a CONTENT file is blocking
        pit = sb.repo / PITFALLS_REL
        pit.write_text(pit.read_text(encoding="utf-8")
                       + f"\n- See {token} for the classic failure shape.\n",
                       encoding="utf-8")
        rc, d, out, err = sb.checker("full")
        self.assertEqual(rc, 1, out[:400] + err[:400])
        hits = [f for f in d["blocking"] if f["check"] == "do-not-cite"]
        self.assertEqual([f["file"] for f in hits], [PITFALLS_REL],
                         "content file with the literal ban token must be "
                         "rejected, naming the file")
        # exempt file may stay planted: still only the content file blocks
        self.assertNotIn(CHECKER_REL, [f["file"] for f in hits])

    # -- guarantee 19 -----------------------------------------------------
    def test_health_constants_equal_operator_contract_strings(self):
        """G19: every health constant in the frozen helper equals the
        literal string of the fixed-constants table in
        references/learning-loop.md (contract wins; no invented thresholds)."""
        sb = self.new_sandbox()
        contract = (sb.repo / LEARNING_LOOP_REL).read_text(encoding="utf-8")
        table = {}
        for m in re.finditer(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*$",
                             contract, re.MULTILINE):
            k, v = m.group(1).strip(), m.group(2).strip()
            if k and k != "constant" and not set(k) <= {"-"}:
                table[k] = v
        # the table must exist in the contract exactly as named
        for key in ("SKILL.md line budget", "each references file",
                    "stale queue", "approved-unapplied",
                    "budget headroom alert", "lock name", "inbox",
                    "push/lock retry attempts", "sweep interval vendor_doc_hub",
                    "sweep interval default", "sweep interval academic"):
            self.assertIn(key, table, f"contract table lacks {key!r}")
        self.assertEqual(int(table["SKILL.md line budget"]),
                         cg.SKILL_MD_LINE_BUDGET)
        self.assertEqual(int(table["each references file"]),
                         cg.REFERENCES_FILE_LINE_BUDGET)
        self.assertEqual(int(re.search(r">(\d+)\s*days", table["stale queue"]).group(1)),
                         cg.STALE_QUEUE_DAYS)
        self.assertEqual(int(re.search(r">(\d+)h", table["approved-unapplied"]).group(1)),
                         cg.APPROVED_UNAPPLIED_HOURS)
        self.assertEqual(int(re.search(r">(\d+)%", table["budget headroom alert"]).group(1)),
                         cg.BUDGET_HEADROOM_ALERT_PCT)
        self.assertEqual(table["lock name"], cg.LOCK_NAME)
        self.assertEqual(table["inbox"], cg.INBOX_DIR)          # exact literal
        self.assertEqual(cg.INBOX_DIR, "~/.hermes/prompt-writing-inbox/")
        m = re.search(r"(\d+)\s*\(backoff\s*(\d+)s\u2192(\d+)s\)",
                      table["push/lock retry attempts"])
        self.assertIsNotNone(m, table["push/lock retry attempts"])
        self.assertEqual(int(m.group(1)), cg.RETRY_ATTEMPTS)
        self.assertEqual(int(m.group(2)), cg.BACKOFF_BASE_S)
        self.assertEqual(int(m.group(3)), cg.BACKOFF_CAP_S)
        for kind in ("vendor_doc_hub", "default", "academic"):
            self.assertEqual(
                int(re.search(r"(\d+)\s*days",
                              table[f"sweep interval {kind}"]).group(1)),
                cg.SWEEP_INTERVAL_DAYS[kind], kind)
        # fixed status enum + named signals are contract strings too
        ms = re.search(r"Queue statuses \(fixed enum\):\s*([^.]+)\.",
                       contract)
        self.assertIsNotNone(ms, "contract fixes the status enum")
        self.assertEqual(
            {s.strip() for s in ms.group(1).split(",")},
            set(cg.QUEUE_STATUSES))
        sigs = re.findall(r"`([a-z-]+)`", contract.split(
            "Named health signals")[1].split("\n##")[0])
        self.assertEqual(set(sigs), set(cg.health_signals()))
        # drain/sweep/checker carry zero invented literals: they import the
        # helper constants — spot-check the checker module exposes equality
        self.assertEqual(cg.QUEUE_STATUSES, tuple(
            ["queued", "approved-pending-apply", "escalated-cap", "applied",
             "rejected", "escalated"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
