---
name: Kakis
description: "Research→Dory→Bob→execute orchestration with Telegram gates."
version: 0.8.3
author: Hermes Agent
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [planning, multi-agent, delegation, orchestration, workflow]
    related_skills: [Igor, Dory, Bob]
---

# Kakis Workflow Skill

Chains four phases — feasibility research, iterative planning, best-of-breed synthesis, and step-by-step execution — separated by three Telegram decision gates where the user approves or aborts. Resumes on interruption. Gates 1 and 2 auto-proceed after 1 hour of silence; Gate 0 (feasibility) has no timeout and waits indefinitely for an explicit proceed/abort.

## When to Use

- The user provides a goal that benefits from multi-stage refinement: first assess feasibility (research agent), then plan iteratively (Dory), then synthesize across AI agents (Bob), then execute step by step.
- The user wants a quick feasibility verdict (blockers, dependencies, go/no-go risk) before committing to full planning.
- The user wants human-in-the-loop approval gates via Telegram before each major phase transition.
- The task is complex enough that a single-pass plan would be insufficient.

Don't use for:
- Simple tasks where one planning pass suffices — use `delegate_task` directly.
- When the user wants immediate execution without gates — follow the plan skill instead.

## Prerequisites

- Igor skill installed and functional (`skill_view(name='Igor')`).
- Dory skill installed and functional (`skill_view(name='Dory')`).
- Bob skill installed at `~/.hermes/skills/aios/bob/` with at least one working harness (`skill_view(name='Bob')`).
- Telegram configured in `~/.hermes/.env` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_HOME_CHANNEL`).
- `hermes send --to telegram` delivers messages (exit code 0).
- OpenSearch memory mirror (best-effort, never a prerequisite): the cluster (base URL from `AIOS_OPENSEARCH` in the process env or `~/.hermes/.env` — no built-in default; if unset, the export no-ops) reachable so `kakis_export.py` can mirror run artifacts for other agents. The pipeline must never depend on it — see Memory export.

## Memory export (best-effort — never blocks the pipeline)

A copy of every run artifact, plus the sub-module call trace, is mirrored into OpenSearch on a private-network cluster (aliases `kakis_runs`, `kakis_artifacts`, `kakis_calls`) so other agents can use pipeline history as long-term memory. The schema and query recipes are self-described in the `kakis_meta` index (see the `kakis_memory` skill for the access protocol). Two mechanisms:

1. **`calls.jsonl`** — for EVERY `delegate_task` dispatch and Bob harness run, append one JSON line to `<run_workspace>/calls.jsonl` **via the canonical appender** — never hand-roll the JSON in shell (quoting mistakes double-encode the line into a JSON string, and the exporter must then recover or skip it):
   ```
   python3 ~/.hermes/skills/aios/kakis/scripts/kakis_call_log.py \
       --workspace <run_workspace> --seq 3 --module dory_planner --status open
   # on the delegation's result return (same seq+module):
   python3 ~/.hermes/skills/aios/kakis/scripts/kakis_call_log.py \
       --workspace <run_workspace> --seq 3 --module dory_planner --status ok \
       --goal "<delegation goal>" --summary "<result>" \
       --input-ref dory/prompt_2.txt --output-ref dory/plan_2.txt
   ```
   The helper validates module/status, truncates goal/summary to the contract caps (200/300 chars), and appends exactly one single-encoded line:
   ```json
   {"seq": 3, "ts": "<ISO8601>", "module": "<module enum>", "variant": "<harness|batch label|null>", "iteration": 2, "goal_head": "<first 200 chars of the delegation goal>", "input_refs": ["dory/prompt_2.txt"], "status": "<status enum, see below>", "ended_ts": "<ISO8601, null while open>", "result_summary_head": "<first 300 chars of the result>", "output_refs": ["dory/plan_2.txt"]}
   ```
   `seq` is per-run monotonic. On the delegation's result return, append a CLOSED record with the same `seq`+`module` (status/ended_ts/summary/output_refs filled in) — the exporter keeps the latest record per (seq, module). Status values: `open` while the record is unclosed; on return `ok`, `failed`, `timeout` — and `bob_harness` calls record the normalizer's per-harness status verbatim (`ok|partial|failed`; `partial` = output produced but degraded, e.g. 0 parsed steps). A run that dies mid-call leaves its latest record `open` — that is the stuck-run signal (see `references/stuck-run-diagnosis.md`). A failed append is logged to `notification.log`; never block the pipeline on it.
2. **`kakis_export.py`** — after every `kakis_state.json` phase update (end of Phase 0.5, Phase 1, Phase 2, Phase 3) and once more after the Phase 4 notification, run:
   ```
   python3 ~/.hermes/skills/aios/kakis/scripts/kakis_export.py <run_workspace>
   ```
   Non-zero exit → append the error to `notification.log` and continue. The pipeline NEVER aborts on export failure (local files stay canonical; re-export is idempotent). The cluster base URL comes from `AIOS_OPENSEARCH` (process env or `~/.hermes/.env`) or the `--opensearch` flag; with neither set, the script exits 4 with a clear not-configured message and the run is simply not mirrored. On a machine that cannot reach the cluster the export simply no-ops — runs there work normally but are not mirrored unless they can reach it.

## Procedure

Follow these phases in order. The orchestrator agent is the one running this skill.

### Phase 0 — Resume Check

1. Scan `~/.hermes/kakis-runs/` for `kakis_state.json` files where `phase` is not `completed` or `aborted`. Earlier sessions may have written non-canonical phase values (e.g. `done` as an alias for `completed`) — before offering a run as resumable, check the substance: if `completed_steps` covers all planned steps and final verification/notification is recorded, treat the run as complete and do not present it as a resume candidate.
2. If exactly one incomplete run exists, present its run_id, goal, and current phase to the user and ask whether to resume.
3. If multiple exist, list them and ask the user to pick one.
4. If none exist, proceed with a fresh run.
5. On resume, skip already-completed steps (check `completed_steps` in the state file).
6. **Gate reply handling**: If `gate_waiting: true` in state, the user's current message IS the gate reply. Strip any `/kakis` prefix (e.g., "/kakis proceed" → "proceed"), then classify:
   - Load `gate.py` (or use inline keyword matching with the APPROVE/REJECT sets below).
   - If `proceed`: set `gate_waiting: false`, advance to the next phase (gate0 → dory, gate1 → bob, gate2 → execute). If the reply carries an appended instruction after the keyword (e.g. "proceed, focus on X"), record it in state (e.g. `gate_N_scope`) and fold it into the next phase's subagent contexts — gate replies are where this user steers scope; a bare keyword match that drops the note loses the steer.
   - If the reply is neither an approve nor reject keyword but carries concrete instructions to redo or change the next phase ("Redo <module> with the following instructions: …"), classify it as `modify`, not `unrecognized`: close the gate and advance to the targeted phase with the instructions applied — do NOT bounce back through Dory unless the user says so. Before folding instructions in, re-derive every number or endpoint fact they state against the run workspace's cached sources — user-supplied figures are leads, not ground truth (verify-and-log claim-vs-observed side by side, and re-probe any endpoint they cite before encoding its path form); then write a PRIORITY ADDENDUM file whose header declares it OVERRIDES any conflicting base-spec text, prepend it to the converged prompt for the next phase (e.g. Bob), and record the addendum path plus verbatim reply in state.
   - If `abort`: set phase `aborted`, notify the user, and stop.
   - If `unrecognized`: send "I did not understand '...'. Reply with '/kakis proceed' to continue or '/kakis stop' to abort." and stop again (leaving `gate_waiting: true`).
   - If the reply challenges a fact, asks a question, or steers scope rather than deciding (e.g. objects to a number or date in the gate message): do NOT route it through `unrecognized`. Verify each challenged claim against the primary sources in the run workspace — the actually downloaded files, the researcher's live transcript, the system clock — and respond with verbatim evidence (quoted strings, IDs/URLs, timestamps), not re-assertions; if the challenge is really a scope steer, offer the re-scoped option explicitly and record it in state if accepted. A reply may also arrive before the gate message is even sent (webui users watch the live session) — classify it as if the gate had been presented. Re-present the gate line and leave `gate_waiting: true`.

   APPROVE keywords: proceed, yes, go, continue, ok, okay, sure, do it, agree, approve, forward, next, yep, yea, yup
   REJECT keywords: stop, no, abort, cancel, halt, skip, nah, decline, reject, dont, don't, later, not now, pass

**Completion:** User has chosen a run path (fresh or resume) and `kakis_state.json` is loaded.

### Phase 0.5 — Feasibility Research (Gate 0)

Before invoking Dory, quickly assess whether the goal is feasible. Research ONLY: no planning, no code, no execution. This phase delegates to the **Igor** skill (orchestrated mode). Unlike Gates 1 and 2, this gate has NO timeout and NO auto-proceed — it waits indefinitely for the user's explicit proceed/abort.

1. Derive a task slug from the goal (lowercase, hyphens, max 40 chars). Create the run workspace `~/.hermes/kakis-runs/<slug>_<timestamp>/` and initialize `kakis_state.json` with `phase: "research"`, empty `completed_steps`, and the original goal. If the goal depends on a file the user supplied (Telegram/CLI upload), copy it into the run workspace (e.g. `data/`) before dispatching the researcher and record the new path in `kakis_state.json` — the upload cache is pruned, and the researcher and execution batches cannot read the original upload path.
1b. **Scope-expansion runs inherit artifacts, not prose.** When the goal expands or supersedes a COMPLETED prior run, copy the prior run's machine-readable inputs — decision/scoping tables, raw source captures, snapshots the results rest on — into the new run workspace (e.g. `data/prior/`) BEFORE dispatching Igor, and put the prior run workspace, deliverables root, repo HEAD (re-verified == origin), and gh/access status in state (`prior_run`). Feed Igor a pre-verified-facts block derived from re-deriving the prior run's headline numbers from those raw files — never from prior-state prose alone: join/filter notes that omit the population they were computed over ("in-window" without naming roster vs corpus) read as contradictions a run later and burn a Gate-0 verification cycle resolving wording. Quantify what the expansion ADDS from the caches (new-scope rows joinable in KEV/PoC indexes, per-CVE records missing from the cache with exact fetch counts) so the gate message states the value, not just the cost.
2. **Invoke Igor in orchestrated mode**: load the Igor skill (`skill_view(name='Igor')`) and run its workflow, passing the run workspace path as Igor's `<workspace>`. Igor delegates the research subagent and writes `feasibility.md` into the run workspace, returning a GO / RISKY / NO-GO verdict and the report path. Igor does NOT send a Telegram message in orchestrated mode — Kakis owns the gate below. (The research prompt template, strict rules, and the researcher's recursion guard all live in the Igor skill, not here.)
3. Confirm `feasibility.md` exists in the run workspace with a valid `=== FEASIBILITY: <GO|RISKY|NO-GO> ===` verdict line (Igor verifies this; re-check before the gate). Spot-check a few of the report's cited code locations (file names, function names, line anchors) against the real repo before the gate — research facts drift (phantom directories, wrong function names, stale line numbers), and unverified facts get inherited by Dory and Bob, forcing re-anchoring hours later in execution. When the report cites live data sources, spot-check the cited figures with the access path the researcher actually used — grep the researcher's live transcript (path in the delegation result) for the fetch commands that actually returned 200 before probing anything yourself; the prior pipeline's fetch scripts are the fallback. If the transcript exposes no raw URLs, don't re-grep — go straight to re-deriving with one probe per syntax variant (literal-quoting variants are the usual culprit on OData/REST filters) and independently recompute the researcher's headline figures. A guessed URL pattern that 404s is a wrong path, not proof the source is dead, and re-deriving a working path costs a turn; record the verified access path in `kakis_state.json` so execution batches reuse it instead of re-deriving. Preserve the cited source documents: the researcher typically downloads papers, annexes, and data PDFs into /tmp and cites those paths in the report, and /tmp is pruned — before sending the gate, copy every document the report references into the run workspace (e.g. `docs/`) so Dory/Bob/execution can reuse them without re-fetching.
4. Write the gate message (verdict, key unknowns, top risks) to `<run_workspace>/gate0_message.txt`, appending the reply line below — never build a multi-line gate message as an inline shell string. Send it via `gate.py gate` (same as Gate 1) with `--message "$(cat <run_workspace>/gate0_message.txt)"` and confirm the command prints `sent` (a `bypass` means the send failed — fix and resend before waiting):
   ```
   Reply with '/kakis proceed' to continue or '/kakis stop' to abort.
   ```
5. Update `kakis_state.json`: set `phase: "gate0"`, `gate: "gate0"`, `gate_waiting: true`. Run the memory export (Memory export section).
6. **No cron poller, no timeout**: do NOT schedule a `gate_poller.py` job for Gate 0. The gate waits indefinitely.
7. The agent STOPS. On reply (handled by Phase 0):
   - `proceed`: set `gate_waiting: false`, `phase: "dory"`, continue to Phase 1.
   - `abort`: set phase `aborted`, notify the user, and stop.
8. If the research subagent fails: record `research_failure_cause` in state, notify the user that feasibility research failed, and ask whether to proceed without the report or abort — same gate, no timeout. If proceeding, continue to Phase 1 without `feasibility.md`.

**Completion:** Gate 0 decision recorded; pipeline proceeds to Dory or aborts.

### Phase 1 — Dory Planning

1. Verify the run workspace exists (created in Phase 0.5). If it is missing (should only happen on a manual resume), derive the slug and create it.
2. Set `kakis_state.json` phase to `"dory"` (workspace and state were initialized in Phase 0.5).
3. Create a Dory sub-workspace: `~/workspace/kakis_<timestamp>/` — this directory is the Dory task folder for the run: pass it to Dory as the task folder (Dory's own slug derivation is overridden when an orchestrator supplies one — see its Initialization step).
4. Run the full Dory iterative planning loop on the user's goal statement. Follow the Dory skill exactly, with the step-3 sub-workspace as the task folder — delegate subplanner and subreviewer, check saturation, iterate until convergence. In sessions where `delegate_task` results re-enter as async messages, run one dispatch per turn (planner → end turn → reviewer → end turn → saturation check → next planner). Persist `current_prompt` to the Dory workspace as `prompt_0.txt` at loop start, and treat the on-disk `prompt_N.txt`/`review_N.txt` files as the sole source of truth between turns — they survive context compaction, and their full text must be inlined into each delegation context (see the inlined-text pitfall). Record each dispatch in `calls.jsonl` (module `dory_planner` for the subplanner, `dory_reviewer` for the subreviewer — see Memory export). Bailey's `dory_saturation` record is appended automatically by `bailey_dispatch.py` — never hand-log it; its `saturation_*/codebook_*/metrics_*` artifacts are mirrored by `kakis_export.py` from the Dory workspace. Record `saturation_mode` in `kakis_state.json` (default `shadow`; set `binding` only on the user's explicit instruction).
5. **Specification-level output**: Dory's subplanner must stay at SPECIFICATION level — architecture, requirements, and edge cases only. Do NOT let it write implementation code, CLI invocations, JSON schemas, or API signatures. Add this to the subplanner context:
   ```
   CRITICAL: Stay at SPECIFICATION level. Do NOT write implementation code,
   CLI invocations, JSON schemas, API signatures, or file layout diagrams.
   Describe WHAT is needed, not HOW to build it.
   ```
   For data-analysis goals, also pass VERIFIED source-data facts into the subplanner context (resource ids, actual date windows, when each series/label/value first appears, what each category truly means) and instruct it to confirm them against the data rather than assume the prompt's stated values — see the "Data-analysis runs carry extra discipline" pitfall (load `kakis/references/data-analysis-runs.md`). For code-fix goals, pass the analogous VERIFIED codebase facts — the exact rules, functions, and markup the plan will touch (with line anchors), the existing idioms to reuse, and the repo's test infrastructure — and instruct the subplanner to re-verify each against the working tree before planning (line numbers are hints and may have drifted). For goal types with strong domain constraints (e.g. mobile web on real devices), if a domain skill for that domain exists, load it and fold its workflow into the subplanner context so the plan is shaped by the domain constraints from the start.
6. After Dory saturate, discover its output artifacts by scanning the Dory workspace for the latest `plan_*.txt`, `prompt_*.txt`, and `review_*.txt` (sort filenames to find the highest N). Copy them to the Kakis run workspace as `final_prompt.txt`, `final_plan.txt`, `final_review.txt`.
7. **Preemptive compression**: Read all Dory artifacts (`final_plan.txt`, `final_prompt.txt`, `final_review.txt`, and any prior `review_*.txt` that are still in the workspace). Delegate a subagent to compress them into `dory_brief.md` — a single, compact summary (max 60 lines) containing only: the goal statement, the final refined prompt, the key architectural decisions, and unresolved edge cases from the last review. The subagent should discard iteration history, repeated findings, and operational details.
8. Update `kakis_state.json`: set `phase: "gate1"`, record the Dory sub-workspace path as `dory_workspace`, plus Dory artifact paths and iteration count (the memory exporter resolves `dory/` artifacts from `dory_workspace` — omit it and they silently drop out of the mirror); run the memory export (Memory export section). Kakis owns the user-facing delivery: suppress Dory's standalone completion Telegram — Gate 1's message is the notification, and a double-send confuses the user (same rule as Igor's orchestrated mode).
9. If Dory fails: set `dory_failure_cause` in state, send failure notification (Phase 4), set `phase: "aborted"`, and stop.

**Completion:** `dory_brief.md` exists in the run workspace and `kakis_state.json` phase is `gate1`.

### Gate 1 — Dory to Bob

The gate sends a Telegram message and then the agent STOPS. The Hermes gateway
delivers the user's reply back to the agent's session — no polling or cron needed.

1. **Pre-emptive session compaction**: Before sending the gate message, compress the session context to free space for the execution phase. Run it as a BACKGROUND terminal call — `terminal(command='hermes chat -q /compress --resume <SESSION_ID> --oneshot -Q', background=true, notify=false)` — where `<SESSION_ID>` is the current session ID (check via `terminal(command='echo $HERMES_SESSION_ID')` or from the state DB). This runs a fresh Hermes instance that compresses the session's conversation history, keeping only the essential summary. Background (not foreground) because the one-shot can outlast the foreground timeout and the gate send must never wait on it. If this fails, proceed without compaction — it is never a blocker. If the user explicitly asks for compression (e.g. `/compress`) while the gate is pending, first check whether the step-1 background compression is already running (poll the background process) and report its status or wait for it — never launch a second concurrent compression of the same session; two simultaneous compressions of one session race on the same history.
2. **Schedule gate poller for auto-proceed**: Register an AGENT cron job (NOT a `no_agent` script) that checks the gate every 10 minutes and continues the pipeline when the poller auto-proceeds — a `no_agent` poller mutates state but never wakes the orchestrator, so the run stalls in the advanced phase until the user happens to reply:
   ```
   cronjob(action='create', name='kakis-gate1-<run_id>', schedule='10m',
     no_agent=False, skills=['Kakis'], deliver='telegram', repeat=7,
     prompt='Kakis gate auto-proceed check for run <run_id> (goal: <goal>): run '
            'python3 ~/.hermes/skills/aios/kakis/scripts/gate_poller.py check --workspace <run_workspace>. '
            'If it auto-proceeded, read kakis_state.json and continue from the current phase per the Kakis skill. '
            'Otherwise report the gate is still waiting (elapsed so far).')
   ```
   Each tick is a short agent turn: it runs the check and ends; `gate_poller.py check` does the advance itself (state flip + per-gate sentinel + notification.log) when elapsed ≥ 3600s, and the tick that lands strictly after the deadline then continues the pipeline in its own turn (its execution record stays `running` while that turn drives the next phase — expected, not a hang). If you use the `no_agent=True` script form instead, pair it with origin delivery to the orchestrator session or nothing wakes the pipeline; its cron `script` field is resolved as a FILE PATH under `~/.hermes/scripts/` — an inline command like `python3 .../gate_poller.py --workspace ...` is rejected (the whole string is treated as a filename). Create a per-run wrapper in `~/.hermes/scripts/` instead:
   ```python
   #!/usr/bin/env python3
   import os, sys
   sys.argv = ["gate_poller.py", "check", "--workspace", "<run_workspace>"]
   exec(open(os.path.expanduser("~/.hermes/skills/aios/kakis/scripts/gate_poller.py")).read())
   ```
   `open()` does NOT expand `~` — without `expanduser` (or an absolute path) the wrapper dies with FileNotFoundError on the very first tick. Note `gate_poller.py` takes a `check` subcommand with `--workspace` (top-level `--workspace` is not a valid CLI form), and it advances the phase based on the state's `gate` field (`gate1` → `bob`, `gate2` → `execute`) — so state must carry both `"gate"` and `"gate_waiting"` (plus `gate_timestamp` written by `gate.py`), not just `phase`.
   Use `repeat=7` or more: the first tick lands ~10 min after creation, so tick 6 lands right ON the 3600 s deadline with zero slack — with `repeat=6` the job can expire with the gate still waiting and no poller left. `deliver='telegram'` keeps the user informed at every tick.
3. Compose a Telegram message from `dory_brief.md`: iteration count, key findings, refined prompt. If the Dory workspace's final `saturation_<N>.json` carries `suggest_self_improve: true`, append a **"Bailey advisory"** line with the flag and the memo's `self_improve_rationale` verbatim — it is advisory input for the user's decision; the pipeline never self-triggers Dory's Self-Improvement Loop below N=10. Attach the artifacts for real: `gate.py gate` sends the message text verbatim via `hermes send`, which resolves `MEDIA:<path>` lines in the body as attachments — so append `MEDIA:<run_workspace>/final_prompt.txt` and `MEDIA:<run_workspace>/final_plan.txt` as the final lines of `gate1_message.txt` BEFORE sending. Never write 'attached as X' in the message text unless the message file carries the matching MEDIA: directive (incident 2026-11-20: the gate1 text claimed 'final plan/prompt/review attached as final_plan.txt etc.' but the file had no MEDIA: lines and `gate.py` has no attachment path — the user received text only). Append:
   ```
   Reply with '/kakis proceed' to continue or '/kakis stop' to abort.
   ```
   The `/kakis` prefix is required — it loads the skill in the new session so Phase 0
   finds `gate_waiting: true` in state and classifies the reply.
4. Send the gate message (this records `gate_timestamp` for the poller). Keep the message in a file (e.g. `<run_workspace>/gate1_message.txt`) and pass it via command substitution — never as an inline single-quoted shell string:
   ```
   python3 ~/.hermes/skills/aios/kakis/scripts/gate.py gate \
     --message "$(cat <run_workspace>/gate1_message.txt)" --workspace <run_workspace>
   ```
   Confirm the output is `sent`; on `bypass` the send failed — fix and resend before setting `gate_waiting`.
5. Update `kakis_state.json`: set `gate: "gate1"` and `gate_waiting: true` (do NOT skip the `gate` field — the poller advances on it; `gate.py` already recorded `gate_timestamp`).
6. The agent STOPS. When the user replies on Telegram, the Hermes gateway
   delivers the reply to this session. The agent resumes from Phase 0:
   - Classify the reply using `classify_reply()` (or inline keyword check).
   - If `proceed`: set `gate_waiting: false`, remove the cron poller by its job id (`cronjob(action='remove', job_id=<id recorded in state at create time>)` — the tool takes no `name` for remove), proceed to Phase 2. If the reply postdates the poller's auto-proceed, the job is already gone and the phase already advanced — treat the reply as a redundant confirmation; see the "Gate reply may postdate auto-proceed" pitfall.
   - If `abort`: set phase `aborted`, remove the cron poller, notify the user, and stop.
   - If `unrecognized`: send "I did not understand '...'. Reply with proceed or stop." and stop again.

**Completion:** Gate decision recorded; pipeline proceeds or aborts.

### Phase 2 — Bob Synthesis

1. Invoke Bob's dispatch CLI with Dory's refined prompt. Run it as a tracked background process with output logged to the run workspace, and pass an explicit `--timeout` at or above Bob's per-harness default (1800s, documented in the Bob skill) for long or complex prompts — values below it let every harness time out on a complex prompt, leaving Bob with no usable output:
   ```
   terminal(command='cd <run_workspace> && python3 ~/.hermes/skills/aios/bob/scripts/bob_dispatch.py --prompt "$(cat final_prompt.txt)" --timeout 1800 > bob_dispatch.log 2>&1', background=true, notify=true)
   ```
2. On completion, parse the workspace path (a line starting with `[bob] Workspace:`) from the log. Record one `calls.jsonl` line per harness (`module: bob_harness`, `variant: <harness>`) plus one `bob_synth` line (Memory export section).
3. Copy Bob's `plan.md` and `results.json` from its workspace into the Kakis run workspace as `bob_plan.md` and `bob_results.json`.
4. **Preemptive compression**: Read `bob_plan.md`, `bob_results.json`, and the Dory brief (`dory_brief.md`). Delegate a subagent to compress them into `bob_brief.md` — a single, compact summary (max 80 lines) containing: the best harness and its score, the synthesized plan's steps (condensed to one line each), any augmentation notes about what was merged from non-basis harnesses, and key risks or trade-offs. Discard per-harness raw output, full evaluation JSON, and duplicated plan text.
5. Update `kakis_state.json`: set `phase: "gate2"`, record the Bob sub-workspace path as `bob_workspace` (the memory exporter resolves `bob/` artifacts from it; it falls back to parsing `bob_dispatch.log` if absent), Bob's harness count, best harness, and score. Take the best harness and score from the `[bob] Best plan: <name> (auto-score: X.XX)` line in the dispatch log — `results.json` carries per-harness detail under `normalized` — a LIST of per-harness dicts keyed by each entry's `harness` field, not a dict (each entry: `status`, `plan_sections.steps`); the dispatch log's per-harness 'OK' lines only mean the CLI exited cleanly — usability is the entry's `status` ('ok' vs 'partial') — and its `scores`/`evaluation` arrays can be EMPTY even on a successful synthesis (per-harness eval failures are tolerated by Bob's synthesizer), so don't source the verdict from them. State field type matters for the mirror: `bob_harnesses` must be a bare INTEGER (the exporter maps it onto the integer field `bob_harness_count`) — a descriptive string there makes the export fail with a mapper_parsing_exception; keep per-harness detail in a separate key (e.g. `bob_harness_detail`). A non-zero export exit is often such a state-schema violation rather than a cluster failure — fix the field and re-export (idempotent). Run the memory export (Memory export section).
6. If Bob fails with no usable output: notify the user, set `phase: "aborted"`, and stop.
7. If Bob has ≥1 harness output but fewer than 2: the synthesized plan is still produced (Bob handles single-harness mode), proceed with a warning notification.

**Completion:** `bob_brief.md` exists in the run workspace and `kakis_state.json` phase is `gate2`.

### Gate 2 — Bob to Execute

Same pattern as Gate 1 (same wrapper-script recipe, `check` subcommand, `gate` field in state):
1. **Pre-emptive session compaction**: Same as Gate 1 — compress session context before waiting.
2. **Schedule gate poller for auto-proceed**: Same recipe as Gate 1 step 2 — an agent job (NOT a `no_agent` script) with `repeat=7`; the prompt runs `gate_poller.py check --workspace <run_workspace>` and, on auto-proceed, continues from the advanced phase:
   ```
   cronjob(action='create', name='kakis-gate2-<run_id>', schedule='10m',
     no_agent=False, skills=['Kakis'], deliver='telegram', repeat=7,
     prompt='Kakis gate auto-proceed check for run <run_id> (goal: <goal>): run '
            'python3 ~/.hermes/skills/aios/kakis/scripts/gate_poller.py check --workspace <run_workspace>. '
            'If it auto-proceeded, read kakis_state.json and continue from the current phase per the Kakis skill. '
            'Otherwise report the gate is still waiting (elapsed so far).')
   ```
3. Compose a Telegram message from `bob_brief.md`: harnesses used, best harness, score, plan step count. Attach the plan the same way as Gate 1 — append `MEDIA:<run_workspace>/bob_plan.md` as a final line of the message file before sending: the user approves the synthesized plan at this gate, so the plan itself must arrive with the brief, and the no-false-attachment-claims rule applies equally. Append:
   ```
   Reply with '/kakis proceed' to continue or '/kakis stop' to abort.
   ```
4. Send the gate message (same command as Gate 1).
5. Update `kakis_state.json`: set `gate: "gate2"` and `gate_waiting: true` (do NOT skip the `gate` field — the poller advances on it; `gate.py` already recorded `gate_timestamp`).
6. Agent STOPS. When the user replies, Hermes delivers it to the session. Phase 0 classifies the reply:
   - **Reply may precede the gate send:** Bob's dispatch CLI sends its own Telegram notification (plan attached) on success, so the user can reply to *that* before Kakis's gate message goes out. If the reply arrives while the gate message is still being composed or unsent and classifies as `proceed`: treat it as a valid gate decision — record in state that the gate message was not sent, remove the poller, and advance. Do NOT send a redundant gate message asking for a decision that was already made.
   - If `proceed`: set `gate_waiting: false`, remove cron poller by its job id (`cronjob(action='remove', job_id=<id recorded in state at create time>)`), advance to Phase 3. If the reply postdates auto-proceed, the job is gone and the phase already advanced — treat the reply as a redundant confirmation; see the "Gate reply may postdate auto-proceed" pitfall.
   - If `abort`: set phase `aborted`, remove cron poller, notify, and stop.

**Completion:** Gate decision recorded; pipeline proceeds or aborts.

### Phase 3 — Execute

1. Parse `bob_plan.md` into numbered steps (look for headings like `### 1. Title` or ordered lists `1.`, `2.`).
2. If no numbered headings exist, delegate a subagent to segment the plan into logical numbered steps. If segmentation produces fewer than 2 steps, abort with notification.
3. **Batch tightly-coupled steps into one subagent when they share data and a machine-readable handoff** (e.g. discovery+download; all parsing/extraction/detection; output-generation+verification). Each unit must be self-contained: it reads the previous unit's JSON/CSV artifact from the run workspace as its single source of truth and writes the next one — this keeps per-subagent context small, survives timeouts, and makes resume work at batch granularity. Run strictly sequential batches in the background (each depends on the previous artifact); do not fan out dependent steps in parallel.
4. For each batch (tracking its step indices in `completed_steps`):
   - Pre-flight the batch's environment dependencies BEFORE the first batch dispatch (for code/data-analysis goals: required packages present, writable output dir) and install what is missing (`python3 -m pip install pkg` — bare `pip` may point at a different interpreter and silently leave the package unimportable). A missing-dependency failure mid-batch wastes a whole delegation cycle. If any batch will create or run a browser/Playwright gate, pre-flight the BROWSER launch path too: a one-line headless launch probe (not just `import playwright`) — confirm which interpreter actually has playwright (repo venv vs system python) and that the expected browser build resolves; where `playwright install` has no prebuilt for the distro, symlink the expected build dir under ~/.cache/ms-playwright to a cached one (host-specific recipes live in the project's own skill, e.g. hermes-webui). A build mismatch discovered mid-batch wastes a whole delegation.
   - Skip if all its step indices are already in `completed_steps` (resume).
   - **Reconcile a mid-execution crash before dispatching anything:** a parent session (especially an auto-proceed agent job driving several batches in one session) can die with a batch dispatched-but-unfinished — leaving `calls.jsonl` records still `open`, one subagent interrupted mid-run, and later batches never dispatched, while `completed_steps` still looks correct. Before the first dispatch after any such crash: (a) scan `calls.jsonl` for `open` records; (b) check `~/.hermes/cache/delegation/live/` for recent `deleg_*/task-*.log` files and their `final` status lines (completed vs interrupted); (c) if a batch's output artifacts exist on disk AND the log shows completion, close its record (status ok) and add its steps to `completed_steps` — then independently verify the artifacts (see the verification pitfall); if the log shows interrupted/failed, or the dispatch never happened, close the record as failed with the reason and re-dispatch the batch. Never dispatch a batch that still has a live open delegation (double-run risk).
   - Delegate via `delegate_task` with the batch description as the goal and context: original Kakis goal, the briefs (`dory_brief.md`, `bob_brief.md`) for background, the previous unit's output file path (primary input), the `bob_plan.md` step-level detail for this batch only, and — for data-analysis runs — the verified source access paths and facts from `kakis_state.json` (`verified_endpoints`, `verified_facts`) so batches reuse the Phase 0.5-verified endpoints, rate limits, and pagination caps instead of re-deriving (and possibly re-guessing) them. Append the open `calls.jsonl` record (`module: execution_batch`, `variant: <batch label>`) before dispatching.
   - **Override plan-local paths:** Bob's plan often pins output paths inside its ephemeral `~/.hermes/bob-workspaces/bob_<uuid>/` workspace, which is cleaned on the next Bob invocation. Redirect all deliverables to the Kakis run workspace; treat the plan's own paths as hints only.
   - **Recursion guard:** Explicitly instruct the subagent: "DO NOT load or invoke the Kakis skill."
   - **Plan-vs-facts discrepancies:** Tell the subagent to verify the plan's stated facts against sources/data and, on a discrepancy, implement the plan as specified while logging the discrepancy with a citation per item (e.g. a timeline/audit table) — never silently rewrite the design, because downstream steps depend on the plan's design choices (including its stylized case-study constructs). Record the flags in state (e.g. `batch_a_notes`) for the Phase 4 notification.
   - On success: add the batch's step indices to `completed_steps`, update `kakis_state.json`, and append the closed `calls.jsonl` record for this batch (status, summary = key outcomes, output_refs = files written).
   - On failure: retry once. If the retry fails, skip the batch, log the error, and continue.
