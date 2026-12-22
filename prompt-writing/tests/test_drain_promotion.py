"""Drain/applier guarantees: autonomous reference-tier apply with version
patch bump + README reconcile, rule-tier escalation with SKILL.md
byte-untouched, revision entries processed at their target file's tier,
report-on-idle, mid-drain append replay, flip-once (first reply-time kept),
cap-blocked -> owner-approved split -> applied at the annex cap, and the
named 8-day / 25h health signals.

stdlib unittest only; git via subprocess; sandboxed fake origin only.
"""
import hashlib
import json
import re
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _sandbox import (LoopTestCase, TEXT_ANNEX, TEXT_REF, TEXT_RULE,
                      URL_ARXIV_A, URL_ARXIV_B, URL_GUIDE, URL_VENDOR, iso,
                      now_utc)  # noqa: E402

TECH_REL = "prompt-writing/references/techniques.md"
ANNEX_REL = "prompt-writing/references/vendor-annex.md"
SKILL_REL = "prompt-writing/SKILL.md"
README_REL = "README.md"


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _fm_version(text: str):
    m = re.search(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    mv = re.search(r"^version:\s*['\"]?([^\s'\"]+)",
                   m.group(1) if m else "", re.MULTILINE)
    return mv.group(1) if mv else None


def _readme_row_version(text: str):
    for line in text.splitlines():
        if "prompt-writing/" in line and line.strip().startswith("|"):
            for c in line.strip().strip("|").split("|"):
                c = c.strip().strip("`")
                if re.fullmatch(r"\d+\.\d+(\.\d+)?", c):
                    return c
    return None


class DrainPromotionTests(LoopTestCase, unittest.TestCase):
    tag = "drain"
    align_readme = True  # baseline: frontmatter == README row (batch-H state)

    # -- guarantee 2 ------------------------------------------------------
    def test_manual_fire_applies_reference_tier_entry_with_patch_bump(self):
        """G2: one manual fire applies a seeded reference-tier entry
        autonomously with a version patch bump + README reconcile in the
        same commit (learning-loop.md rule 7)."""
        sb = self.new_sandbox()
        v_before = _fm_version(sb.committed(SKILL_REL))
        self.assertEqual(v_before, "2.0.0")
        self.assertEqual(_readme_row_version(sb.committed(README_REL)), "2.0.0")
        rc, d, out, err = sb.capture(["--run", "kakis-live-2", "--text",
                                      TEXT_REF, "--source-url", URL_VENDOR,
                                      "--access-date", "2026-12-22"])
        self.assertEqual(rc, 0, out + err)
        seq = d["seq"]
        # manual fire (no owner gate needed for reference tier)
        rc, d, out, err = sb.drain()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual([a["seq"] for a in d["applied"]], [seq])
        _, statuses = sb.queue_on_origin()
        self.assertEqual(statuses[0]["status"], "applied")
        # the receiving file gained the stamped line
        tech = sb.committed(TECH_REL, "master")
        self.assertIn("measurable acceptance target over vague", tech)
        self.assertIn(f"[{URL_VENDOR} \u00b7 accessed 2026-12-22]", tech)
        # PATCH bump + README reconcile, in the SAME commit as the apply
        skill_after = sb.committed(SKILL_REL, "master")
        readme_after = sb.committed(README_REL, "master")
        x, y, z = (int(p) for p in v_before.split("."))
        self.assertEqual(_fm_version(skill_after), f"{x}.{y}.{z + 1}",
                         "reference-tier apply must bump the patch version")
        self.assertEqual(_readme_row_version(readme_after), f"{x}.{y}.{z + 1}",
                         "README version row must be reconciled")
        paths = sb.commit_paths("master")
        for rel in (TECH_REL, SKILL_REL, README_REL):
            self.assertIn(rel, paths,
                          f"{rel} must ship in the same apply commit")
        self.assertEqual(sb.git("rev-parse", "master", cwd=sb.origin),
                         sb.git("rev-parse", "HEAD"))

    def _skill_content_no_version(self, text: str) -> str:
        """SKILL.md with only the frontmatter version line masked — the
        rule-7 promotion bump legitimately edits that single line; the
        rule-tier guarantee is that NO rule content changes."""
        return re.sub(r"(?m)^version:\s*['\"]?\d+\.\d+\.\d+['\"]?\s*$",
                      "version: MASKED", text)

    # -- guarantee 3 ------------------------------------------------------
    def test_rule_tier_entry_escalates_and_skill_md_stays_byte_untouched(self):
        """G3: the manual fire escalates a seeded rule-tier (SKILL.md) entry
        with SKILL.md byte-untouched."""
        sb = self.new_sandbox()
        rc, d, out, err = sb.capture(["--run", "kakis-live-3",
                                      "--text", TEXT_RULE,
                                      "--target", SKILL_REL,
                                      "--action", "skill-rule",
                                      "--corroborate", URL_VENDOR,
                                      "--corroborate", URL_ARXIV_B])
        self.assertEqual(rc, 0, out + err)
        seq = d["seq"]
        skill_head_before = sb.git("rev-parse", "HEAD")
        skill_bytes_before = _sha256(
            sb.committed(SKILL_REL).encode("utf-8"))
        disk_sha_before = _sha256((sb.repo / SKILL_REL).read_bytes())
        rc, d, out, err = sb.drain()
        self.assertEqual(rc, 0, out + err)
        esc = [e["seq"] for e in d["escalations"]]
        self.assertIn(seq, esc, f"rule-tier entry must escalate: {esc}")
        item = next(e for e in d["escalations"] if e["seq"] == seq)
        self.assertEqual(item["tier"], "owner")
        self.assertEqual(item["target"], SKILL_REL)
        self.assertEqual(item["action"], "skill-rule")
        self.assertEqual(item["gate"], "telegram-owner")
        self.assertEqual(d["applied"], [])
        # SKILL.md byte-untouched (committed and on disk); nothing was edited
        self.assertEqual(_sha256(sb.committed(SKILL_REL).encode("utf-8")),
                         skill_bytes_before)
        self.assertEqual(_sha256((sb.repo / SKILL_REL).read_bytes()),
                         disk_sha_before)
        _, statuses = sb.queue_on_origin()
        self.assertEqual(statuses[0]["status"], "queued")  # escalation holds

    # -- guarantee 4 ------------------------------------------------------
    def test_seeded_revision_processed_at_correct_tier(self):
        """G4: a seeded revision (sweep flip P->V + owner row edit) is
        processed at its target file's tier: reference-tier restamp applies
        autonomously, the annex demote clears via the judgment CLI, and
        owner-tier items escalate without touching owner files."""
        sb = self.new_sandbox(seed_stamps=True)
        sb.fixture(URL_GUIDE, "stable practitioner page "
                              f"{datetime.now(timezone.utc).date()}")
        rc, d, out, err = sb.run_script(
            "sweep_sources.py",
            ["run", "--url", URL_GUIDE, "--flip", f"{URL_GUIDE}=vendor_doc_hub",
             "--force", "--offline", "--no-new", "--json"])
        self.assertEqual(rc, 0, out + err)
        revs = d["queued_revisions"]
        edits = d["queued_row_edits"]
        by_seq = {r["seq"]: r for r in revs + edits}
        restamp = [r for r in revs if r["action"] == "restamp"]
        demote = [r for r in revs if r["action"] == "demote-to-annex"]
        self.assertTrue(restamp and demote and len(edits) == 1)
        self.assertEqual(restamp[0]["tier"], "reference")
        self.assertEqual(restamp[0]["target"], TECH_REL)
        self.assertEqual(demote[0]["tier"], "annex")
        self.assertEqual(demote[0]["target"], ANNEX_REL)
        self.assertEqual(edits[0]["tier"], "owner")
        self.assertEqual(edits[0]["action"], "allowlist-edit")
        skill_disk_before = self._skill_content_no_version(
            (sb.repo / SKILL_REL).read_text(encoding="utf-8"))
        # manual fire: reference-tier revision applies autonomously;
        # owner-tier row edit escalates; annex demote waits on judgment
        rc, d, out, err = sb.drain()
        self.assertEqual(rc, 0, out + err)
        applied = {a["seq"] for a in d["applied"]}
        self.assertIn(restamp[0]["seq"], applied)
        esc = {e["seq"] for e in d["escalations"]}
        self.assertEqual(esc, {edits[0]["seq"]})
        pj = {h["seq"] for h in d["pending_judgment"]}
        self.assertIn(demote[0]["seq"], pj)
        # reference-tier restamp landed: URL_GUIDE stamp moved to today
        tech = sb.committed(TECH_REL, "master")
        today = datetime.now(timezone.utc).date().isoformat()
        self.assertIn(f"[{URL_GUIDE} \u00b7 accessed {today}]", tech)
        # owner files untouched (SKILL.md rule content identical; only the
        # rule-7 frontmatter bump line may differ)
        self.assertEqual(self._skill_content_no_version(
            (sb.repo / SKILL_REL).read_text(encoding="utf-8")),
            skill_disk_before)
        # judgment gate clears the demote -> applied; annex gains the entry,
        # the sole-practitioner reference line is retired from techniques
        rc, d, out, err = sb.judge(demote[0]["seq"], "dedup-ok")
        self.assertEqual(rc, 0, out + err)
        _, statuses = sb.queue_on_origin()
        st = {s["entry"]["seq"]: s["status"] for s in statuses}
        self.assertEqual(st[demote[0]["seq"]], "applied")
        annex = sb.committed(ANNEX_REL, "master")
        self.assertIn("Sole-practitioner anchor rule", annex)
        tech = sb.committed(TECH_REL, "master")
        self.assertNotIn("Sole-practitioner anchor rule", tech,
                         "demoted entry must be retired from the "
                         "reference file")

    # -- guarantee 5 ------------------------------------------------------
    def test_manual_fire_on_empty_queue_still_writes_report(self):
        """G5: report-on-idle — an empty queue fire still writes the report
        (missing report is itself unhealthy)."""
        sb = self.new_sandbox()
        head_before = sb.git("rev-parse", "HEAD")
        rp = sb.root / "reports" / "report-latest.md"
        rc, d, out, err = sb.drain(["--report-out", str(rp)])
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(d["idle"], "empty queue must be an idle fire")
        self.assertTrue(rp.exists(), "report-on-idle: report must exist")
        text = rp.read_text(encoding="utf-8")
        self.assertIn("Fixed health constants", text)
        self.assertIn("| SKILL.md line budget | 220 |", text)
        self.assertIn("canonical-foreign-dirty", text)
        self.assertIn("canonical-divergence", text)
        counts = json.loads(re.search(
            r"## Counts\n\n(.*?)\n\n## ", text, re.DOTALL).group(1))
        self.assertEqual(counts["queue_total"], 0)
        self.assertEqual(counts["drained"], 0)
        self.assertEqual(d["applied"], [])
        # an idle fire mutates nothing in the repo
        self.assertEqual(sb.git("rev-parse", "HEAD"), head_before)
        contents, _ = sb.queue_on_origin()
        self.assertEqual(contents, [])

    # -- guarantee 6 ------------------------------------------------------
    def test_entry_appended_during_drain_is_replayed_by_next_fire(self):
        """G6: an entry appended DURING the drain fire (while the applier
        holds the named lock) is replayed by the next fire — exactly once."""
        sb = self.new_sandbox()
        # seed one entry the first fire will apply
        rc, d, out, err = sb.capture(["--run", "fire1", "--text", TEXT_REF,
                                      "--source-url", URL_VENDOR,
                                      "--access-date", "2026-12-22"])
        self.assertEqual(rc, 0, out + err)
        fire1 = threading.Thread(target=lambda: setattr(
            self, "_f1", sb.drain()))
        fire1.start()
        # wait until the applier actually holds the lock (bounded poll)
        self.assertTrue(sb.wait_until(sb.drain_lock_is_held, timeout=30),
                        "drain applier never took the named lock")
        cap = threading.Thread(target=lambda: setattr(
            self, "_c2", sb.capture(
                ["--run", "fire2-appended", "--text", TEXT_ANNEX,
                 "--source-url", URL_VENDOR, "--access-date", "2026-12-22"])))
        cap.start()          # blocks on the same lock while the drain runs
        cap.join(timeout=120)
        fire1.join(timeout=180)
        rc1, d1 = self._f1[0], self._f1[1]
        rc2, d2 = self._c2[0], self._c2[1]
        self.assertEqual(rc1, 0)
        self.assertEqual(rc2, 0, str(self._c2))
        applied1 = sorted(a["seq"] for a in d1["applied"])
        late_seq = d2["seq"]
        self.assertNotIn(late_seq, applied1,
                         "entry appended mid-fire cannot be in fire #1 plan")
        # next fire replays it
        rc3, d3, out, err = sb.drain()
        self.assertEqual(rc3, 0, out + err)
        applied2 = sorted(a["seq"] for a in d3["applied"])
        self.assertIn(late_seq, applied2)
        _, statuses = sb.queue_on_origin()
        st = {s["entry"]["seq"]: s["status"] for s in statuses}
        self.assertEqual(st[late_seq], "applied")
        # each applied exactly once across both fires
        total_applied = [a["seq"] for a in d1["applied"]] + \
                        [a["seq"] for a in d3["applied"]]
        self.assertEqual(sorted(total_applied), [1, late_seq])
        self.assertEqual(len(total_applied), len(set(total_applied)))

    # -- guarantee 9 ------------------------------------------------------
    def test_duplicate_reply_flip_is_noop_keeping_first_reply_time(self):
        """G9: a duplicate reply flip is a no-op keeping the FIRST
        reply-time stamp (first responder wins)."""
        sb = self.new_sandbox()
        rc, d, out, err = sb.capture(["--run", "gate-9", "--text", TEXT_RULE,
                                      "--target", SKILL_REL,
                                      "--action", "skill-rule",
                                      "--corroborate", URL_VENDOR,
                                      "--corroborate", URL_ARXIV_B])
        self.assertEqual(rc, 0, out + err)
        seq = d["seq"]
        T1 = "2026-12-22T02:00:00+00:00"
        T2 = "2026-12-22T05:00:00+00:00"
        rc, d, out, err = sb.flip(seq, "approve", T1)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(d["result"], "flipped")
        self.assertEqual(d["to"], "approved-pending-apply")
        # duplicate approve -> no-op, first stamp kept
        rc, d, out, err = sb.flip(seq, "approve", T2)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(d["result"], "noop")
        self.assertEqual(d["reply_ts_utc"], T1)
        # a later reject flip is ALSO a no-op: the first reply stands forever
        rc, d, out, err = sb.flip(seq, "reject", "2026-12-22T09:00:00+00:00")
        self.assertEqual(d["result"], "noop")
        _, statuses = sb.queue_on_origin()
        entry = statuses[0]["entry"]
        self.assertEqual(entry["status"], "approved-pending-apply")
        self.assertEqual(entry["reply_ts_utc"], T1)
        self.assertEqual(entry["approved_by"], "owner")

    # -- guarantee 10 -----------------------------------------------------
    def test_cap_blocked_then_owner_split_applied_at_annex_cap(self):
        """G10: cap-blocked -> escalated-cap -> owner-approved split ->
        applied at the annex cap (150 lines; never silently truncated)."""
        sb = self.new_sandbox()
        annex = sb.repo / ANNEX_REL
        lines = annex.read_text(encoding="utf-8").splitlines()
        # pad the annex right to its cap so the append would breach 150
        while len(lines) < 150:
            lines.append(f"- Annex maintenance note {len(lines)} tracking "
                         f"dated vendor guidance drift.")
        annex.write_text("\n".join(lines) + "\n", encoding="utf-8")
        sb.git("add", "-A")
        sb.git("commit", "-q", "-m", "pad annex to cap")
        sb.git("push", "-q", "origin", "master")
        rc, d, out, err = sb.capture(["--run", "cap-10", "--text", TEXT_ANNEX,
                                      "--target", ANNEX_REL])
        self.assertEqual(rc, 0, out + err)
        seq = d["seq"]
        rc, d, out, err = sb.drain()
        self.assertEqual(rc, 0, out + err)
        self.assertIn(seq, [c["seq"] for c in d["cap_escalated"]])
        _, statuses = sb.queue_on_origin()
        self.assertEqual(statuses[0]["status"], "escalated-cap")
        # owner approves a split; drain alone can never self-release
        rc, d, out, err = sb.unblock(seq, "split", "2026-12-22T07:00:00+00:00")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(d["result"], "unblocked")
        rc, d, out, err = sb.drain()
        self.assertEqual([c["seq"] for c in d["cap_escalated"]], [seq],
                         "still over cap after unblock must re-escalate")
        _, statuses = sb.queue_on_origin()
        self.assertEqual(statuses[0]["status"], "escalated-cap")
        # owner performs the split (file back under cap) -> next fire releases
        body = annex.read_text(encoding="utf-8").splitlines()[:140]
        annex.write_text("\n".join(body) + "\n", encoding="utf-8")
        sb.git("add", "-A")
        sb.git("commit", "-q", "-m", "owner split: annex within budget")
        sb.git("push", "-q", "origin", "master")
        rc, d, out, err = sb.drain()
        self.assertIn(seq, [c["seq"] for c in d["cap_released"]])
        # ... and the fire after that applies it AT the annex cap
        rc, d, out, err = sb.drain()
        applied = [a["seq"] for a in d["applied"]]
        self.assertEqual(applied, [seq])
        a = next(x for x in d["applied"] if x["seq"] == seq)
        self.assertEqual(a["target"], ANNEX_REL)
        annex_text = sb.committed(ANNEX_REL, "master")
        self.assertIn(TEXT_ANNEX, annex_text)
        self.assertLessEqual(len(annex_text.splitlines()), 150,
                             "annex cap must hold after apply")
        _, statuses = sb.queue_on_origin()
        self.assertEqual(statuses[0]["status"], "applied")

    # -- guarantee 11 -----------------------------------------------------
    def test_seeded_8day_pending_and_25h_approved_fire_named_signals(self):
        """G11: a seeded 8-day pending entry fires the stale-queue signal and
        a 25h approved-unapplied entry fires approved-unapplied-over-24h."""
        sb = self.new_sandbox()
        stale_days = 8
        late_hours = 25
        # A: pending non-terminal entry older than STALE_QUEUE_DAYS
        rc, dA, out, err = sb.capture(["--run", "stale-A", "--text",
                                       TEXT_RULE, "--target", SKILL_REL,
                                       "--action", "skill-rule",
                                       "--corroborate", URL_VENDOR,
                                       "--corroborate", URL_ARXIV_A])
        self.assertEqual(rc, 0, out + err)
        seqA = dA["seq"]
        rc, d, out, err = sb.flip(seqA, "escalate", iso(now_utc() - timedelta(hours=200)))
        self.assertEqual(rc, 0, out + err)   # escalated = non-terminal hold
        # B: approved-pending-apply with reply_ts 25h old
        rc, dB, out, err = sb.capture(["--run", "late-B", "--text",
                                       "Route ambiguous scope questions to "
                                       "the owner before drafting.",
                                       "--target", SKILL_REL,
                                       "--action", "skill-rule",
                                       "--corroborate", URL_VENDOR,
                                       "--corroborate", URL_ARXIV_A])
        self.assertEqual(rc, 0, out + err)
        seqB = dB["seq"]
        reply_ts = iso(now_utc() - timedelta(hours=late_hours))
        rc, d, out, err = sb.flip(seqB, "approve", reply_ts)
        self.assertEqual(rc, 0, out + err)
        # age entry A: rewrite its status timestamps (8 days old, committed)
        st_rel = dA["status_path"]
        obj = json.loads((sb.repo / st_rel).read_text(encoding="utf-8"))
        old = iso(now_utc() - timedelta(days=stale_days))
        obj["created_at_utc"] = old
        obj["updated_at_utc"] = old
        (sb.repo / st_rel).write_text(json.dumps(obj, indent=2) + "\n",
                                      encoding="utf-8")
        sb.git("add", "-A")
        sb.git("commit", "-q", "-m", "age stale entry A")
        sb.git("push", "-q", "origin", "master")
        # checker reports BOTH named health signals for the seeded entries
        rc, d, out, err = sb.checker("full", ["--now", iso()])
        self.assertEqual(rc, 0, out + err)   # health is report-class
        health = [(h["check"], h.get("seq")) for h in d["health"]]
        self.assertIn("stale-queue", [h[0] for h in health])
        self.assertIn((("stale-queue"), seqA), health)
        self.assertIn((("approved-unapplied-over-24h"), seqB), health)
        # the drain fire reports the same named breaches and still applies
        # the late-approved entry (contract: escalation auto-resumes)
        rc, d, out, err = sb.drain()
        self.assertEqual(rc, 0, out + err)
        self.assertIn(seqB, [a["seq"] for a in d["applied"]])
        alerts = d["report_alerts"]
        self.assertEqual(alerts["stale"], [seqA])
        self.assertEqual(alerts["approved_unapplied_late"], [seqB])
        report = Path(d["report"]).read_text(encoding="utf-8")
        self.assertIn('"stale_over_7d"', report)
        self.assertIn('"approved_unapplied_over_24h"', report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
