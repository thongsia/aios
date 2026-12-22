"""Sweep/revision guarantees: a publisher_type flip queues the owner-tier
row edit plus tier-routed per-entry revisions counted as `revised`, across
ALL SIX transitions; unreachable sources queue retire-proposals routed at
their target file's tier.

stdlib unittest only; git via subprocess; offline fixtures + fake local
bare origin only — zero live network.
"""
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _sandbox import (LoopTestCase, URL_ARXIV_A, URL_GUIDE, URL_VENDOR)  # noqa: E402

SKILL_REL = "prompt-writing/SKILL.md"
TECH_REL = "prompt-writing/references/techniques.md"
ANNEX_REL = "prompt-writing/references/vendor-annex.md"
ALLOWLIST_REL = "prompt-writing/references/source-allowlist.md"

# The six publisher_type transitions (binding routing table, learning-loop.md
# Watermark windowing + six_flip_table). `actions` is the EXACT set of
# per-entry revision actions the flip must queue; row edits always owner.
SIX_TRANSITIONS = [
    # url, new_type, expected action set, tag
    (URL_VENDOR, "academic", {"restamp"}, "V->A"),
    (URL_VENDOR, "practitioner", {"restamp"}, "V->P"),
    (URL_ARXIV_A, "vendor_doc_hub", {"demote-to-annex", "retire", "restamp"},
     "A->V"),
    (URL_ARXIV_A, "practitioner", {"retire", "restamp"}, "A->P"),
    (URL_GUIDE, "vendor_doc_hub", {"demote-to-annex", "restamp"}, "P->V"),
    (URL_GUIDE, "academic", {"restamp"}, "P->A"),
]


def _tier_for_target(target: str) -> str:
    if target == SKILL_REL or target in (ALLOWLIST_REL,):
        return "owner"
    if target == ANNEX_REL:
        return "annex"
    return "reference"


