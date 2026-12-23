"""Unit tests for synthesizer.py eval failure diagnostics.

subprocess.run is mocked (queued returncode/stdout pairs, no-op sleep):
retry paths assert MAX_EVAL_RETRIES + 1 calls, never-retry paths assert 1.
"""
import subprocess
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import synthesizer as sy  # noqa: E402


def _proc(rc, out="", err=""):
    return subprocess.CompletedProcess(args=["hermes"], returncode=rc,
                                       stdout=out, stderr=err)


def _eval():
    return sy._evaluate_single_plan("qwen", "compact plan", "user prompt",
                                    {"weighted_score": 4.0}, 30)


def test_eval_exit1_retries_then_reports_stdout_tail():
    proc = _proc(1, "Error: model 'Qwen3.8-27B' not found "
                    "(serving 'Muse-Glimmer-1.5')", "")
    with mock.patch.object(sy.subprocess, "run", return_value=proc) as m, \
            mock.patch.object(sy.time, "sleep"):
        ev = _eval()
    assert m.call_count == sy.MAX_EVAL_RETRIES + 1
    assert ev["strengths"] == [] and ev["weaknesses"] == []
    assert "exit code 1" in ev["error"]
    assert "Muse-Glimmer-1.5" in ev["error"]  # stdout tail captured


def test_eval_exit1_empty_stdout_still_reports():
    with mock.patch.object(sy.subprocess, "run",
                           return_value=_proc(1, "", "")) as m, \
            mock.patch.object(sy.time, "sleep"):
        ev = _eval()
    assert m.call_count == sy.MAX_EVAL_RETRIES + 1
    assert "exit code 1" in ev["error"]
    assert "stdout tail" not in ev["error"]


def test_eval_success_single_call():
    proc = _proc(0, '{"strengths": ["clear steps"], "weaknesses": ["no tests"]}')
    with mock.patch.object(sy.subprocess, "run", return_value=proc) as m, \
            mock.patch.object(sy.time, "sleep"):
        ev = _eval()
    assert m.call_count == 1
    assert ev["error"] is None
    assert ev["strengths"] == ["clear steps"]
    assert ev["weaknesses"] == ["no tests"]


def test_eval_unparseable_retries_then_reports_stdout_tail():
    with mock.patch.object(sy.subprocess, "run",
                           return_value=_proc(0, "I cannot help with that.", "")) as m, \
            mock.patch.object(sy.time, "sleep"):
        ev = _eval()
    assert m.call_count == sy.MAX_EVAL_RETRIES + 1
    assert "JSON extraction failed" in ev["error"]
    assert "cannot help" in ev["error"]


def test_eval_timeout_never_retried():
    with mock.patch.object(sy.subprocess, "run", side_effect=subprocess.TimeoutExpired(
            cmd="hermes", timeout=5)) as m:
        ev = _eval()
    assert m.call_count == 1
    assert "timed out" in ev["error"]