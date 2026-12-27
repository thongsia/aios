"""Unit tests for kakis_export.py pure functions."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import kakis_export as ke  # noqa: E402


def test_doc_id_artifact_deterministic():
    a = ke.doc_id_artifact("run1", "dory/plan_1.txt")
    b = ke.doc_id_artifact("run1", "dory/plan_1.txt")
    c = ke.doc_id_artifact("run1", "dory/plan_2.txt")
    d = ke.doc_id_artifact("run2", "dory/plan_1.txt")
    assert a == b
    assert a != c
    assert a != d


def test_norm_ts():
    assert ke.norm_ts("2026-10-14T12:42:13+0800") == "2026-10-14T12:42:13+08:00"
    assert ke.norm_ts("2026-10-14T08:16:55.019505+00:00") == "2026-10-14T08:16:55.019505+00:00"
    assert ke.norm_ts("2026-10-06T01:40:31.568857") == "2026-10-06T01:40:31.568857+08:00"
    assert ke.norm_ts("") is None
    assert ke.norm_ts(None) is None
    assert ke.norm_ts("not-a-date") is None


def test_classify():
    cases = [
        ("kakis_state.json", "state", "execute"),
        ("feasibility.md", "feasibility", "research"),
        ("final_plan.txt", "plan", "dory"),
        ("dory_brief.md", "brief", "dory"),
        ("bob_plan.md", "bob_plan", "bob"),
        ("bob_results.json", "bob_results", "bob"),
        ("gate1_message.txt", "gate_message", "gate1"),
        ("batch_a_report.json", "execution_report", "execute"),
        ("dory/prompt_3.txt", "prompt", "dory"),
        ("dory/plan_3.txt", "plan", "dory"),
        ("dory/review_3.txt", "review", "dory"),
        ("bob/plan.md", "bob_plan", "bob"),
        ("bob/qwen/output.txt", "other", "bob"),
        ("device_results.md", "device", "execute"),
        ("results_2022plus_robustness.csv", "data", "execute"),
    ]
    for rel, want_kind, want_phase in cases:
        kind, phase, _module = ke.classify(rel, "execute")
        assert kind == want_kind, f"{rel}: kind {kind} != {want_kind}"
        assert phase == want_phase, f"{rel}: phase {phase} != {want_phase}"


def test_artifact_doc_content_policy(tmp_path=None):
    d = Path(tempfile.mkdtemp())
    try:
        small = d / "small.txt"
        small.write_text("hello world" * 10)
        doc, ok = ke.artifact_doc("run1", "small.txt", small, "other", "execute", None)
        assert ok == "ok"
        assert doc["content"] == "hello world" * 10
        assert doc["sha256"] == __import__("hashlib").sha256(b"hello world" * 10).hexdigest()
        assert doc["head"].startswith("hello world")

        big = d / "big.md"
        big.write_text("x" * (ke.CONTENT_LIMIT + 10))
        doc2, ok2 = ke.artifact_doc("run1", "big.md", big, "other", "execute", None)
        assert ok2 == "ok"
        assert "content" not in doc2
        assert len(doc2["head"]) <= ke.HEAD_LIMIT
        assert doc2["sha256"]

        binary = d / "img.png"
        binary.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)
        doc3, ok3 = ke.artifact_doc("run1", "img.png", binary, "other", "execute", None)
        assert ok3 == "ok"
        assert "content" not in doc3
        assert doc3["sha256"]
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_calls_from_jsonl(tmp_path=None):
    d = Path(tempfile.mkdtemp())
    try:
        p = d / "calls.jsonl"
        p.write_text(
            json.dumps({"seq": 1, "module": "dory_planner", "ts": "2026-10-14T13:00:00+08:00",
                        "goal_head": "g", "input_refs": ["dory/prompt_1.txt"],
                        "status": "ok", "ended_ts": "2026-10-14T13:09:00+08:00",
                        "result_summary_head": "r", "output_refs": ["dory/plan_1.txt"]}) + "\n"
            + "not json\n"
            + json.dumps({"module": "no-seq"}) + "\n"
        )
        calls = ke.calls_from_jsonl(p)
        assert len(calls) == 1
        c = calls[0]
        assert c["seq"] == 1 and c["module"] == "dory_planner"
        assert c["started_at"] == "2026-10-14T13:00:00+08:00"
        assert c["input_refs"] == ["dory/prompt_1.txt"]
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_calls_dedupe():
    primary = [{"seq": 1, "module": "dory_planner"}, {"seq": 2, "module": "dory_reviewer"}]
    additions = [{"seq": 1, "module": "dory_planner"},  # dup -> dropped
                 {"seq": 3, "module": "igor"}]          # new -> kept
    out = ke.dedupe_calls(primary, additions)
    pairs = {(c["seq"], c["module"]) for c in out}
    assert pairs == {(1, "dory_planner"), (2, "dory_reviewer"), (3, "igor")}
    assert out[0]["seq"] == 1 and out[-1]["seq"] == 3


def test_calls_dedupe_event_identity():
    # Reconstruction re-derives its own seq numbering, so (seq, module)
    # never collides with live records — the old key let shadow duplicates
    # of live events through under different seq numbers (win-pt2025
    # 2026-12-14: reconstructed seq 8-12 mirrored alongside the live
    # seq 16-21 records of the same Bob dispatch).
    primary = [
        {"seq": 1, "module": "igor", "iteration": 1},
        {"seq": 2, "module": "dory_planner", "iteration": 1},
        {"seq": 16, "module": "bob_synth", "variant": "dispatch"},
        {"seq": 17, "module": "bob_harness", "variant": "qwen"},
        {"seq": 18, "module": "bob_harness", "variant": "dsh"},
    ]
    additions = [
        {"seq": 1, "module": "dory_planner", "iteration": 1},        # shadow of live -> dropped
        {"seq": 2, "module": "dory_planner", "iteration": 2},        # genuinely missing -> kept
        {"seq": 7, "module": "igor"},                                # shadow of live igor (singleton) -> dropped
        {"seq": 8, "module": "bob_harness", "variant": "qwen"},      # shadow of live -> dropped
        {"seq": 9, "module": "bob_harness", "variant": "opencode"},  # genuinely missing -> kept
        {"seq": 12, "module": "bob_synth"},                          # shadow of live bob_synth (singleton) -> dropped
    ]
    out = ke.dedupe_calls(primary, additions)
    keys = {(c["seq"], c["module"], c.get("variant"), c.get("iteration")) for c in out}
    assert len(out) == 7, out
    assert (2, "dory_planner", None, 2) in keys
    assert (9, "bob_harness", "opencode", None) in keys
    assert (8, "bob_harness", "qwen", None) not in keys
    assert (1, "dory_planner", None, 1) not in keys
    assert (7, "igor", None, None) not in keys
    assert (12, "bob_synth", None, None) not in keys


def test_calls_from_jsonl_recover_double_encoded():
    d = Path(tempfile.mkdtemp())
    try:
        p = d / "calls.jsonl"
        inner = json.dumps({"seq": 1, "module": "dory_planner",
                            "ts": "2026-12-14T13:00:00+08:00", "status": "ok",
                            "ended_ts": "2026-12-14T13:09:00+08:00",
                            "result_summary_head": "r"})
        p.write_text(json.dumps(inner) + "\n"                     # double-encoded -> recovered
                     + "garbage not json\n"                       # unparseable -> skipped
                     + json.dumps([1, 2, 3]) + "\n"               # non-dict -> skipped
                     + json.dumps({"seq": "not-an-int", "module": "igor"}) + "\n"  # bad seq -> skipped
                     + json.dumps({"seq": 2, "module": "igor", "status": "partial"}) + "\n")
        import io
        from contextlib import redirect_stderr
        buf = io.StringIO()
        with redirect_stderr(buf):
            calls = ke.calls_from_jsonl(p)
        assert len(calls) == 2, calls
        assert calls[0]["seq"] == 1 and calls[0]["module"] == "dory_planner"
        assert calls[0]["result_summary"] == "r"
        assert calls[1]["seq"] == 2 and calls[1]["status"] == "partial"
        warn = buf.getvalue()
        assert "recovered 1" in warn and "skipped 3" in warn, warn
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_reconstruct_calls(tmp_path=None):
    d = Path(tempfile.mkdtemp())
    try:
        run_ws = d / "run"
        run_ws.mkdir()
        dory = d / "dory"
        dory.mkdir()
        (run_ws / "feasibility.md").write_text("=== FEASIBILITY: GO ===")
        (run_ws / "bob_results.json").write_text(json.dumps({
            "normalized": [{"harness": "hermes", "status": "ok", "exit_code": 0, "duration_s": 100},
                           {"harness": "qwen", "status": "timeout", "exit_code": 124, "duration_s": 900}],
            "evaluation": {"best_plan_harness": "hermes"},
        }))
        (run_ws / "batch_a_report.json").write_text("{}")
        for n in (1, 2):
            (dory / f"prompt_{n}.txt").write_text(f"p{n}")
            (dory / f"plan_{n}.txt").write_text(f"plan{n}")
            (dory / f"review_{n}.txt").write_text(f"rev{n}")
        calls = ke.reconstruct_calls(run_ws, dory, None, "run1", {"goal": "g", "gate0_verdict": "GO"})
        modules = [(c["seq"], c["module"], c.get("iteration")) for c in calls]
        # dory: planner1, reviewer1, planner2, reviewer2
        assert ("dory_planner", 1) in [(m, i) for _, m, i in modules]
        assert ("dory_reviewer", 2) in [(m, i) for _, m, i in modules]
        bob = [c for c in calls if c["module"] == "bob_harness"]
        assert len(bob) == 2
        assert {c["variant"] for c in bob} == {"hermes", "qwen"}
        assert any(c["status"] == "timeout" for c in bob)
        assert any(c["module"] == "bob_synth" for c in calls)
        assert any(c["module"] == "execution_batch" for c in calls)
        assert any(c["module"] == "igor" and c["result_summary"] == "verdict=GO" for c in calls)
        seqs = [c["seq"] for c in calls]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_walk_workspace_pruning(tmp_path=None):
    d = Path(tempfile.mkdtemp())
    try:
        import shutil
        root = d / "bob"
        (root / "home" / ".cache").mkdir(parents=True)
        (root / "home" / ".cache" / "x.bin").write_bytes(b"x")
        (root / "qwen" / "home").mkdir(parents=True)
        (root / "qwen" / "home" / "session.jsonl").write_text("{}")
        (root / "qwen" / "out.txt").write_text("o")
        (root / "plan.md").write_text("plan")
        got = {rel for rel, _ in ke.walk_workspace(root, "bob")}
        assert got == {"bob/plan.md", "bob/qwen/out.txt"}, got
        # run workspace: 'home' is NOT pruned, dotfiles/dirs are
        root2 = d / "run"
        (root2 / "home").mkdir(parents=True)
        (root2 / "home" / "notes.txt").write_text("n")
        (root2 / ".hidden").mkdir()
        (root2 / ".hidden" / "secret.txt").write_text("s")
        (root2 / "final_plan.txt").write_text("p")
        got2 = {rel for rel, _ in ke.walk_workspace(root2, "")}
        assert got2 == {"home/notes.txt", "final_plan.txt"}, got2
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_run_doc_feasibility_verdict_key(tmp_path=None):
    d = Path(tempfile.mkdtemp())
    try:
        run_ws = d / "run"
        run_ws.mkdir()
        # live state key is mirrored
        doc = ke.run_doc(run_ws, {"run_id": "r1", "phase": "completed",
                                  "feasibility_verdict": "GO"}, 0, 0)
        assert doc["feasibility_verdict"] == "GO"
        # legacy key still mirrored (older runs/fixtures)
        doc2 = ke.run_doc(run_ws, {"run_id": "r2", "phase": "completed",
                                   "gate0_verdict": "RISKY"}, 0, 0)
        assert doc2["feasibility_verdict"] == "RISKY"
        # live key wins when both present
        doc3 = ke.run_doc(run_ws, {"run_id": "r3", "phase": "completed",
                                   "feasibility_verdict": "GO",
                                   "gate0_verdict": "NO-GO"}, 0, 0)
        assert doc3["feasibility_verdict"] == "GO"
        # neither key -> null
        doc4 = ke.run_doc(run_ws, {"run_id": "r4", "phase": "completed"}, 0, 0)
        assert doc4["feasibility_verdict"] is None
        # reconstructed igor call carries the same dual-key read
        (run_ws / "feasibility.md").write_text("=== FEASIBILITY: GO ===")
        dory = d / "dory"
        dory.mkdir()
        calls = ke.reconstruct_calls(run_ws, dory, None, "r5",
                                     {"goal": "g", "feasibility_verdict": "GO"})
        igor = [c for c in calls if c["module"] == "igor"]
        assert igor and igor[0]["result_summary"] == "verdict=GO"
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_run_doc_gates_sources(tmp_path=None):
    d = Path(tempfile.mkdtemp())
    try:
        # sentinels + gate_decided dict populate gate0/gate1/gate2
        run_ws = d / "run"
        run_ws.mkdir()
        (run_ws / ".gate_decided_gate1").write_text(
            "auto_proceed at 2026-12-22T11:20:15.896190+00:00\n")
        (run_ws / ".gate_decided_gate2").write_text(
            "auto_proceed at 2026-12-22T13:32:13.925819+00:00\n")
        state = {"run_id": "r1", "phase": "execute",
                 "gate_decided": {"gate0": "proceed-manual"}}
        doc = ke.run_doc(run_ws, state, 0, 0)
        g = doc["gates"]
        assert g["gate0"]["decision"] == "proceed"
        assert g["gate1"]["decision"] == "auto_proceed"
        assert g["gate1"]["auto_proceeded"] is True
        assert g["gate1"]["decided_at"] == "2026-12-22T11:20:15.896190+00:00"
        assert g["gate2"]["decision"] == "auto_proceed"
        assert g["gate2"]["decided_at"] == "2026-12-22T13:32:13.925819+00:00"
        # no sentinels, no dict -> gate0 inference only
        run_ws2 = d / "run2"
        run_ws2.mkdir()
        doc2 = ke.run_doc(run_ws2, {"run_id": "r2", "phase": "dory"}, 0, 0)
        assert set(doc2["gates"] or {}) == {"gate0"}
        # waiting gate reported as pending
        run_ws3 = d / "run3"
        run_ws3.mkdir()
        doc3 = ke.run_doc(run_ws3, {"run_id": "r3", "phase": "gate1",
                                    "gate": "gate1", "gate_waiting": True}, 0, 0)
        assert doc3["gates"]["gate1"]["decision"] == "pending"
        # corrupt sentinel -> ignored, no crash, no gate1 key
        run_ws4 = d / "run4"
        run_ws4.mkdir()
        (run_ws4 / ".gate_decided_gate1").write_text("garbage")
        doc4 = ke.run_doc(run_ws4, {"run_id": "r4", "phase": "bob"}, 0, 0)
        assert "gate1" not in (doc4["gates"] or {})
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_run_doc_gate0_abort_inference(tmp_path=None):
    """Aborted runs mirror gate0 as 'abort' unless they reached Dory+.

    A run aborted by the user at Gate 0 (no Dory progression) was previously
    mirrored as gate0.decision='proceed' because the phase-progression
    inference treated any phase != research as 'gate0 passed'.
    """
    d = Path(tempfile.mkdtemp())
    try:
        # aborted at Gate 0, no Dory progression -> 'abort'
        run_ws = d / "abort_g0"
        run_ws.mkdir()
        doc = ke.run_doc(run_ws, {"run_id": "a1", "phase": "aborted",
                                  "gate": "gate0", "gate_waiting": False,
                                  "abort_reason": "User replied '/kakis abort' at Gate 0"}, 0, 0)
        assert doc["gates"]["gate0"]["decision"] == "abort"
        # aborted during Dory (reached past Gate 0) -> 'proceed'
        run_ws2 = d / "abort_dory"
        run_ws2.mkdir()
        doc2 = ke.run_doc(run_ws2, {"run_id": "a2", "phase": "aborted",
                                    "gate": "gate0", "gate_waiting": False,
                                    "dory_workspace": "/ws", "dory_iterations": 1,
                                    "abort_reason": "user abort during Dory"}, 0, 0)
        assert doc2["gates"]["gate0"]["decision"] == "proceed"
        # still waiting at gate0 -> reported 'pending' (gate_waiting block)
        run_ws3 = d / "wait_g0"
        run_ws3.mkdir()
        doc3 = ke.run_doc(run_ws3, {"run_id": "a3", "phase": "gate0",
                                    "gate": "gate0", "gate_waiting": True}, 0, 0)
        assert doc3["gates"]["gate0"]["decision"] == "pending"
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)


def test_run_doc_gate_reply_verbatim_scope_and_decision(tmp_path=None):
    """Live orchestrator records the gate0 steer in gate0_scope /
    gate0_reply_verbatim, not the legacy gate0_user_note the exporter used
    to read. The gate0 scope note must be recovered from those keys.

    (gate1/gate2 carry no {gn}_decision key for a manual proceed, so their
    structured decision stays null and the reply text lives in scope_note —
    this test pins the scope-note recovery, not a decision parse.)
    """
    d = Path(tempfile.mkdtemp())
    try:
        run_ws = d / "verbatim"
        run_ws.mkdir()
        state = {"run_id": "v1", "phase": "completed", "gate": "gate2",
                 "gate_waiting": False,
                 "gate0_scope": "proceed, but add: log scan results to a new index",
                 "gate0_reply_verbatim": "proceed, but add: log scan results to a new index",
                 "gate1_scope": "proceed, but tighten the code-hash scope",
                 "gate1_reply_verbatim": "proceed, but tighten the code-hash scope",
                 "gate2_scope": "proceed, but with 2 corrections",
                 "gate2_reply_verbatim": "proceed, but with 2 corrections"}
        doc = ke.run_doc(run_ws, state, 0, 0)
        g = doc["gates"]
        # gate0 decision inferred from phase progression (completed run)
        assert g["gate0"]["decision"] == "proceed"
        # gate0 scope note recovered from gate0_scope (was null before fix)
        assert g["gate0"]["scope_note"] == "proceed, but add: log scan results to a new index"
        # gate1 scope note recovered from gate1_scope
        assert g["gate1"]["scope_note"] == "proceed, but tighten the code-hash scope"
        assert g["gate2"]["scope_note"] == "proceed, but with 2 corrections"
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
