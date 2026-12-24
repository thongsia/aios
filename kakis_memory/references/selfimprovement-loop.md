# Nightly self-improvement loop — operating the contract

The loop turns Kakis run history into skillset fixes. One doc per night in `kakis_selfimprovement` is its durable record; the cron job's prompt is its full contract; this file is the operator's view.

## Identity

- Owner profile: `felix` (migrated from `moriarty` 2026-12-21; Moriarty is critique-only and has no cron jobs).
- Cron job `kakis-selfimprovement-nightly` (id `d2edc5ff51c5`, Felix profile): agent job (reasoning, not a script), `0 1 * * *` Asia/Singapore, loads skills kakis_memory + aios-repo-maintenance, delivers its report via Felix's Telegram bot to chat `1146139317` (`telegram:1146139317`).
- Reads: `kakis_runs` / `kakis_artifacts` / `kakis_calls` / `kakis_meta` + previous notes. Writes: `kakis_selfimprovement` ONLY.
- Fixes land as aios repo commits via the aios-repo-maintenance workflow, and every git **write** on the canonical checkout is a call to `prompt-writing/scripts/canonical_git.py` under the single named lock `aios-canonical-git` (acquired inside the helper): `cg.begin_writer_sequence([<paths>])` → `s.commit_and_push(message, paths)`. Raw `git fetch` / `merge --ff-only` / `commit` / `push` / `reset` on the repo is banned for this job too — that lock is what orders it against the prompt-writing nightly and the user's other sessions. Then, as before: commit AND push, every install re-synced (under the same lock, drift captured first), `kakis_meta` republished when schema/cookbook changes.

## Windowing (the watermark chain)

- Each note carries `watermark` = the max `updated_at` seen across ALL `kakis_runs` at analysis time (queried separately — not derived from the analyzed runs only). Advancing the watermark past an in-progress run is safe: its completion bumps `updated_at`, so the next window still captures it.
- Next run analyzes `kakis_runs` with `updated_at > watermark`, capped at 14 days back. First run (no notes yet): the 3 most recently updated runs.
- Doc id `nightly-<YYYYMMDD>` (local +08); a same-day manual fire writes `nightly-<YYYYMMDD>-<HHMM>`.
- Idle-night rule (matches the job prompt, which is authoritative): skip writing a doc ONLY when there is no previous note AND no run was updated in the window AND no fix was applied. An idle night with a previous note present still writes a doc (empty `runs_analyzed`, watermark unchanged), so a later run update is still captured.

## What it fixes (and what it never does)

- Fix only when ALL hold: root cause clearly attributable to the pipeline (skill text, script, harness wiring, index setup — not user data, not the run's goal/scope); the fix is targeted (small patch, no redesign); the failure mechanism is evidenced from the run's call trace / artifacts. Otherwise → `pending_recommendations`.
- **Autonomy**: fixes are applied autonomously — no per-fix user confirmation (standing user mandate, 2026-12-14). The user is notified of REGRESSIONS only: a fix that breaks something (test failure, a pipeline step erroring that didn't before, a run failing in a way it didn't). Verify each fix before reporting it (compile/import check, targeted test, or re-deriving the failure case).
- Never: modify a run workspace, re-run the exporter on a run, or touch in-progress runs (`status: in_progress` or phase not in {completed, aborted}) — those get `runs_in_progress_noted` only.
- **Bob synthesis review**: every finished run that reached Bob (`bob_synth` call present or `bob_best_harness` non-null) gets its synthesis reviewed, even when all calls are `ok` — read the `bob_synth` `result_summary` (best harness, auto-score, augmentation outcome, eval failures, fallback-to-basis) plus `bob_plan.md` / `bob_results.json` (`bob_brief.md` when the plan is too long). Degraded synthesis — augmentation FAILED, evals empty/failed, basis shipped un-merged, repair variants — is a `bob_synth` finding even with ok statuses. Call-trace `_source` uses the live schema fields `goal` / `result_summary` (not `*_head`).
- **Scoring review** (same runs): the harnesses' auto-scores exist for one purpose — selecting the best plan — so check they served it. From `bob_results.json` `scores` (per harness: completeness / specificity / feasibility / weighted_score): every usable harness (status ok/partial) carries a score entry; with ≥2 usable harnesses the scores must discriminate — all weighted_scores identical, or all pinned at the 5.0 ceiling or the floor, means the rubric selected nothing (record the spread); `weighted_score` must be consistent with its components (0.4·completeness + 0.35·specificity + 0.25·feasibility) and the selected best must be the argmax of the recorded scores; the phase-1 evals must not contradict the winner (e.g. the winner's eval empty/failed while a non-winner has rich strengths). Degenerate or mis-aligned scoring is a `bob_synth` finding — `skill-defect` when the scorer/rubric is the cause, `harness-infra` or `run-specific` when degenerate harness output collapsed the scores. Rubric redesign is NOT a targeted fix — pending recommendation.
- Finding categories: `harness-infra` (missing binary, model-id drift, OOM/kill, timeout, network) | `skill-defect` (prompt/contract/doc inconsistency, broken handoff, script bug) | `run-specific` | `user-scope` | `unknown`. `recurring=true` when the same category + mechanism appears in the last 5 notes — recurring findings are prioritized.

