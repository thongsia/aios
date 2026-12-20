# Stuck-run diagnosis

Use when a Kakis run appears stalled: no progress for hours, a gate that appears to still be waiting, or a notification arrived but the pipeline did not move.

**First rule: trust `kakis_state.json` over the reported symptom.** Verify the true phase/gate before diagnosing what was described — a run reported as 'waiting at Gate 1' may already be past it, with the real stall one phase later.

## Evidence, in order (each step is cheap; stop when the answer is in)

1. **State** — `~/.hermes/kakis-runs/<run>/kakis_state.json`: `phase`, `gate`, `gate_waiting`, `gate_timestamp` (UTC), `gate_auto_proceeded`, poller `job_id`. Pins the true position.
2. **Notification log** — `notification.log` in the run workspace: `[AUTO-PROCEED]` / `[GATE BYPASS]` / `[TELEGRAM BYPASS]` lines with UTC timestamps.
3. **Sentinels** — `.gate_decided_<gate>` (per gate; a bare `.gate_decided` is a legacy bug). Present = the poller decided that gate.
4. **Cron job** — `cronjob_manage` list: job state (`scheduled`/`completed`), `repeat` n/m (n/m = exhausted — no further fires), `last_run_at` (local time).
5. **Cron executions** — `~/.hermes/cron/executions.db` (SQLite, table `executions`), rows for the job id: `claimed_at`, `status`, `delivery_outcome` per fire. `suppressed` = the fire produced no output (a no-op poller tick — normal, not a failure); `delivered` = stdout was sent to the job's delivery target. `deliveries.db` holds the delivery rows.
6. **Next-phase artifacts** — e.g. `bob_dispatch.log` / `bob_plan.md` in the run workspace; a fresh `~/.hermes/bob-workspaces/bob_*` directory. Absent even though state names the phase started = the phase never actually executed.
7. **Call trace** — `calls.jsonl`: the last record shows where the pipeline actually stopped (open vs closed records).
8. **Orchestrator session** — `~/.hermes/state.db`, `sessions` table (`started_at`/`timestamp` are epoch seconds — convert to local): which session ran the run and when it last acted. No turns after the gate send = the session never woke.

## Interpretation

- **State advanced, next-phase artifacts absent** — wake gap, two distinct mechanisms: (a) self-cancellation — check `executions.db` for the advance fire: `status: cancelled`, `error: 'job removed while running'`, `delivery_outcome: None` means the advancing tick continued, then removed its own job and cancelled its live execution; (b) tick ended without dispatching — advance fire `completed` normally but no next-phase artifacts. Either way, present the position; resume on the user's instruction.
- **`.resume_pending_<gate>` present, no `kakis-resume-<run_id>-<gate>` job in scheduled/enabled state** — under the two-stage contract the advance happened but no resume was scheduled (tick died between `check` and `cronjob create`, or create failed). Unless `notification.log` carries a recent `[RESUME-GUARD-STOP]` line — that means a resume fired, found in-flight work, restored the marker, and a watchdog retry is pending or exhausted (check poller repeat budget: `repeat=10`). A completed same-name resume job does NOT count as scheduled.
- **`gate_waiting: true` with the poller job repeat-exhausted** — the timeout window closed with no fire after the deadline (6 ticks land ON the 3600 s deadline with zero slack). The gate will not auto-proceed; resume manually or re-schedule a poller.
- **Gate message arrived with no attachment** — check the `gateN_message.txt` on disk: `hermes send` attaches only `MEDIA:<path>` lines in the body; `gate.py` has no attachment path of its own. Judge from the file, not from memory of what was sent.
- **Timestamp mismatches** — state / `notification.log` are UTC; cron records and filesystem mtimes are local (host is UTC+8). Convert before comparing.
- **Advance lag within one tick** — with 10-min polling against a 3600 s timeout, the auto-proceed lands on the first tick strictly after the deadline: 0-10 min late. A run observed between the deadline and that tick looks 'stuck at the gate without auto-proceeding' — but it is not. Confirm with `gate_waiting: false` in state plus an `[AUTO-PROCEED]` line whose timestamp is within one tick after `gate_timestamp + 3600s`.
- **Advance tick still `running` in executions.db** — red flag, not expected progress: under two-stage the advance tick should be fast (check + create resume job + end). A long-lived `running` advance fire means the tick is driving the next phase in-turn, which is the setup for self-cancellation when it removes its own job. Verify from `calls.jsonl` / batch artifacts whether any dispatch actually happened; if the fire later ends `cancelled` with `job removed while running`, that was the cause.

## Boundary

Diagnosis is read-only: do not auto-resume a stuck run, dispatch a phase, or mutate state. Present the verified position with the evidence trail and let the user decide.