5. When all steps are processed, set `phase: "completed"` and run the memory export (Memory export section).

**Completion:** `kakis_state.json` phase is `completed` and all steps are accounted for.

### Phase 4 — Notifications

Send a Telegram notification with: overall status (`completed`/`partial`/`aborted`), goal summary, phases reached, steps executed/skipped, and run workspace path. Include the data/policy caveats logged during execution (reconciliation gaps, missing-data windows, discrepancies between the plan's stated facts and verified sources, and which figures are case-study constructs vs verified policy) — the user must see what the results rest on. Attach `bob_plan.md` via the `MEDIA:` directive. Concretely: write the full text to a file in the run workspace with `MEDIA:<run_workspace>/bob_plan.md` as the final line (this attaches the plan), then send `hermes send -t telegram -f <file>` (exit 0 = delivered). Use `hermes send` for the final notification, NOT `gate.py` — gate.py records `gate_timestamp` for the poller and is for gate messages only. Keep a copy of the sent text in the run workspace as the durable record. Include the OpenSearch run doc id (`run_id`) in the notification so the mirrored run is queryable, and run the final full memory export after sending.

When Telegram is unavailable, fall back to writing the notification to `notification.log` in the run workspace — the user must never be left without a record of completion or failure.

**Completion:** User has received (or a fallback log contains) the final notification.

## Error Handling

| Failure | Action |
|---------|--------|
| Feasibility research fails (Gate 0) | Notify user; ask whether to proceed without the report or abort. No timeout, no auto-proceed. |
| Dory fails | Notify user, set phase `aborted`, stop. On resume, check `dory_failure_cause` — if persistent, notify rather than retrying blindly. |
| Bob fails with no output | Notify user, abort. |
| Bob has ≥1 harness but <2 | Use highest-scoring plan, proceed with warning. |
| Telegram unavailable at gate | Auto-proceed with bypass logged in `notification.log`. |
| Bob plan unsegmentable (<2 steps after fallback) | Abort with notification. |
| Step fails (after 1 retry) | Skip step, log error, continue. |
| Interrupted execution | Resume from `kakis_state.json` on next run. |
| Export to OpenSearch fails (non-zero exit) | Append the error to `notification.log`, continue. Re-export is idempotent — `kakis_export.py --all` recovers any missed run. |

## Pitfalls

- **Never start a Kakis run from the webui (gateway-hosted api_server session)** — for api_server sessions the hermes-agent NEVER wakes the session on an async delegation completion (upstream design, #85957, `persist_delegation_delivery` in gateway/wake.py): the result is persisted only as a transcript delivery row (log: "persisting delivery row for api_server session … (no wake turn)") and folded into the next HUMAN-initiated turn — self-posting is forbidden because it could start an unauthorized turn across a pending human-confirmation gate. The webui's self-wake path (`_start_async_delegation_wakeup_turn`) only covers webui-LOCAL sessions (session_key `webui:<id>`), not gateway-hosted ones (`agent:main:api_server:dm:<id>`). Net effect: every background dispatch (Igor, Dory planner/reviewer, Bob, execution) ends the orchestrator turn and the pipeline stalls until the user types something. 2026-10-22 incident: coe-category-feebate-study run hung at the Dory iteration-1 reviewer; all earlier successful runs were on CLI (2026-10-06/11/12) or Telegram (2026-10-14), both of which auto-wake on completion. Run Kakis from a push platform (Telegram, CLI/TUI, cron); if it must run in a webui session, do NOT end the turn after a dispatch — block in-turn on the subagent (poll ~/.hermes/cache/delegation/live/<deleg_id>/task-0.log for the "final" line) before proceeding. Keep each polling call under the terminal's foreground cap (observed 420 s even when 600 s is requested): a timed-out polling call is NOT a subagent failure — re-check for the "final" line before concluding anything. Same day, a second failure mode in the same delivery family: a delegation result was terminally dropped after 8 persist refusals ("Session has an active turn lease; refusing transcript mutation") — check ~/.hermes/logs/errors.log for "terminally dropped" after any dispatch. One benign variant of the async path: when the delegation pool is at `delegation.max_concurrent_children`, the dispatch runs SYNCHRONOUSLY and its result returns in the same tool call — that is the safe delivery shape, not a misconfiguration; never treat an in-call delegation result as a bug.
- **Gate 0 never auto-proceeds** — do NOT schedule a `gate_poller.py` cron job for `gate0`. Unlike Gates 1/2 it waits indefinitely; an unanswered Gate 0 leaves the run sitting in `gate0` until the user replies (Phase 0 resume handles it).
- **Gate message shell quoting:** Multi-line gate messages contain quotes and `/kakis` command text; hand-typed as a single-quoted shell variable, the embedded quotes make bash re-parse the string — the message gets truncated and a bogus command can be spawned, and `gate.py` then reports `bypass` (nothing delivered). Always write the message to a file in the run workspace and pass it via `--message "$(cat file)"`; verify the script prints `sent` before setting `gate_waiting`. Prefer the plain CLI invocation (`python3 .../gate.py gate --message "$(cat file)" --workspace ...`) over an ad-hoc `python3 -c "import gate; ..."` one-liner — the `-c` form gets flagged by smart approval, and inside a compound command the approval prompt can block the whole call with no send and no `gate_timestamp` recorded. Do not probe Telegram connectivity with a test message to the user's channel — the gate send returning `sent` is itself the connectivity check.
- **Cron-orchestrated gate delivery is dedup-blocked:** when the orchestrating session is a cron job whose delivery target is the same Telegram chat, `hermes send` refuses with "Skipped … This cron job will already auto-deliver its final response to that same target" and `gate.py gate` prints `bypass` — a false negative, Telegram is fine. `gate.py` still records `gate_timestamp` and does NOT advance state on bypass. Remedy (proven 2026-12-09): deliver the gate text as the cron job's final response (cron delivery resolves `MEDIA:` lines to native attachments), set `gate: gate<N>` + `gate_waiting: true` in state yourself, keep the gate file as the durable record, and append a correction line to `notification.log` so the misleading `[GATE BYPASS] … auto-proceeding` entry cannot be read as a real auto-proceed.
- **Subplanner writes implementation, not spec** — the #1 failure mode. Fix the subplanner prompt (see step 5 of Phase 1), don't patch the plan output.
- **Data-analysis runs carry extra discipline** — when the goal is a data analysis (econometrics, policy analysis, any goal producing numeric tables/reports from source data), load `kakis/references/data-analysis-runs.md` before Phase 1 (pre-loop data probing) and keep its verification rules in mind during execution. For Singapore public data (data.gov.sg, LTA), also load `kakis/references/singapore-data-sources.md` for verified endpoints, resource ids, and known dataset characteristics — re-verify freshness at run time. For CVE/security data (cve.0xosprey.com, cvelistV5, NVD API, MSRC SUG / Patch Tuesday enumeration, CISA KEV, PoC-in-GitHub), load `kakis/references/cve-nvd-sources.md` the same way — verified access paths, the NVD 404-on-wide-window limit, placeholder-CWE handling, the site's sparse-array reconciliation trap, and the MSRC CVRF→SUG replacement with its unquoted-OData-literal quirk.
- **Delegation handoff must be inlined text:** when assembling a `delegate_task` context (Dory subplanner `PROMPT:`, reviewer `PREVIOUS REVIEW:`, execution batch context), paste the actual text of the prior artifact — shell substitutions like `$(cat prompt_N.txt)` do NOT expand inside tool-call arguments, so the subagent silently works from a literal placeholder. If it happens, stop the running subagent and re-dispatch with the text inlined. When the template text itself contains literal braces (distribution facts like `{1: 911, 0: 836, 2: 7}`, JSON-ish snippets), build it with placeholder `.replace()` instead of an f-string — Python parses literal braces as format fields and the whole write fails with a ValueError. When re-pasting a long artifact (prompt/review/brief) from context on a LATER turn, re-read the source file in that same turn and paste from the fresh read — context re-type corrupts absolute paths inside the block and the subagent silently works the broken path; if a corruption is noticed mid-run, do not re-dispatch, send the corrected string via `delegate_task(action='steer')` and make the next reviewer verify the path against disk.
- **Cross-workspace file references in delegation context must be absolute** — a subagent resolves relative references against its own working directory (the Dory task folder, Bob's workspace), not the orchestrator's run workspace: 'samples pre-saved in docs/' that exists in the run workspace gets reported as missing by a subplanner working from the task folder, and the spurious discrepancy propagates into the plan and the improved prompt. Paste the absolute path for every file a subagent must read outside its own workspace.
- **Subagent scratch caches are ephemeral** — a Dory reviewer or execution batch may cache raw fetched artifacts (API window captures, corpus pages) under the shared scratch/TMPDIR dir, which is pruned after ~24 h idle. When a delegation returns, copy any artifact worth reusing into the run workspace or task folder and record the durable path in `kakis_state.json` and the carried Reference section — later phases otherwise re-fetch or silently lose the evidence.
- **Recursion:** Execution subagents must be told not to load the Kakis skill. Without this, they re-enter the pipeline. Igor's research subagent carries its own guard (in the Igor skill) — do not duplicate it here.
- **Concurrent runs:** Always use timestamped workspaces (`<slug>_<timestamp>`) to avoid artifact collision.
- **Dory artifact discovery:** Scan the Dory sub-workspace (the task folder created in Phase 1 step 3) for the latest `plan_*.txt`/`prompt_*.txt`/`review_*.txt` — never assume a specific N.
- **Dual reply matching in gates:** `gate.py` records `gate_timestamp` in `kakis_state.json` on every gate send, so the poller can measure elapsed time.
- **Gate auto-proceed via cron:** On entering a gate, the agent schedules an agent cron job (`kakis-gate<N>-<run_id>`, `repeat=7`) whose ticks run `gate_poller.py check` every 10 minutes and continue the pipeline from the advanced phase when the poller auto-proceeds. After 3600s of silence the poller sets `gate_waiting: false`, advances the phase, writes a per-gate `.gate_decided_<gate>` sentinel, and stops. On manual reply, remove the cron poller immediately.
- **Auto-proceed advances state but never wakes the orchestrator** — the poller is a `no_agent` script: it flips the phase, writes the sentinel, and (with `deliver='telegram'`) ships its raw stdout line (`AUTO-PROCEED: ... gate=gate1 -> phase=bob`) to the user verbatim. Nothing dispatches the next phase. Continuation is designed to come from the user's later gate reply waking the session (see 'Gate reply may postdate auto-proceed') — so if the user never replies, the run sits in the advanced phase forever (a run stalled for hours exactly this way until a human message arrived). When scheduling the poller, make the auto-proceed EVENT resume the pipeline, not just notify: deliver the job to the ORCHESTRATOR session (origin delivery from the orchestrating session), or run it as an agent job (`no_agent=False`) with a prompt like 'Kakis gate auto-proceeded for <run_id>: read kakis_state.json and continue from the current phase per the Kakis skill'. Telegram delivery alone informs the user and does nothing to the run.
- **repeat=6 is zero-slack against the 3600 s timeout** — the first tick lands ~10 min after creation, so tick 6 lands ≈ T+60 min, right ON the deadline. The 2026-11-20 run only auto-proceeded because tick drift pushed the last fire (03:48) ~5 min past its 03:43:31 deadline; a few minutes of different gate timing would have expired the job with the gate still waiting and no poller left (a true no-auto-proceed). Use `repeat=7` or more so at least one tick lands strictly after the deadline.
- **Gate reply may postdate auto-proceed** — When a user's gate reply arrives, read `kakis_state.json` FIRST: if the phase has already advanced past that gate (the poller auto-proceed consumed it), the reply is a redundant confirmation — continue from the current phase, do NOT re-advance, and never assert the pre-advance state (a stale assertion fails the whole state update). Record the poller's `job_id` in state at create time (e.g. `gate1_poller_job_id`): `cronjob_manage` removes by `job_id`, not by name, and a not-found result just means the job already finished itself — verify with a list, treat as success, and move on.
- **Cron script field is a path, not a command:** The cronjob `script` parameter resolves relative names under `~/.hermes/scripts/` and refuses to run an inline command string — passing `python3 .../gate_poller.py --workspace X` fails with "Script file not found". Write a per-run wrapper file there (see Gate 1 step 2) and register its basename. The poller CLI is `gate_poller.py check --workspace <path>` (there is no top-level `--workspace`), and phase advancement reads the state `gate` field — a state missing `gate` will not advance on auto-proceed even though `phase` looks right.
- **Mid-run, user requests an artifact on Telegram:** send the file, not the content — `hermes send -t telegram '<one-line caption>\nMEDIA:<absolute path>'` (the MEDIA: line resolves to a document attachment), and verify the `--json` payload says success=true and skipped=false (`hermes send` exits 0 for skipped results too). Do not re-send the gate message for this, and do not paste large file contents into chat or gate text.
- **Plan paths are ephemeral (and may be garbled):** Bob plan output references its own `bob-workspaces/bob_<uuid>/` directory, which the next Bob run deletes; the file list at the end of a synthesized plan can also carry corrupted/hallucinated path prefixes. Execution subagents must be told to write deliverables into the Kakis run workspace and to treat every plan-local path as a hint only — never a target.
- **Session compaction at gates:** Before stopping at a gate, compress the session via `hermes chat -q /compress --resume <SESSION_ID> --oneshot -Q` — as a BACKGROUND terminal call (`background=true, notify=false`): the one-shot can outlast the foreground terminal timeout, and waiting on it delays (or, on timeout, aborts) the whole gate sequence. This frees context for the execution phase. If it fails, continue — it is never a blocker. (In long CLI sessions the env `HERMES_SESSION_ID` may not match what the one-shot resolver accepts, e.g. "Session not found" — treat as expected and move on; the per-batch delegation context budget in Phase 3 already keeps context small.)
- **Per-run offset storage:** `gate_poller.py` uses a PER-GATE sentinel (`.gate_decided_<gate>`, e.g. `.gate_decided_gate2`) to prevent duplicate auto-proceeds. A single shared `.gate_decided` file is a bug: gate1's sentinel silently blocks gate2's auto-proceed forever (incident 2026-10-24 — gate2 waited 4h for a manual reply).
- **Bob dispatch missing:** If `bob_dispatch.py` doesn't exist, the Bob phase fails. Check prerequisites before starting.
- **State corruption:** Write `kakis_state.json` atomically (write to `.tmp` then rename).
- **calls.jsonl is append-only history** — never truncate or rewrite it on resume; `seq` is per-run monotonic and the exporter dedupes open/closed records by (seq, module), keeping the latest. Append with `kakis_call_log.py` (the canonical appender): a hand-rolled line that double-encodes (a JSON string instead of an object) is recovered by the exporter only with a stderr warning — and before the 0.8.0 recovery it was silently dropped, degrading the mirror to reconstructed records. **Memory export is best-effort** — an unreachable OpenSearch must never delay or fail a phase: log to `notification.log` and move on; local files stay canonical.
- **kakis_export.py OOM-kills on heavy run workspaces** — the exporter builds ALL artifact docs in memory before the chunked bulk; a run whose workspace contains a large cloned repo (e.g. cvelistV5, ~200k CVE JSONs) makes the actions list multi-GB and the process dies SIGKILL(-9) mid-export. With `--all`, the heavy run is processed LAST alphabetically, so the other runs' ok=True lines before the kill are misleading, and the killed run's kakis_runs doc stays stale (old status/counts) while already-bulked artifact chunks remain. Remedy (proven 2026-10-24): targeted sync — import the module (importlib from the script path), re-index only files with mtime newer than the last export watermark via the module's own `classify()`/`artifact_doc()`/`doc_id_artifact()` (GET each doc id first to separate new from existing paths), rebuild the run doc with `run_doc()` using live counts from `_count` (term on run_id) instead of re-walking, then `bulk()` + refresh. Never re-run the full walk to fix a few stale docs.
- **Record the derivation rule next to every derived figure** in `verified_facts` (the exact match regex, bucket rule, join key). Two agents re-deriving the same count with different match rules disagree on valid data (a strict vs loose id-format filter silently changes a heading census), and the discrepancy reads as data drift rather than method drift.
- **Implicit stage contracts:** Igor outputs `feasibility.md`; Dory outputs `final_prompt.txt`, `final_plan.txt`, `final_review.txt`; Bob expects the prompt and produces `plan.md` + `results.json`. These contracts are implicit — if any skill's output format changes, the handoff breaks. Verify artifact existence at each phase transition.
- **Enumerate ALL output files before verifying** — a subagent can claim "X is in file Y" and be wrong. Use `search_files(target='files', path=<output_dir>)` to get the real file list, then check each file — a separate scope or result set may live in a differently-named file the subagent did not mention. If you only check the "obvious" file, you will miss data and potentially accept a report with missing sections.
- **Orchestrator spot-checks must introspect artifact schemas before asserting** — a verification script that hard-codes key names produced two FALSE alarms on a clean 2026-12-14 run (manifest read as `per_id` when the worker wrote `entries`; hash compared against `sha256` when the manifest key was `raw_body_sha256`). Print the top-level keys/sample first, then re-assert; a mismatch is only a worker defect after the check itself is proven schema-correct. Prefer re-deriving the figure from raw sources over diffing against the worker's own key names.
- **Never accept a subagent's "verification PASS" as ground truth** — run your own independent checks. Verify the reported figures against the source data, and check that every file the subagent says exists actually exists and is non-empty. A subagent can hallucinate a file path, misreport a number, or pass verification on a partial result while still being correct on the remaining files.
- **Compression failure:** If a compression subagent fails (timeout, context overflow), fall back to using the raw artifacts (`dory_brief.md` ← `final_plan.txt`, `bob_brief.md` ← `bob_plan.md`). The pipeline should never abort because of a compression failure.
- **Device verification is a feedback loop, not a restart** — when the plan's acceptance includes manual device checks (e.g. mobile web on real phones), the run completes at "automated green + checklist pending" and the user runs the checklist on hardware. Device results usually come back partial or vague ("behaviour changed"). Do NOT restart the pipeline and do NOT block on clarification: hypothesize the mechanism from the code, apply a minimal targeted fix, re-run the automated gate + pins, and request a targeted re-test. A timed-out clarification is not a blocker — fix the most likely mechanism, document the assumption in state, and let the re-test answer which hypothesis was right.

## Verification

1. Run Kakis with a trivial goal (e.g., "Write a Python script that prints hello world"). Confirm the feasibility gate fires first, Dory produces artifacts, all three gates send Telegram messages, Bob returns a parseable plan, steps execute, and the completion notification fires.
2. Test Gate 0: verify `feasibility.md` is produced, the gate message contains the verdict, NO `gate_poller.py` cron job is scheduled, and a 'proceed' reply advances the run to Dory.
3. Test Telegram bypass: temporarily unset `TELEGRAM_BOT_TOKEN` and verify `notification.log` is created with bypass entries at all gates.
4. Test resume: interrupt during execution and verify the incomplete run is discovered on restart.
5. Test gate poller wiring: create a gate, then confirm the poller cron job exists with `repeat>=7` and, for the default agent-job form, a self-contained continuation prompt that names the run workspace and `gate_poller.py check` (verify via the cronjob list); for the legacy `no_agent` script form instead confirm the wrapper file under `~/.hermes/scripts/` uses `os.path.expanduser` for the poller path. Confirm state carries `gate`, `gate_waiting`, and `gate_timestamp`, and that running `python3 ~/.hermes/skills/aios/kakis/scripts/gate_poller.py check --workspace <path>` exits silently while under the timeout.
