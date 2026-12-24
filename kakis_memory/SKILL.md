---
name: kakis_memory
description: "Use when any agent needs past Kakis pipeline runs or plans."
version: 1.2.3
author: Hermes Agent
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [memory, opensearch, kakis, retrieval, long-term-memory]
    related_skills: [Kakis, Dory, Bob, Igor]
---

# Kakis Memory (OpenSearch)

## When to Use

- You need a past Kakis run: its goal, feasibility verdict, final plan, execution results, or gate decisions.
- You are asked "what did we plan/decide/do about X" and X may have gone through the Kakis pipeline.
- You need the sub-module call trace of a run (Dory iterations, Bob harness outcomes, execution batches, failures).
- You are the Kakis orchestrator verifying that a run was mirrored correctly.

Don't use for in-flight runs (local `~/.hermes/kakis-runs/` is fresher), or for topics Kakis never touched.

Kakis pipeline runs are mirrored into a private-network OpenSearch cluster so any agent can search and retrieve pipeline history as long-term memory: goals, feasibility verdicts, Dory plans/iterations, Bob synthesis (per-harness outcomes), execution batch results, and gate decisions.

## Endpoint

- Base URL: a private-network address (no auth — trusted network). Resolve it from `AIOS_OPENSEARCH` (process env, or set in `~/.hermes/.env` — the kakis scripts read the same setting and exit with a clear not-configured message when it is unset, so mirroring is skipped rather than erroring the run). In the examples below: `OS="${AIOS_OPENSEARCH:-http://<your-opensearch>:9200}"`.
- Read via ALIASES only: `kakis_runs`, `kakis_artifacts`, `kakis_calls`, `kakis_meta`, `kakis_selfimprovement`. Never versioned index names (`*_v1`) — they change with schema versions.
- **Write policy: READ-ONLY for all agents.** The only writers are `kakis_export.py` (the Kakis pipeline → data indices) and the nightly self-improvement job (→ `kakis_selfimprovement` only). There is no auth, so this convention is the only guardrail — do not index, delete, or update docs in any of these indices.

## Local run workspace (`~/.hermes/kakis-runs/<run_id>/`)

Fresher than the mirror for in-flight and just-finished runs:

