#!/usr/bin/env python3
"""Tests for bailey_dispatch — subprocess fully mocked (no LLM calls).

Scenarios (per aios-repo-maintenance: hermes-chat dispatches get mocked,
assert call counts per scenario):
  1. valid continue verdict  -> 1 hermes call, exit 0, open+ok call log
  2. invalid verdict twice   -> 2 hermes calls, exit 2, open+failed
  3. timeout both attempts   -> 2 hermes calls, exit 2
  4. contract validator unit checks (saturate gates, continue evidence rule)
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bailey_dispatch as bd  # noqa: E402


def fake_verdict(n=2, decision="continue", **over):
    v = {
        "iteration": n, "decision": decision, "confidence": 0.7,
        "rule_applied": ["GT-SATISFIED"] if decision == "saturate" else ["THIN-BLOCK"],
        "criteria_declared": {"tier1_max": 2},
        "new_specs": [], "thin_categories": [] if decision == "saturate" else ["edge-cases"],
        "orphan_categories": [], "volatile_categories": [],
        "negative_cases": [{"scenario": "s", "pass": decision == "saturate"}],
        "reviewer_all_clear": True, "all_clear_credible": True,
        "echo_suspect": False, "regression_repeats": 0,
        "predicted_gain_next": "none" if decision == "saturate" else "structural",
        "sampling_directive": None if decision == "saturate" else "probe the thin edge-case grid",
        "suggest_self_improve": False, "self_improve_rationale": None,
        "rationale": "r", "evidence": ["review_2.txt:L1: \"quote\""],
    }
    v.update(over)
    return v


class Harness(unittest.TestCase):
    def setUp(self):
        self.tf = tempfile.mkdtemp()
        self.ws = tempfile.mkdtemp()
        for i in (0, 1, 2):
            with open(os.path.join(self.tf, f"prompt_{i}.txt"), "w") as f:
                f.write(f"prompt {i}\nline\n")
        for i in (1, 2):
            for kind in ("review", "plan"):
                with open(os.path.join(self.tf, f"{kind}_{i}.txt"), "w") as f:
                    f.write(f"{kind} {i}\n")

    def args(self, *extra):
        return ["--task-folder", self.tf, "--iteration", "2",
                "--run-workspace", self.ws, "--no-metrics"] + list(extra)


class TestDispatch(Harness):
    def test_valid_continue(self):
        def side_effect(cmd, **kw):
            if "kakis_call_log" in " ".join(cmd):
                return subprocess.CompletedProcess(cmd, 0, "", "")
            with open(os.path.join(self.tf, "saturation_2.json"), "w") as f:
                json.dump(fake_verdict(2), f)
            return subprocess.CompletedProcess(cmd, 0, "BAILEY_DONE ...", "")
        with mock.patch.object(bd.subprocess, "run", side_effect=side_effect) as m:
            rc = bd.main(self.args())
        self.assertEqual(rc, 0)
        hermes_calls = [c for c in m.call_args_list if c.args and c.args[0][0] == "hermes"]
        self.assertEqual(len(hermes_calls), 1)
        logs = [c for c in m.call_args_list if c.args and "kakis_call_log" in " ".join(c.args[0])]
        self.assertEqual(len(logs), 2)  # open + ok

    def test_invalid_verdict_retries_then_fails(self):
        calls = {"n": 0}
        def side_effect(cmd, **kw):
            if "kakis_call_log" in " ".join(cmd):
                return subprocess.CompletedProcess(cmd, 0, "", "")
            calls["n"] += 1
            with open(os.path.join(self.tf, "saturation_2.json"), "w") as f:
                f.write("{ broken")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(bd.subprocess, "run", side_effect=side_effect):
            rc = bd.main(self.args())
        self.assertEqual(rc, 2)
        self.assertEqual(calls["n"], 2)  # attempts=2

    def test_timeout_both_attempts(self):
        calls = {"n": 0}
        def side_effect(cmd, **kw):
            if "kakis_call_log" in " ".join(cmd):
                return subprocess.CompletedProcess(cmd, 0, "", "")
            calls["n"] += 1
            raise subprocess.TimeoutExpired(cmd, 1)
        with mock.patch.object(bd.subprocess, "run", side_effect=side_effect):
            rc = bd.main(self.args())
        self.assertEqual(rc, 2)
        self.assertEqual(calls["n"], 2)

    def test_no_run_workspace_skips_logging(self):
        def side_effect(cmd, **kw):
            with open(os.path.join(self.tf, "saturation_2.json"), "w") as f:
                json.dump(fake_verdict(2), f)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(bd.subprocess, "run", side_effect=side_effect) as m:
            rc = bd.main(["--task-folder", self.tf, "--iteration", "2", "--no-metrics"])
        self.assertEqual(rc, 0)
        logs = [c for c in m.call_args_list if c.args and "kakis_call_log" in " ".join(c.args[0])]
        self.assertEqual(logs, [])


class TestValidator(unittest.TestCase):
    def _check(self, verdict):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(verdict, f)
            path = f.name
        try:
            return bd.validate(path, 2)
        finally:
            os.unlink(path)

    def test_saturate_requires_empty_blocks(self):
        ok, _ = self._check(fake_verdict(2, "saturate"))
        self.assertTrue(ok)
        ok, reason = self._check(fake_verdict(2, "saturate", thin_categories=["x"]))
        self.assertFalse(ok)
        ok, reason = self._check(fake_verdict(2, "saturate",
                                              negative_cases=[{"scenario": "s", "pass": False}]))
        self.assertFalse(ok)

    def test_continue_needs_named_reason(self):
        ok, _ = self._check(fake_verdict(2, "continue"))
        self.assertTrue(ok)
        # no thin/orphan/volatile, no failed negative cases, no predicted gain
        ok, _ = self._check(fake_verdict(2, "continue", thin_categories=[],
                                         negative_cases=[],
                                         predicted_gain_next="none"))
        self.assertFalse(ok)

    def test_continue_predicted_gain_needs_directive(self):
        ok, _ = self._check(fake_verdict(2, "continue", sampling_directive=None))
        self.assertFalse(ok)

    def test_iteration_mismatch_and_evidence(self):
        ok, _ = self._check(fake_verdict(2))
        self.assertTrue(ok)
        ok, _ = self._check(fake_verdict(2, iteration=1))
        self.assertFalse(ok)
        ok, _ = self._check(fake_verdict(2, evidence=[]))
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main(verbosity=2)
