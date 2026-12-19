#!/usr/bin/env python3
"""Bailey dispatch wrapper — orchestrator side of the saturation check.

Builds the prefix-only Bailey prompt, runs Bailey as a one-shot `hermes
chat` on a separate model lineage (provider `llama-11435`), validates the
verdict contract, and logs the `dory_saturation` call record. Exit 0 =
valid verdict written; exit 2 = Bailey unavailable (caller falls back to
Dory's legacy inline check — Bailey is best-effort, never a blocker).

Tests: test_bailey_dispatch.py (subprocess mocked).
"""
import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
PROTOCOL = os.path.join(HERE, "..", "references", "bailey-protocol.md")
METRICS = os.path.join(HERE, "saturation_metrics.py")
CALL_LOG = os.path.expanduser("~/.hermes/skills/aios/kakis/scripts/kakis_call_log.py")

REQUIRED_KEYS = ("iteration", "decision", "confidence", "rule_applied",
                 "criteria_declared", "rationale", "evidence")


def _iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def next_seq(run_ws):
    p = os.path.join(run_ws, "calls.jsonl")
    seq = 0
    if os.path.exists(p):
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    if isinstance(rec, str):
                        rec = json.loads(rec)
                    if isinstance(rec, dict) and isinstance(rec.get("seq"), int):
                        seq = max(seq, rec["seq"])
                except (json.JSONDecodeError, ValueError):
                    continue
    return seq + 1


def log_call(run_ws, seq, status, iteration, mode, summary=None, output_refs=None):
    if not run_ws or not os.path.exists(CALL_LOG):
        return
    cmd = [sys.executable, CALL_LOG, "--workspace", run_ws, "--seq", str(seq),
           "--module", "dory_saturation", "--status", status,
           "--variant", mode, "--iteration", str(iteration)]
    if status != "open":
        cmd += ["--ended-ts", _iso(), "--goal",
                f"Bailey saturation judgment, Dory iteration {iteration} (mode={mode})"]
        if summary:
            cmd += ["--summary", summary]
        for r in (output_refs or []):
            cmd += ["--output-ref", os.path.relpath(r, run_ws)]
    try:
        subprocess.run(cmd, capture_output=True, timeout=30, check=False)
    except (subprocess.TimeoutExpired, OSError):
        pass  # logging is best-effort


def build_prompt(tf, n, protocol_text, allowed):
    files = "\n".join(f"- {p}" for p in allowed)
    return (
        "You are Bailey, the saturation judge. Load and follow EXACTLY this "
        "protocol:\n\n=== BAILEY PROTOCOL ===\n" + protocol_text +
        "\n=== END PROTOCOL ===\n\n"
        f"TASK: judge iteration N={n}.\n"
        f"FILES TO READ (this allowlist ONLY — opening any file with index > {n}, "
        "or any file not listed, invalidates your judgment):\n" + files + "\n\n"
        f"WRITE these files into {tf}: saturation_{n}.json (verdict contract), "
        f"saturation_{n}.txt (demonstration memo), codebook_{n}.json (updated "
        "codebook snapshot; seed categories on the first round).\n"
        "Then print exactly one line: BAILEY_DONE decision=<continue|saturate> "
        "confidence=<0.0-1.0> thin=<count> nc_failed=<count>"
    )


def validate(path, n):
    """Return (ok, reason). Contract enforced per the design doc §4.4."""
    if not os.path.exists(path):
        return False, "verdict file missing"
    try:
        with open(path, encoding="utf-8") as f:
            j = json.loads(f.read())
    except (json.JSONDecodeError, OSError) as e:
        return False, f"unparseable verdict: {e}"
    for k in REQUIRED_KEYS:
        if k not in j:
            return False, f"missing key {k}"
    if j.get("iteration") != n:
        return False, f"iteration mismatch: {j.get('iteration')}"
    if j.get("decision") not in ("continue", "saturate"):
        return False, f"bad decision: {j.get('decision')}"
    if not j.get("rule_applied") or not j.get("criteria_declared") or not j.get("evidence"):
        return False, "rule_applied/criteria_declared/evidence must be non-empty"
    thin = j.get("thin_categories") or []
    orphan = j.get("orphan_categories") or []
    volatile = j.get("volatile_categories") or []
    nc_failed = [x for x in j.get("negative_cases", []) if not x.get("pass")]
    if j["decision"] == "saturate":
        if thin or orphan or volatile:
            return False, "saturate with non-empty thin/orphan/volatile"
        if nc_failed:
            return False, "saturate with failed negative cases"
        if "GT-SATISFIED" not in j.get("rule_applied", []):
            return False, "saturate without GT-SATISFIED rule"
    else:  # continue needs a named reason (no-refusal-without-evidence)
        has_reason = (thin or orphan or volatile or nc_failed
                      or j.get("predicted_gain_next") not in (None, "none"))
        if not has_reason:
            return False, "continue without any named reason (no-refusal-without-evidence)"
        if j.get("predicted_gain_next") not in (None, "none") and not j.get("sampling_directive"):
            return False, "predicted gain without sampling_directive"
    return True, ""