- `feasibility.md` — the Gate-0 memo (the document under review).
- `kakis_state.json` — goal, gate state, `verified_facts` (the claim registry), `prior_run.deliverables` (path to the prior run's workspace: `cache/` per-source caches, `scripts/`, `dataset/`, `report/`), `igor_transcript`.
- `calls.jsonl` — call trace; `result_summary` carries each call's conclusion (mirrored `kakis_calls` docs use the same field — there is no `*_head` variant).
- `data/` — run inputs and feed/window snapshots (prior-run copies under `data/prior/`).

The workspace holds the very inputs a memo cites — re-derive its claims from disk before probing the network.

## Self-improvement notes (`kakis_selfimprovement`)

One doc per nightly analysis of recent Kakis runs: findings (failures + root causes, classified and flagged recurring), fixes applied to the aios skillset (with commit SHAs), and pending recommendations for the user. Written only by the nightly self-improvement job — every other agent reads it. Repo fixes go to the canonical checkout ONLY, through `prompt-writing/scripts/canonical_git.py` writer sequences (the named lock `aios-canonical-git` is acquired inside the helper): never a hand-run `git fetch` / `merge --ff-only` / `commit` / `push` / `reset` on the repo, never a write to a loaded install. Installs re-sync under that same lock after their drift is captured (aios-repo-maintenance, Procedure step 8).

- Doc id: `nightly-<YYYYMMDD>` (local +08 date; `-<HHMM>` suffix on same-day re-runs).
- Read recent notes: sort `ts` desc. Each doc carries `watermark` (latest run `updated_at` analyzed), so the docs chain into a continuous log — `watermark` is also the cursor a new analysis resumes from.
- Use when: a run failed or misbehaved and you want to know whether a fix already landed (`fixes_applied.commit_sha`), before planning a related run (check `findings[].recurring` for recurring failure modes), or to see what the pipeline learned last night (`summary`).
- Operating the loop (job identity, window/watermark mechanics, fix policy, note schema, manual trigger): `references/selfimprovement-loop.md`.

## Schema discovery protocol (the contract)

Before running ad-hoc queries, discover the live schema — it is self-described inside OpenSearch:

```bash
OS="${AIOS_OPENSEARCH:-http://<your-opensearch>:9200}"   # or set AIOS_OPENSEARCH in ~/.hermes/.env

# 1. Fetch the authoritative schema (embedded JSON schemas for all doc shapes, enums, doc-id conventions, content policy)
curl -s "$OS/kakis_meta/_search" -H 'Content-Type: application/json' \
  -d '{"query":{"term":{"name":"schema"}},"_source":["schema_version","body"]}'

# 2. Fetch the query cookbook (copy-pasteable recipes)
curl -s "$OS/kakis_meta/_search" -H 'Content-Type: application/json' \
  -d '{"query":{"term":{"name":"query-cookbook"}},"_source":["body"]}'
```

**Authority rule:** the `kakis_meta` schema doc is the AUTHORITATIVE schema. If this skill's text disagrees with the live schema doc, the meta doc wins — act on the meta doc and patch this skill to match.

## Document model (summary — live schema wins)

- `kakis_runs` — one doc per run; id = `run_id`. Fields: goal, phase, status, feasibility_verdict, gates (decision/scope note per gate), dory_iterations, bob_best_harness/score, completed_steps, workspace paths, artifact/call counts.
- `kakis_artifacts` — one doc per file artifact; id = sha256(run_id|path). Paths: bare = run workspace, `dory/...` = Dory sub-workspace, `bob/...` = Bob sub-workspace. Text files ≤ 512KiB carry full `content`; larger/binary carry `head` (2KiB) + `sha256` + `original_path` (canonical local copy).
- `kakis_calls` — one doc per sub-module invocation; id = run_id|call|seq|module. Modules: igor, dory_planner, dory_reviewer, bob_harness (variant = harness name), bob_synth, execution_batch, compress. Sorted by `seq` = the run's full call trace.

## Retrieval patterns

1. **Find a run** — full-text over goal: `kakis_runs/_search` with `match` on `goal`; or list recent: sort `updated_at` desc.
2. **List its artifacts** — `kakis_artifacts/_search` with `term run_id`, sort by path; request `_source: [path, kind, size_bytes, mtime, head]` for cheap previews.
3. **Fetch content** — add `content` to `_source` for the specific path (final plans live at `final_plan.txt`; feasibility at `feasibility.md` — see the schema doc for the full kind enum).
4. **Call trace** — `kakis_calls/_search` with `term run_id`, sort `seq` asc. This shows every subplanner/reviewer iteration, every Bob harness outcome, and every execution batch — including failures and degraded outputs (`status: failed|timeout|partial`; `open` = a call never closed — the run crashed there).
5. **Cross-run memory** ("what do we know about topic X") — search `kakis_runs.goal`, then pull artifacts for the matching run(s); for deep text search use `multi_match` over `kakis_artifacts.content`/`head`.

Full copy-pasteable recipes: `kakis_meta` doc `query-cookbook` (or `~/.hermes/skills/aios/kakis/references/query-cookbook.md` locally).

## Pitfalls

- **No auth means no permission errors either.** A missing-index error is a versioned name or typo, not a wall — re-discover via aliases. (Writes: see the Endpoint write policy — two named writers, everyone else read-only.)
- **content can be absent** by design (files > 512KiB or binary). Fall back to `head` + `original_path` (local canonical copy; reachable if you run on this host).
- **Reconstructed calls** (legacy runs, or live records the exporter could not read) carry `reconstructed` in `notes`; they are filename-inferred, less precise than live `calls.jsonl` records.
- **One field per `term` query.** Multi-field filters (e.g. run_id + module) go in `bool.filter` as separate `term` clauses — packing two fields into one `term` object returns 400.
- **Legacy timestamps**: pre-2026-10-14 naive timestamps are assumed +08:00 local.
- **This mirror lags the pipeline by one export** (exports run at each Kakis phase transition + after the final notification). For an in-flight run, the local run workspace under `~/.hermes/kakis-runs/` is fresher.
- **Pending recommendations are carried forward verbatim.** A `pending_recommendations` entry repeated across nightly docs is one item ageing, not independent corroboration — trace it to the first doc where it appears and read that doc's `findings[]` for the evidence; a `recurring: true` flag on a finding from the same run is the same incident observed twice, not two incidents. Conversely, 'still open, unchanged since <date>' means no new run has tested the fix, not that the fix was re-evaluated.
