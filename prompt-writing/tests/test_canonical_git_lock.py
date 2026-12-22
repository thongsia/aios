"""Shared-lock guarantees on the canonical checkout: a conflicting origin
commit fires canonical-divergence with installs staying unsynced; a capture
concurrent with a non-queue canonical writer (install sync via the helper)
lands exactly once under the one named lock; and a foreign-path dirty tree
aborts the writer preserving BOTH payloads while firing canonical-foreign-dirty.

stdlib unittest only; git via subprocess; fake local bare origin only.
"""
import json
import os
import subprocess
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _sandbox import (LoopTestCase, TEXT_REF, TEXT_EXTRA, URL_VENDOR)  # noqa: E402

TECH_REL = "prompt-writing/references/techniques.md"

WRITER_SRC = '''"""Non-queue canonical writer: install re-sync under the shared
aios-canonical-git lock (helper-acquired, as aios-repo-maintenance prescribes).
Holds the lock for a bounded window (<=2.5s) so concurrent writers only ever
WAIT on the documented 4-attempt 2s..60s retry policy."""
import os, sys, time, subprocess
sys.path.insert(0, os.environ["PW_TESTS_SCRIPTS"])
import canonical_git as cg

install, marker_held, marker_go, marker_done = sys.argv[1:5]
ctx = cg.acquire_lock(repo=install)          # same named lock as every writer
with open(marker_held, "w") as f:
    f.write(str(time.time()))
deadline = time.monotonic() + 2.5            # bounded hold, never a sleep loop
while not os.path.exists(marker_go) and time.monotonic() < deadline:
    time.sleep(0.05)
subprocess.run(["git", "-C", install, "fetch", "-q", "origin"], check=True)
subprocess.run(["git", "-C", install, "merge", "-q", "--ff-only",
                "origin/master"], check=True)
ctx.release()
with open(marker_done, "w") as f:
    f.write(str(time.time()))
'''