def run_bailey(prompt, tf, provider, model, timeout):
    cmd = ["hermes", "chat", "-q", prompt,
           "--provider", provider, "-m", model, "-t", "file", "--oneshot", "-Q"]
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=timeout, cwd=tf, check=False)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-folder", required=True)
    ap.add_argument("--iteration", required=True, type=int)
    ap.add_argument("--run-workspace", default=None)
    ap.add_argument("--mode", default=os.environ.get("BAILEY_MODE", "shadow"),
                    choices=["shadow", "binding"])
    ap.add_argument("--provider", default="llama-11435")
    ap.add_argument("--model", default="Qwen3.8-27B")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--attempts", type=int, default=2)
    ap.add_argument("--no-metrics", action="store_true", help="skip metrics prepass (tests)")
    args = ap.parse_args(argv)
    tf = os.path.abspath(os.path.expanduser(args.task_folder))
    n = args.iteration

    if not args.no_metrics:
        r = subprocess.run([sys.executable, METRICS, "--task-folder", tf,
                            "--iteration", str(n)], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            print(f"ERROR metrics prepass failed: {r.stderr.strip()}", file=sys.stderr)
            return 2

    with open(PROTOCOL, encoding="utf-8") as f:
        protocol_text = f.read()

    def p(name):
        return os.path.join(tf, name)
    allowed = [p(f"prompt_{n-1}.txt"), p(f"prompt_{n}.txt"),
               p(f"review_{n}.txt"), p(f"plan_{n}.txt"), p(f"metrics_{n}.json")]
    if n > 1:
        allowed.append(p(f"review_{n-1}.txt"))
        if os.path.exists(p(f"codebook_{n-1}.json")):
            allowed.append(p(f"codebook_{n-1}.json"))
        if os.path.exists(p(f"saturation_{n-1}.json")):
            allowed.append(p(f"saturation_{n-1}.json"))
    prompt = build_prompt(tf, n, protocol_text, allowed)

    seq = next_seq(args.run_workspace) if args.run_workspace else None
    if seq is not None:
        log_call(args.run_workspace, seq, "open", n, args.mode)

    verdict_path = p(f"saturation_{n}.json")
    ok, reason = False, "no attempt made"
    for attempt in range(1, args.attempts + 1):
        try:
            run_bailey(prompt, tf, args.provider, args.model, args.timeout)
        except subprocess.TimeoutExpired:
            ok, reason = False, f"attempt {attempt}: timeout"
            continue
        except OSError as e:
            ok, reason = False, f"attempt {attempt}: {e}"
            continue
        ok, reason = validate(verdict_path, n)
        if ok:
            break

    if seq is not None:
        if ok:
            with open(verdict_path, encoding="utf-8") as f:
                j = json.loads(f.read())
            summary = (f"decision={j.get('decision')} confidence={j.get('confidence')} "
                       f"thin={len(j.get('thin_categories') or [])} "
                       f"directive={'yes' if j.get('sampling_directive') else 'no'}")
        else:
            summary = f"failed: {reason}"
        refs = [verdict_path]
        for extra in (p(f"codebook_{n}.json"), p(f"saturation_{n}.txt")):
            if os.path.exists(extra):
                refs.append(extra)
        log_call(args.run_workspace, seq, "ok" if ok else "failed", n, args.mode,
                 summary=summary, output_refs=refs if ok else None)

    if ok:
        with open(verdict_path, encoding="utf-8") as f:
            j = json.loads(f.read())
        print(f"BAILEY mode={args.mode} iteration={n} decision={j['decision']} "
              f"confidence={j.get('confidence')} file={verdict_path}")
        return 0
    print(f"BAILEY mode={args.mode} iteration={n} unavailable: {reason} "
          f"— fall back to legacy inline check", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
