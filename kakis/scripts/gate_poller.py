#!/usr/bin/env python3
"""Gate poller for Kakis workflow — checks for pending gates and auto-proceeds after timeout.

Runs as an agent cron job (no_agent=False) every 10 minutes; the tick runs
`check` and, on auto-proceed, schedules a separate one-shot resume job
(two-stage contract — see kakis SKILL.md Gate 1/2 step 2). The tick never
continues the pipeline in-turn and never removes its own job.

Auto-proceeds a gate if it has been waiting for GATE_TIMEOUT_SECONDS (default 3600).
On decision, writes a per-gate .gate_decided_<gate> sentinel plus a
.resume_pending_<gate> marker (the durable record that a resume is owed)
so subsequent runs exit silently.

Usage:
    python3 gate_poller.py check --workspace /path/to/run
    python3 gate_poller.py scan  (scan all kakis-runs)
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

GATE_TIMEOUT_SECONDS = 3600  # 1 hour
KAKIS_RUNS_DIR = os.path.expanduser("~/.hermes/kakis-runs")
KAKIS_OFFSETS_DIR = os.path.expanduser("~/.hermes/kakis-offsets")


def load_state(workspace: str) -> dict:
    path = os.path.join(workspace, "kakis_state.json")
    with open(path) as f:
        return json.load(f)


def save_state(workspace: str, state: dict) -> None:
    """Atomic write — write to .tmp then rename."""
    path = os.path.join(workspace, "kakis_state.json")
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.rename(tmp, path)


def log_notification(workspace: str, text: str) -> None:
    log_path = os.path.join(workspace, "notification.log")
    ts = datetime.now(timezone.utc).isoformat()
    with open(log_path, "a") as f:
        f.write(f"[{ts}] {text}\n")


def decided_path(workspace: str, gate: str) -> str:
    """Per-gate sentinel. A run has MULTIPLE auto-advancing gates (gate1, gate2):
    a single shared .gate_decided sentinel made the gate2 poller exit silently
    because gate1's sentinel was still present (incident 2026-10-24:
    gate2 never auto-proceeded, gate waited 4h until manual reply)."""
    return os.path.join(workspace, f".gate_decided_{gate}")


def resume_pending_path(workspace: str, gate: str) -> str:
    """Resume-debt marker written alongside the per-gate sentinel. The
    resume job claims it by atomic rename; a marker with no resume job in
    scheduled/enabled state means the advance happened but no resume was
    scheduled (see kakis/references/stuck-run-diagnosis.md)."""
    return os.path.join(workspace, f".resume_pending_{gate}")


def write_atomic(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.rename(tmp, path)


def auto_proceed(workspace: str, state: dict) -> None:
    """Auto-proceed the current gate: update state, write sentinel +
    resume-debt marker, log. Dispatches nothing — continuation is a
    separate one-shot resume job scheduled by the poller tick."""
    gate_label = state.get("gate", "unknown")
    ts = datetime.now(timezone.utc).isoformat()

    log_notification(workspace,
        f"[AUTO-PROCEED] Gate '{gate_label}' auto-proceeded after {GATE_TIMEOUT_SECONDS}s timeout at {ts} UTC. "
        f"Gate was set at {state.get('gate_timestamp', 'unknown')}.")

    # Update state: clear gate_waiting, advance phase
    state["gate_waiting"] = False
    state["gate_auto_proceeded"] = True

    # Advance phase based on current gate
    if state.get("gate") == "gate1":
        state["phase"] = "bob"
    elif state.get("gate") == "gate2":
        state["phase"] = "execute"

    save_state(workspace, state)

    # Write per-gate sentinel so cron stops polling this gate, plus the
    # resume-debt marker the tick's resume job claims (see SKILL.md).
    write_atomic(decided_path(workspace, gate_label), f"auto_proceed at {ts}\n")
    write_atomic(resume_pending_path(workspace, gate_label),
                 f"auto_proceed at {ts}\nphase={state['phase']}\n")

    print(f"AUTO-PROCEED: {workspace} gate={gate_label} -> phase={state['phase']}")


def check_gate(workspace: str) -> bool:
    """Check a single run workspace. Returns True if action was taken."""
    state = load_state(workspace)

    # Only act if gate is waiting
    if not state.get("gate_waiting"):
        return False

    # If THIS gate is already decided, skip (per-gate sentinel)
    if os.path.exists(decided_path(workspace, state.get("gate", "unknown"))):
        return False

    gate_ts = state.get("gate_timestamp")
    if not gate_ts:
        return False

    # Parse timestamp
    try:
        if isinstance(gate_ts, (int, float)):
            elapsed = time.time() - gate_ts
        else:
            # ISO string
            if gate_ts.endswith("Z"):
                gate_ts = gate_ts[:-1] + "+00:00"
            ts = datetime.fromisoformat(gate_ts)
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            elapsed = (datetime.now(timezone.utc) - ts).total_seconds()
    except (ValueError, TypeError):
        return False

    if elapsed >= GATE_TIMEOUT_SECONDS:
        auto_proceed(workspace, state)
        return True

    return False


def scan_all() -> int:
    """Scan all kakis run workspaces. Returns count of auto-proceeds."""
    if not os.path.isdir(KAKIS_RUNS_DIR):
        return 0

    count = 0
    for entry in sorted(os.listdir(KAKIS_RUNS_DIR)):
        ws = os.path.join(KAKIS_RUNS_DIR, entry)
        if os.path.isdir(ws) and os.path.exists(os.path.join(ws, "kakis_state.json")):
            if check_gate(ws):
                count += 1
    return count


def main():
    parser = argparse.ArgumentParser(description="Kakis gate poller")
    sub = parser.add_subparsers(dest="cmd")

    scan_p = sub.add_parser("scan", help="Scan all kakis runs for expiring gates")
    single_p = sub.add_parser("check", help="Check a single workspace")
    single_p.add_argument("--workspace", required=True)

    args = parser.parse_args()

    if args.cmd == "scan" or args.cmd is None:
        count = scan_all()
        sys.exit(0)  # Always exit 0 — silence on no-op

    elif args.cmd == "check":
        if check_gate(args.workspace):
            sys.exit(0)
        sys.exit(0)  # Silent on no-op


if __name__ == "__main__":
    main()