class CanonicalGitLockTests(LoopTestCase, unittest.TestCase):
    tag = "lock"

    # -- guarantee 13 -----------------------------------------------------
    def test_conflicting_origin_commit_fires_divergence_and_installs_stay_unsynced(self):
        """G13: a conflicting origin commit fires canonical-divergence;
        local commits are kept and installs stay unsynced."""
        sb = self.new_sandbox()
        install = sb.make_install()
        install_head_before = sb.git("rev-parse", "HEAD", cwd=install)
        # a reference-tier entry waits in the queue (pushed cleanly)
        rc, d, out, err = sb.capture(["--run", "diverge-13", "--text",
                                      TEXT_REF, "--source-url", URL_VENDOR,
                                      "--access-date", "2026-12-22"])
        self.assertEqual(rc, 0, out + err)
        seq = d["seq"]
        origin_head_seed = sb.git("rev-parse", "master", cwd=sb.origin)
        # a competing clone pushes a CONFLICTING commit to the same file tail
        other = sb.make_install("other")
        otech = other / TECH_REL
        otech.write_text(otech.read_text(encoding="utf-8")
                         + "\n- Competing origin edit touching the same tail.\n",
                         encoding="utf-8")
        sb.git("add", "-A", cwd=other)
        sb.git("commit", "-q", "-m", "conflicting origin commit", cwd=other)
        sb.git("push", "-q", "origin", "master", cwd=other)
        origin_head_conflict = sb.git("rev-parse", "master", cwd=sb.origin)
        self.assertNotEqual(origin_head_conflict, origin_head_seed)
        # the drain fire commits its apply, then hits the rebase conflict
        rc, d, out, err = sb.drain()
        self.assertEqual(rc, 4, out + err)
        self.assertTrue(d["inbox_drops"], out)
        drop_names = [Path(x["drop"]).name for x in d["inbox_drops"]]
        drops = [json.loads((sb.inbox / n).read_text(encoding="utf-8"))
                 for n in drop_names]
        div = [x for x in drops if x.get("failure") == "canonical-divergence"]
        self.assertTrue(div, f"named divergence drop required: {drops}")
        # local commits KEPT, never force-reset/force-pushed
        ahead = sb.git("rev-list", "--count", "origin/master..HEAD")
        self.assertGreaterEqual(int(ahead), 1, "local commits must survive")
        self.assertEqual(sb.git("rev-parse", "master", cwd=sb.origin),
                         origin_head_conflict,
                         "the conflicting origin commit must not be overwritten")
        self.assertFalse((sb.repo / ".git" / "rebase-merge").exists())
        self.assertFalse((sb.repo / ".git" / "rebase-apply").exists())
        # installs stay UNSYNCED that fire: nobody touched the install clone
        self.assertEqual(sb.git("rev-parse", "HEAD", cwd=install),
                         install_head_before)
        self.assertEqual(sb.git("status", "--porcelain", "-uall", cwd=install),
                         "")
        # the checker reports the named divergence health signal
        rc, chk, out, err = sb.checker("queue-only")
        names = [h["check"] for h in chk["health"]]
        self.assertIn("canonical-divergence", names, str(chk["health"]))
        # and the queue entry is NOT applied (rebase aborted before push)
        _, statuses = sb.queue_on_origin()
        self.assertEqual([s["status"] for s in statuses], ["queued"])

    # -- guarantee 16 -----------------------------------------------------
    def test_capture_concurrent_with_install_sync_writer_lands_exactly_once(self):
        """G16: a capture concurrent with a non-queue canonical writer
        (install sync via the helper) lands exactly once under the shared
        lock — the two serialize, they never interleave."""
        sb = self.new_sandbox()
        install = sb.make_install()
        bin_dir = sb.root / "bin"
        bin_dir.mkdir()
        writer = bin_dir / "install_sync_writer.py"
        writer.write_text(WRITER_SRC, encoding="utf-8")
        markers = [sb.root / m for m in
                   ("sync-held", "sync-go", "sync-done")]
        env = {**sb.env}
        # PW_TESTS_SCRIPTS points at the SANDBOX scripts copy (frozen helper)
        env["PW_TESTS_SCRIPTS"] = str(sb.repo / "prompt-writing" / "scripts")
        proc = subprocess.Popen(
            [sys.executable, str(writer), str(install), *[str(m) for m in markers]],
            env=env, cwd=str(sb.repo), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True)
        self.assertTrue(sb.wait_until(markers[0].exists, timeout=30),
                        "install-sync writer never acquired the shared lock")
        # while it holds the lock, launch the capture: it must WAIT (bounded
        # retry/backoff), never write concurrently, and land exactly once
        cap_started = time.time()
        rc, d, out, err = sb.capture(["--run", "concurrent-16", "--text",
                                      TEXT_REF, "--source-url", URL_VENDOR,
                                      "--access-date", "2026-12-22"])
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(d["result"], "committed")
        markers[1].write_text("go", encoding="utf-8")   # release the sync writer
        proc.wait(timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(markers[2].exists())
        # serialized: the capture started while the sync writer HELD the
        # shared lock, yet its commit is stamped only AFTER the release
        sync_held = float(markers[0].read_text(encoding="utf-8"))
        sync_done = float(markers[2].read_text(encoding="utf-8"))
        self.assertLessEqual(sync_held, cap_started,
                             "capture started while the sync writer held it")
        commit_ts = int(sb.git("log", "-1", "--format=%ct"))
        self.assertGreaterEqual(commit_ts, int(sync_done),
                                "capture wrote while the other writer held "
                                "the shared lock?")
        # exactly one pair, correct status, origin in sync
        contents, statuses = sb.queue_on_origin()
        self.assertEqual(len(contents), 1)
        self.assertEqual(statuses[0]["status"], "queued")
        self.assertEqual(statuses[0]["capture_id"], d["capture_id"])
        self.assertEqual(sb.git("rev-parse", "master", cwd=sb.origin),
                         sb.git("rev-parse", "HEAD"))
        # install completed its sync cleanly under the same lock
        self.assertEqual(sb.git("status", "--porcelain", "-uall", cwd=install),
                         "")

    # -- guarantee 17 -----------------------------------------------------
    def test_foreign_dirty_tree_aborts_writer_preserving_both_payloads(self):
        """G17: a foreign-path dirty tree aborts the writer touching nothing
        — BOTH the foreign changes and the writer's own payload are preserved
        (the latter via the inbox) — and fires canonical-foreign-dirty."""
        sb = self.new_sandbox()
        foreign = sb.repo / "someone-elses-work.txt"
        foreign.write_text("foreign payload that must survive\n",
                           encoding="utf-8")
        head_before = sb.git("rev-parse", "HEAD")
        rc, d, out, err = sb.capture(["--run", "foreign-17", "--text",
                                      TEXT_EXTRA, "--source-url", URL_VENDOR,
                                      "--access-date", "2026-12-22"])
        self.assertEqual(rc, 4, out + err)
        self.assertEqual(d["result"], "inbox-drop")
        self.assertEqual(d["failure"], "canonical-foreign-dirty")
        # signal payload: the offending paths are named
        self.assertIn("someone-elses-work.txt",
                      [Path(p).name for p in d.get("foreign", [])])
        rec = json.loads(Path(d["drop"]).read_text(encoding="utf-8"))
        self.assertEqual(rec["failure"], "canonical-foreign-dirty")
        # (a) the writer's own payload survived intact in the inbox
        self.assertTrue(rec["payload"]["content"].startswith("<!-- PW-ENTRY"))
        self.assertEqual(rec["payload"]["status"]["capture_id"],
                         d["capture_id"])
        # (b) the foreign change is untouched — nothing cleaned/stashed
        self.assertEqual(
            foreign.read_text(encoding="utf-8"),
            "foreign payload that must survive\n")
        # (c) nothing was written or committed by the aborted writer
        self.assertEqual(sb.git("rev-parse", "HEAD"), head_before)
        contents, _ = sb.queue_on_origin()
        self.assertEqual(contents, [])
        # (d) the lock was released for the next writer: clear the foreign
        # dirt and the very next capture succeeds normally
        foreign.unlink()
        rc, d, out, err = sb.capture(["--run", "after-foreign", "--text",
                                      TEXT_REF, "--source-url", URL_VENDOR,
                                      "--access-date", "2026-12-22"])
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(d["seq"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