class SweepRevisionTests(LoopTestCase, unittest.TestCase):
    tag = "sweep"

    def _seeded_sandbox(self):
        # LoopSandbox(seed_stamps=True) commits+pushes the stamped fixture
        # lines inside its own seed commit — no extra commit needed.
        return self.new_sandbox(seed_stamps=True)

    # -- guarantee 14 -----------------------------------------------------
    def test_publisher_type_flip_queues_row_edit_plus_revisions_six_transitions(self):
        """G14: every publisher_type flip queues the owner-tier allow-list row
        edit PLUS tier-routed per-entry revisions, counted as `revised` —
        parametrized across all six transitions."""
        sb = self._seeded_sandbox()
        seen_seqs = []
        for url, new_type, expect_actions, tag in SIX_TRANSITIONS:
            with self.subTest(transition=tag):
                sb.fixture(url, f"stable source body for flip {tag}",
                           status=200)
                rc, d, out, err = sb.run_script(
                    "sweep_sources.py",
                    ["run", "--url", url, "--flip", f"{url}={new_type}",
                     "--force", "--offline", "--no-new", "--json"])
                self.assertEqual(rc, 0, f"{tag}: {out[:400]}{err[:400]}")
                self.assertEqual(d.get("result"), "ok", tag)
                revs = d["queued_revisions"]
                edits = d["queued_row_edits"]
                # 1) exactly one owner-tier row edit for the flipped row
                self.assertEqual(len(edits), 1, f"{tag}: row edits {edits}")
                self.assertEqual(edits[0]["tier"], "owner", tag)
                self.assertEqual(edits[0]["action"], "allowlist-edit", tag)
                self.assertEqual(edits[0]["target"], ALLOWLIST_REL, tag)
                # 2) the exact per-entry revision action set for this pair
                acts = {r["action"] for r in revs}
                self.assertEqual(acts, expect_actions,
                                 f"{tag}: {sorted(acts)} != {sorted(expect_actions)}")
                # 3) every revision is tier-routed to its target file's tier
                for r in revs:
                    self.assertEqual(r["tier"], _tier_for_target(r["target"]),
                                     f"{tag}: {r}")
                    self.assertIsInstance(r["seq"], int, tag)
                # 4) per-entry revisions counted as revised in the output
                self.assertEqual(d["counts"]["revised"], len(revs), tag)
                self.assertEqual(d["counts"]["row_edits_queued"], 1, tag)
                # 5) annex survives: only flips INTO vendor may touch annex,
                #    and only via the demote-to-annex action
                annex_rows = [r for r in revs if r["target"] == ANNEX_REL]
                self.assertTrue(all(r["action"] == "demote-to-annex"
                                    for r in annex_rows), tag)
                if "demote-to-annex" not in expect_actions:
                    self.assertEqual(annex_rows, [], tag)
                # 6) SKILL.md revisions are always owner-tier; A->* downgrades
                #    carry the owner-tier retire of the below-threshold rule
                skill_rows = [r for r in revs if r["target"] == SKILL_REL]
                self.assertTrue(all(r["tier"] == "owner" for r in skill_rows),
                                tag)
                if tag in ("A->V", "A->P"):
                    self.assertTrue(any(r["action"] == "retire"
                                        and r["target"] == SKILL_REL
                                        for r in revs),
                                    f"{tag}: academic-only rule must take an "
                                    f"owner-tier retire-proposal")
                # 7) every queued revision is a real drainable pair on origin
                self.assertTrue(all(isinstance(r["seq"], int) for r in revs))
                seen_seqs += [r["seq"] for r in revs] + \
                             [e["seq"] for e in edits]
        # all flipped candidates landed exactly once as distinct pairs
        self.assertEqual(len(seen_seqs), len(set(seen_seqs)),
                         f"seq collision across flips: {seen_seqs}")
        contents, statuses = sb.queue_on_origin()
        self.assertEqual(len(contents), len(set(seen_seqs)))
        self.assertEqual(sorted(s["entry"]["seq"] for s in statuses),
                         sorted(seen_seqs))
        self.assertTrue(all(s["status"] == "queued" for s in statuses))
        self.assertTrue(all(s["entry"].get("capture_id") for s in statuses))

    # -- revisions routed at the target file's tier (unreachable path) ----
    def test_unreachable_source_queues_retire_proposals_at_target_tiers(self):
        """Contract 'Watermark windowing': unreachable/retired sources queue
        retire-proposals for every stamped entry, handled at their TARGET
        FILE'S tier (retiring a SKILL.md rule is owner-tier) and counted as
        revised."""
        sb = self._seeded_sandbox()
        sb.fixture(URL_ARXIV_A, "gone", status=404)
        rc, d, out, err = sb.run_script(
            "sweep_sources.py",
            ["run", "--url", URL_ARXIV_A, "--force", "--offline",
             "--no-new", "--json"])
        self.assertEqual(rc, 0, out + err)
        revs = d["queued_revisions"]
        acts = {(r["action"], r["tier"], r["target"]) for r in revs}
        # sole-academic + multi-academic reference entries -> retire (reference)
        ref_retires = [a for a in acts if a[0] == "retire"
                       and a[1] == "reference"]
        self.assertTrue(ref_retires, acts)
        # the academic-only SKILL.md rule -> owner-tier retire-proposal
        skill_retires = [a for a in acts if a[0] == "retire"
                         and a[2] == SKILL_REL]
        self.assertTrue(skill_retires, acts)
        self.assertEqual(skill_retires[0][1], "owner")
        self.assertEqual(d["counts"]["revised"], len(revs))
        self.assertTrue(all(r["action"] == "retire" for r in revs),
                        f"unreachable => retire only: {acts}")

    # -- sweep intervals key on publisher_type ----------------------------
    def test_sweep_status_reports_publisher_type_intervals(self):
        """Sweep intervals key on publisher_type: 14d vendor_doc_hub /
        30d default(+practitioner) / 90d academic."""
        sb = self._seeded_sandbox()
        rc, d, out, err = sb.run_script("sweep_sources.py",
                                        ["status", "--json"])
        self.assertEqual(rc, 0, out + err)
        srcs = d["sources"]
        self.assertEqual(len(srcs), 12)
        by_url = {s["url"]: s for s in srcs}
        self.assertEqual(by_url[URL_VENDOR]["interval_days"], 14)
        self.assertEqual(by_url[URL_ARXIV_A]["interval_days"], 90)
        self.assertEqual(by_url[URL_GUIDE]["interval_days"], 30)


if __name__ == "__main__":
    unittest.main(verbosity=2)
