"""Capture-channel guarantees: real-session capture queues+pushes, push-failure
durability (survives install reset --hard), capture-id dedupe exactly-once on
inbox ingestion, unresolvable-canonical inbox landing with the install
untouched, and two concurrent captures landing exactly once as distinct
drainable content+status pairs.

stdlib unittest only; git via subprocess; every run in a throwaway sandbox
against a FAKE LOCAL bare origin (never the real one).
"""
import json
import os
import subprocess
import sys
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _sandbox import (LoopTestCase, TEXT_ANNEX, TEXT_EXTRA, TEXT_REF,
                      URL_VENDOR, banned_literal)  # noqa: E402

TECH_REL_OF_INTEREST = "prompt-writing/references/techniques.md"


def _sha(p: Path) -> str:
    import hashlib
    return hashlib.sha256(p.read_bytes()).hexdigest()


class CaptureQueueTests(LoopTestCase, unittest.TestCase):
    tag = "cap"

    # -- guarantee 1 ------------------------------------------------------
    def test_real_session_capture_queues_content_status_pair_and_pushes(self):
        """G1: a real session capture queues a content+status pair and pushes
        both to origin in one atomic commit."""
        sb = self.new_sandbox()
        before_c, before_s = sb.queue_on_origin()
        rc, d, out, err = sb.capture(["--run", "kakis-run-live-1",
                                      "--text", TEXT_REF,
                                      "--source-url", URL_VENDOR,
                                      "--access-date", "2026-12-22"])
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(d["result"], "committed")
        self.assertEqual(d["seq"], 1)
        self.assertTrue(d["pushed"])
        self.assertTrue(d["capture_id"].startswith("cap-"))
        # origin carries exactly one pair, committed together in ONE commit
        contents, statuses = sb.queue_on_origin()
        self.assertEqual(len(contents) - len(before_c), 1)
        self.assertEqual(len(statuses) - len(before_s), 1)
        content_rel = contents[0]
        status_rel = statuses[0]["status_file"]
        self.assertTrue(content_rel.startswith("prompt-writing/queue/captures/"))
        self.assertTrue(status_rel.startswith("prompt-writing/queue/status/"))
        self.assertEqual(Path(content_rel).name, "000001-content.md")
        self.assertEqual(Path(status_rel).name, "000001-status.json")
        content = sb.git("show", f"master:{content_rel}", cwd=sb.origin)
        self.assertTrue(content.startswith("<!-- PW-ENTRY"),
                        "content file must carry the machine metadata block")
        entry = statuses[0]["entry"]
        self.assertEqual(entry["status"], "queued")
        self.assertEqual(entry["capture_id"], d["capture_id"])
        self.assertEqual(entry["seq"], 1)
        self.assertIn("created_at_utc", entry)
        # the pair landed in a single commit
        paths = sb.commit_paths("master")
        self.assertEqual(sorted([content_rel, status_rel]), sorted(paths))
        self.assertEqual(sb.git("rev-parse", "master", cwd=sb.origin),
                         sb.git("rev-parse", "HEAD"))

    # -- guarantee 7 ------------------------------------------------------
    def test_install_launched_capture_with_failed_push_survives_reset_hard(self):
        """G7: an install-launched capture whose push failed survives an
        install reset --hard and still drains."""
        sb = self.new_sandbox()
        install = sb.make_install()
        install_head_before = sb.git("rev-parse", "HEAD", cwd=install)
        # launch the capture from the install context (agent loaded the skill
        # from the install; queue writes still go to canonical per rule 1)
        os.chmod(sb.origin, 0o555)          # origin rejects the push
        try:
            rc, d, out, err = sb.capture(
                ["--run", "install-session-77", "--text", TEXT_REF,
                 "--source-url", URL_VENDOR, "--access-date", "2026-12-22"],
                env={**sb.env, "PWD": str(install)})
        finally:
            os.chmod(sb.origin, 0o755)
        self.assertEqual(rc, 4, out + err)
        self.assertEqual(d["result"], "inbox-drop")
        self.assertEqual(d["failure"], "push-failed")
        cap_id = d["capture_id"]
        drops = list(sb.inbox.glob("cap-*.json"))
        self.assertTrue(drops, "complete payload must be re-dropped to inbox")
        rec = json.loads(Path(d["drop"]).read_text(encoding="utf-8"))
        self.assertTrue(rec["payload"]["content"].startswith("<!-- PW-ENTRY"))
        self.assertEqual(rec["payload"]["status"]["capture_id"], cap_id)
        # the install is reset --hard afterwards (nightly re-sync): any local
        # drift is wiped — the capture survives because it never lived there
        (install / "stray-drift.txt").write_text("drift\n", encoding="utf-8")
        (install / TECH_REL_OF_INTEREST).write_text("corrupted\n",
                                                    encoding="utf-8")
        sb.git("reset", "--hard", "origin/master", cwd=install)
        # reset --hard wipes tracked drift (untracked strays are irrelevant:
        # they were never a queue-write path)
        self.assertEqual(sb.git("diff", "--name-only", cwd=install), "")
        self.assertEqual(sb.git("diff", "--cached", "--name-only", cwd=install),
                         "")
        self.assertEqual(sb.git("rev-parse", "HEAD", cwd=install),
                         install_head_before)
        self.assertFalse((install / "prompt-writing/queue/captures/"
                          "000001-content.md").exists(),
                         "queue pairs live in canonical, never in an install")
        # ... and it still drains: the kept local commit on canonical is
        # visible from committed state; the next fire applies and ships both
        rc, d, out, err = sb.drain()
        self.assertEqual(rc, 0, out + err)
        applied = [a["seq"] for a in d["applied"]]
        self.assertEqual(applied, [1])
        _, statuses = sb.queue_on_origin()
        self.assertEqual(statuses[0]["status"], "applied")
        self.assertEqual(statuses[0]["capture_id"], cap_id)
        # capture + apply commits both shipped
        self.assertEqual(sb.git("rev-parse", "master", cwd=sb.origin),
                         sb.git("rev-parse", "HEAD"))

    # -- guarantee 8 ------------------------------------------------------
    def test_push_failure_redrop_whose_commit_landed_ingests_exactly_once(self):
        """G8: a push-failure re-drop whose commit actually landed ingests
        exactly once — capture-id dedupe on inbox ingestion."""
        sb = self.new_sandbox()
        # entry 1 lands normally
        rc, d1, out, err = sb.capture(["--run", "sess-8a", "--text", TEXT_REF,
                                       "--source-url", URL_VENDOR,
                                       "--access-date", "2026-12-22"])
        self.assertEqual(rc, 0, out + err)
        # entry 2: push fails -> full re-drop with the SAME capture id...
        os.chmod(sb.origin, 0o555)
        try:
            rc, d2, out, err = sb.capture(["--run", "sess-8b",
                                           "--text", TEXT_EXTRA,
                                           "--source-url", URL_VENDOR,
                                           "--access-date", "2026-12-22"])
        finally:
            os.chmod(sb.origin, 0o755)
        self.assertEqual(rc, 4, out + err)
        self.assertEqual(d2["failure"], "push-failed")
        cap2 = d2["capture_id"]
        # the helper's own signal drop AND the capture's full-payload re-drop
        all_drops = sorted(sb.inbox.glob("cap-*.json"))
        self.assertEqual(len(all_drops), 2,
                         "expected helper drop + capture re-drop")
        # ... but the commit DID land (a later legitimate ship of the kept
        # local commit — sandbox seeding op reproduces 'push actually landed')
        sb.git("push", "-q", "origin", "master")
        contents, statuses = sb.queue_on_origin()
        self.assertEqual(len(contents), 2)
        self.assertIn(cap2, [s["capture_id"] for s in statuses])
        # nightly inbox ingestion must dedupe: 0 ingested, the capture
        # re-drop removed, queue keeps exactly ONE entry for capture_id cap2
        ingested, skipped = sb.ingest_inbox()
        self.assertEqual(ingested, [])
        self.assertIn((Path(d2["drop"]).name, cap2), skipped)
        self.assertFalse(Path(d2["drop"]).exists(),
                         "deduped capture re-drop must be retired")
        contents, statuses = sb.queue_on_origin()
        cap_ids = [s["capture_id"] for s in statuses]
        self.assertEqual(cap_ids.count(cap2), 1, "double ingest")
        self.assertEqual(len(set(cap_ids)), len(cap_ids))
        # drain promotes each entry exactly once
        rc, d, out, err = sb.drain()
        self.assertEqual(rc, 0, out + err)
        applied = sorted(a["seq"] for a in d["applied"])
        self.assertEqual(applied, [1, 2])
        _, statuses = sb.queue_on_origin()
        self.assertEqual([s["status"] for s in statuses],
                         ["applied", "applied"])

    # -- guarantee 12 -----------------------------------------------------
    def test_unresolvable_canonical_capture_lands_in_inbox_install_untouched(self):
        """G12: an unresolvable-canonical capture lands in the inbox with the
        install untouched (and never touches the real canonical)."""
        sb = self.new_sandbox()
        install = sb.make_install()
        head_before = sb.git("rev-parse", "HEAD", cwd=install)
        tree_before = sb.git("ls-files", cwd=install)
        porcelain_before = sb.git("status", "--porcelain", "-uall", cwd=install)
        # canonical unresolvable (env override only — real repo never targeted)
        broken_env = {**sb.env,
                      "AIOS_CANONICAL_CHECKOUT": str(sb.root / "no-such-checkout")}
        rc, d, out, err = sb.capture(
            ["--run", "sess-12", "--text", TEXT_REF,
             "--source-url", URL_VENDOR, "--access-date", "2026-12-22"],
            env=broken_env)
        self.assertEqual(rc, 4, out + err)
        self.assertEqual(d["result"], "inbox-drop")
        self.assertEqual(d["failure"], "canonical-unresolvable")
        drops = [json.loads(p.read_text(encoding="utf-8"))
                 for p in sb.inbox.glob("cap-*.json")]
        unres = [r for r in drops if r.get("failure") == "canonical-unresolvable"
                 and (r.get("payload") or {}).get("content", "").startswith("<!-- PW-ENTRY")]
        self.assertTrue(unres, f"full payload must survive in the inbox: {drops}")
        # install completely untouched: HEAD, tracked tree, working tree
        self.assertEqual(sb.git("rev-parse", "HEAD", cwd=install), head_before)
        self.assertEqual(sb.git("ls-files", cwd=install), tree_before)
        self.assertEqual(sb.git("status", "--porcelain", "-uall", cwd=install),
                         porcelain_before)
        self.assertFalse((install / "prompt-writing/queue/captures/"
                          "000001-content.md").exists())
        # no queue pair was minted anywhere on the fake origin
        contents, _ = sb.queue_on_origin()
        self.assertEqual(contents, [])

    # -- guarantee 15 -----------------------------------------------------
    def test_two_concurrent_captures_land_exactly_once_as_distinct_pairs(self):
        """G15: two concurrent captures land exactly once as distinct
        drainable content+status pairs (captures vs captures under the one
        named lock)."""
        sb = self.new_sandbox()
        results = {}

        def worker(name, text):
            rc, d, out, err = sb.capture(
                ["--run", f"concurrent-{name}", "--text", text,
                 "--source-url", URL_VENDOR, "--access-date", "2026-12-22"])
            results[name] = (rc, d, out, err)

        barrier = threading.Barrier(2, timeout=30)

        def gated(name, text):
            barrier.wait()
            worker(name, text)

        texts = {
            "a": "Prefer a single measurable acceptance target over vague "
                 "quality adjectives when defining done.",
            "b": "Break multi-outcome tasks into per-step verifiable checks.",
        }
        threads = [threading.Thread(target=gated, args=(n, t))
                   for n, t in texts.items()]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)
        self.assertEqual(set(results), {"a", "b"})
        for name, (rc, d, out, err) in results.items():
            self.assertEqual(rc, 0, f"{name}: {out}{err}")
            self.assertEqual(d["result"], "committed")
        seqs = {results["a"][1]["seq"], results["b"][1]["seq"]}
        caps = {results["a"][1]["capture_id"], results["b"][1]["capture_id"]}
        self.assertEqual(seqs, {1, 2}, f"distinct seqs required, got {seqs}")
        self.assertEqual(len(caps), 2)
        contents, statuses = sb.queue_on_origin()
        self.assertEqual(len(contents), 2, "exactly two content files")
        self.assertEqual(len(statuses), 2)
        self.assertEqual(sorted(s["status"] for s in statuses),
                         ["queued", "queued"])
        bodies = [sb.git("show", f"master:{c}", cwd=sb.origin)
                  for c in contents]
        self.assertNotEqual(bodies[0], bodies[1])
        for name, text in texts.items():
            self.assertTrue(any(text in b for b in bodies),
                            f"{name}: its own text must appear in exactly "
                            f"one immutable content file")
        # both drain, each exactly once
        rc, d, out, err = sb.drain()
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(sorted(a["seq"] for a in d["applied"]), [1, 2])
        _, statuses = sb.queue_on_origin()
        self.assertEqual([s["status"] for s in statuses], ["applied", "applied"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
