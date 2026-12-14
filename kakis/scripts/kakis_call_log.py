#!/usr/bin/env python3
"""Canonical appender for <run_workspace>/calls.jsonl.

Usage:
  kakis_call_log.py --workspace <run_ws> --seq 3 --module dory_planner --status open
  kakis_call_log.py --workspace <run_ws> --seq 3 --module dory_planner \
      --status ok --goal "<delegation goal>" --summary "<result>" \
      --input-ref dory/prompt_2.txt --output-ref dory/plan_2.txt

Appends exactly ONE single-encoded JSON line (a bare object — never a JSON
string). Use this for every calls.jsonl append: hand-rolled shell quoting
(echo of an already-encoded string) double-encodes the line, and the exporter
then has to recover or skip it. The helper validates module/status against
the contract enums, truncates --goal/--summary to the contract caps
(200/300 chars), and timestamps with the local wall clock.

Exit codes: 0 appended; 2 bad arguments (unknown module/status, bad seq);
3 I/O error.
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

MODULES = {
    "igor", "dory_planner", "dory_reviewer", "dory_saturation",
    "bob_harness", "bob_synth", "compress", "execution_batch",
    "gate_poller", "other",
}
# ok/failed/timeout: call outcome. partial: bob_harness calls record the
# normalizer's per-harness status verbatim (output produced but degraded,
# e.g. 0 parsed steps). open: the unclosed on-dispatch record — the closed
# record with the same seq+module replaces it, and an 'open' surviving to
# export marks a run that died mid-call.
STATUSES = {"ok", "partial", "failed", "timeout", "open"}
GOAL_CAP = 200
SUMMARY_CAP = 300


def main(argv):
    ap = argparse.ArgumentParser(description="Append one calls.jsonl record.")
    ap.add_argument("--workspace", required=True, help="run workspace dir")
    ap.add_argument("--seq", required=True, type=int, help="per-run monotonic call seq")
    ap.add_argument("--module", required=True, help="one of: " + "|".join(sorted(MODULES)))
    ap.add_argument("--status", required=True, help="one of: " + "|".join(sorted(STATUSES)))
    ap.add_argument("--variant", default=None, help="harness name or batch label (null)")
    ap.add_argument("--iteration", default=None, type=int, help="Dory iteration number")
    ap.add_argument("--ts", default=None, help="ISO8601 start ts (default: now, local offset)")
    ap.add_argument("--ended-ts", dest="ended_ts", default=None, help="ISO8601 end ts (null while open)")
    ap.add_argument("--goal", default=None, help="delegation goal (truncated to 200 chars)")
    ap.add_argument("--summary", default=None, help="result summary (truncated to 300 chars)")
    ap.add_argument("--input-ref", dest="input_refs", action="append", default=[], metavar="PATH")
    ap.add_argument("--output-ref", dest="output_refs", action="append", default=[], metavar="PATH")
    ap.add_argument("--notes", default=None)
    args = ap.parse_args(argv)

    if args.module not in MODULES:
        print(f"ERROR: unknown module {args.module!r} (valid: {sorted(MODULES)})", file=sys.stderr)
        return 2
    if args.status not in STATUSES:
        print(f"ERROR: unknown status {args.status!r} (valid: {sorted(STATUSES)})", file=sys.stderr)
        return 2
    if args.seq < 1:
        print(f"ERROR: seq must be >= 1, got {args.seq}", file=sys.stderr)
        return 2

    ws = Path(args.workspace).expanduser()
    rec = {
        "seq": args.seq,
        "ts": args.ts or datetime.now().astimezone().isoformat(),
        "module": args.module,
        "variant": args.variant,
        "iteration": args.iteration,
        "goal_head": args.goal[:GOAL_CAP] if args.goal else None,
        "input_refs": args.input_refs or [],
        "status": args.status,
        "ended_ts": args.ended_ts,
        "result_summary_head": args.summary[:SUMMARY_CAP] if args.summary else None,
        "output_refs": args.output_refs or [],
    }
    if args.notes:
        rec["notes"] = args.notes

    line = json.dumps(rec, ensure_ascii=False)
    try:
        p = ws / "calls.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
    except OSError as e:
        print(f"ERROR: cannot append to {ws / 'calls.jsonl'}: {e}", file=sys.stderr)
        return 3
    print(f"appended seq={args.seq} {args.module} status={args.status} -> {ws / 'calls.jsonl'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