## Note doc schema

`ts`, `window_start`, `window_end`, `watermark`, `runs_analyzed[]`, `runs_in_progress_noted[]`, `findings[{run_id, module, call_status, category, recurring, error_head, root_cause, fixed, fix_summary}]`, `fixes_applied[{files, summary, commit_sha}]`, `pending_recommendations[]`, `summary` (≤ 10 lines). Every finding cites run_id + module (+ seq) evidence — no fabricated findings.

## Operations

- **Reading the job prompt**: cronjob `list` shows only a preview. The full prompt lives in `~/.hermes/profiles/<profile>/cron/jobs.json` (parse it by job id) — read it there before reconciling any doc against the contract.
- **Pending recommendations**: re-verify each against the repo at HEAD before carrying it forward — a commit may have landed between nights and already resolved it in code. Mark those `RESOLVED in code (unverified in a run)` and say what run would verify them; only genuinely open items carry forward verbatim.
- **Idle/manual pass with no finished runs**: run a quick health audit first (exporter tests, README/frontmatter version match, harness binaries, env keys, endpoints) and fix only clear, evidenced defects — an empty window is not a reason to skip the check, and not a reason to invent findings.
- **Manual fire**: cronjob `run` on the job id — same prompt, same contract; the report re-enters the conversation when done.
- **Repo sync / push (no raw git)**: pin the checkout lock-free with `PYTHONDONTWRITEBYTECODE=1 python3 prompt-writing/scripts/canonical_git.py resolve` and read its dirt with `git status --short`; then let the writer sequence do both the sync and the push (`s.pull_rebase_push()`, or the pull inside `s.commit_and_push()`), with the contract's 4-attempt/2s→60s retry. Never hand-run `git merge --ff-only` or `git reset --hard` on the repo; unpushed local commits (check read-only: `git rev-list --count origin/master..HEAD`) ship through the helper before fixes stack on them, and an install's failed ff-only sync never blocks that push.
- **Adjust scope/policy**: edit the job's prompt via cronjob `update` — the prompt IS the full contract; keep its HARD RULES block (read-only indices, fix criteria, never-touch list) intact when editing.
- **Missed night**: catch-up runs once on return; the watermark logic absorbs the gap (14-day cap).
- **Job reports a git divergence** (helper `canonical-divergence`, or a sync that would not fast-forward): the helper has already aborted the rebase, kept the local commits, and dropped a record into `~/.hermes/prompt-writing-inbox/`. Stop the repo writes for that fire, re-sync NO install, and report it to the owner — the job never force-resets, never force-pushes, never hand-rebases (owner-tier resolves), and its note doc is still written.
- **Schema or field change**: change three things together — the index mapping, the job's prompt (field list), and this file — or the job and the docs silently disagree.
