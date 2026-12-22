# AIOS — AI Orchestration Skillset for a human-in-the-loop agentic pipeline

AIOS is a skillset developed on Hermes Agent harness that chains AI agents into a semi-autonomous, human-in-the-loop planning-and-execution pipeline. Its aim is to turn goals or even simple curiosities into results, in a high quality way. Every run can be mirrored into OpenSearch as searchable long-term memory (best-effort — see the OpenSearch section) for audit and learning purposes.

Each skill is a `SKILL.md` (procedural memory loaded on demand by the agent)
plus optional scripts. No build step — clone into your skills directory and
the agent picks them up.

## Skillset

### Core skills

| Skill | Version | What it does |
|---|---|---|
| [`Kakis`](kakis/) | 0.8.5 | The orchestrator: User (goals) → Igor → Dory (prompt) → Bob (plan) → Execute, with three Telegram decision gates. User supplies a goal, Kakis does the rest. [diagram](kakis/kakis.png) |
| [`Igor`](igor/) | 1.0.5 | Feasibility research assistant: a single research subagent produces a GO / RISKY / NO-GO verdict. Particular emphasis on data availability and skills recall (WIP). |
| [`Dory`](dory/) | 1.2.0 | Iterative plan-review loop (subplanner ↔ subreviewer) until theoretical saturation is reached; the saturation judgment is delegated to Bailey (shadow or binding) with theoretical-sampling directives. Outputs a final prompt as high-level specs. [diagram](dory/dory.png) |
| [`Bailey`](bailey/) | 0.1.3 | Saturation judge (grounded theory): a fresh-context leaf on a separate model lineage codes the prompt against a persistent codebook (categories, properties/dimensions, negative cases) and decides continue/saturate with a demonstrated audit trail. Dispatched by Dory Step 3. [design process](bailey/references/design-process.md) |
| [`Bob`](bob/) | 1.2.1 | Fan-out/fan-in: dispatch a prompt (specs) to multiple AI agents to produce individual plans, evaluates them, then synthesize a best-of-breed plan. Not simply merge, but pick the best and augment with the rest. [diagram](bob/bob.png) |

### Supporting skills

| Skill | Version | What it does |
|---|---|---|
| [`Billy`](billy/) | 1.4.0 | Study publisher: uploads the most recent completed Kakis run to a new private GitHub repo, following common sense conventions, e.g. common structure, layman lingo, labelled tables and figures etc. |
| [`kakis_memory`](kakis_memory/) | 1.2.0 | Access protocol for the OpenSearch mirror — how any other agent discovers and queries Kakis history and the nightly self-improvement notes |
| [`prompt-writing`](prompt-writing/) | 2.0.0 | Production-grade prompt writing from evidence-stamped universal rules; a living skill — session lessons are captured to a queue and a nightly sweep/drain loop hones the references behind owner gates. Used to write an improved prompt to Dory for her next iteration. |
| [`aios-repo-maintenance`](aios-repo-maintenance/) | 0.3.0 | Maintains the skillset itself: apply fixes and keep the repo, live install, and published kakis_meta docs in sync. Every canonical git write is a call to the shared canonical-git helper (lock `aios-canonical-git` acquired internally). |

## The Kakis pipeline

```
goal ──▶ Igor (feasibility) ──▶ GATE 0 ──▶ Dory (plan iterate) ──▶ GATE 1 ──▶ Bob (synthesize) ──▶ GATE 2 ──▶ Execute (batches) ──▶ notify
                                (no timeout — explicit             (proceed/abort via              (proceed/abort via
                                decision required)                 Telegram, else auto-            Telegram, else auto-
                                                                   proceed after 1h)               proceed after 1h)
```

- **Gates** are real decision points: the agent sends a Telegram message and
  stops; the user reply (`/kakis proceed` / `/kakis stop`, optionally with a
  scope note) via Telegram or TUI to proceed or abort. Gates 1 and 2 auto-proceed after an
  hour of silence via a cron poller; Gate 0 waits indefinitely.
- **Resume**: all state lives in `<run_workspace>/kakis_state.json`; an
  interrupted run is discovered and resumed, skipping completed steps.
- **Execution** runs the synthesized plan as tightly-coupled subagent batches
  with machine-readable handoffs, each batch resuming from the previous
  batch's artifacts.

Run workspaces land in `~/.hermes/kakis-runs/<slug>_<timestamp>/` (override
the root with `KAKIS_RUNS_ROOT`).

## Memory (OpenSearch mirror)

Every run can be mirrored — artifacts **and sub-module call traces** —
into OpenSearch (best-effort, skipped when `AIOS_OPENSEARCH` is unset or
the cluster is unreachable) so other agents (any profile, any machine)
can use pipeline history as long-term memory.

### Indices (read via aliases; versioned indices evolve under them)

| Alias | Contents |
|---|---|
| `kakis_runs` | one doc per run: goal, phase, gate decisions, verdicts, workspace paths, counts |
| `kakis_artifacts` | one doc per file (run + `dory/` + `bob/` sub-workspaces); full text ≤ 512 KiB, else head + sha256 + canonical local path |
| `kakis_calls` | one doc per sub-module invocation: Igor, Dory planner/reviewer iterations, Bob per-harness outcomes, execution batches — the run's full call trace |
| `kakis_meta` | the self-describing layer: authoritative schema (`name=schema`), copy-pasteable query cookbook (`name=query-cookbook`), index map |
| `kakis_selfimprovement` | one doc per nightly analysis of recent runs: findings + root causes, fixes applied to the skillset (commit SHAs), pending recommendations — written only by the nightly self-improvement job |

### How agents discover the schema

The memory is self-describing: `GET kakis_meta/_search` with
`term name=schema` returns the full JSON schemas, enums, and doc-id
conventions; `name=query-cookbook` returns ready-to-run queries. The
`kakis_meta` doc is **authoritative** — if the `kakis_memory` skill text
disagrees, the meta doc wins.

### Scripts (`kakis/scripts/`)

| Script | Purpose |
|---|---|
| `kakis_indices.py` | Create the four indices + aliases (idempotent) |
| `kakis_export.py` | Mirror one run (`<run_workspace>`) or all runs (`--all`) into OpenSearch. Deterministic doc ids → re-runs are idempotent upserts. Best-effort: the Kakis pipeline never aborts on export failure. Recovers double-encoded `calls.jsonl` lines with a warning; reconstructed calls are deduped against live records by event identity (module + variant/iteration), not by seq |
| `kakis_call_log.py` | Canonical `calls.jsonl` appender (validates module/status, one single-encoded line per call — the mandated way for the pipeline to record the call trace) |
| `kakis_publish_meta.py` | (Re)publish schema + query cookbook + index map into `kakis_meta` |
| `test_kakis_export.py` | Unit tests for the exporter's pure functions (`python3 -m pytest test_kakis_export.py`) |
| `gate.py` / `gate_poller.py` | Gate messaging (records `gate_timestamp`) and the 1-hour auto-proceed poller |

### Configuration

| Setting | Default |
|---|---|
| `AIOS_OPENSEARCH` (process env, or `AIOS_OPENSEARCH=...` in `~/.hermes/.env`) or `--opensearch` (flag) | No default. Set `AIOS_OPENSEARCH=http://<your-opensearch>:9200` in `~/.hermes/.env` (see `.env.example` at the repo root). If unset, the scripts exit with a clear not-configured message and mirroring is skipped — runs continue normally |
| `KAKIS_RUNS_ROOT` (env) | `~/.hermes/kakis-runs` |

A run on a machine that cannot reach the cluster — or has not configured it
(`AIOS_OPENSEARCH` unset) — simply skips mirroring (reason logged to the run's
`notification.log`) — the pipeline is unaffected.

### Sub-module call trace: `calls.jsonl`

Kakis appends one JSON record per delegation (Dory dispatch, Bob harness,
execution batch) to `<run_workspace>/calls.jsonl` — open record on dispatch,
closed record (status, timing, summary, outputs) on return — via the
canonical appender `kakis_call_log.py` (hand-rolled shell quoting risks
double-encoding a line; the exporter recovers those with a warning).
Legacy runs without `calls.jsonl` get their calls reconstructed from the
on-disk artifacts (flagged `reconstructed` in `notes`).

### Write policy

Only `kakis_export.py` writes the data indices. The nightly self-improvement
job writes `kakis_selfimprovement` (its notes on recent runs + fixes applied).
All other agents are read-only (there is no auth on the cluster; the
convention is the guardrail).

## Prompt-writing learning loop

`prompt-writing` is self-honing: real sessions capture lessons into a
committed queue; the felix nightly (`prompt-writing-nightly`) re-reads
allow-listed sources behind watermarks, drains the queue, applies what
the autonomy tiers allow, escalates owner-tier items to the Telegram
gate, and commits a fire report **every run, including idle ones**
under `prompt-writing/reports/`. The learning log lives in git (queue
pairs, reports, harvest notes, drain history); the OpenSearch mirror is
an optional phase-2 behind a single named writer.

### Scripts (`prompt-writing/scripts/`)

| Script | Purpose |
|---|---|
| `capture_lesson.py` | Queue a session lesson or web-sweep candidate as a content+status pair (evidence-stamped; every queue write goes through the shared helper) |
| `sweep_sources.py` | Bidirectional watermark-windowed re-read of the allow-list: queues new candidates and revision candidates (restamp / demote-to-annex / retire-proposal); `status` reports per-source last-sweep |
| `drain_queue.py` | Nightly drain: re-admits every non-terminal entry, autonomously applies reference/annex-tier work, emits owner-gate escalations, always writes the fire report (report-on-idle); plus `judge` / `flip` / `unblock` / `report` / `escalations` |
| `check_skill.py` | Gate checker + health reporter: `full` / `queue-only` / `ship` / `report` modes (blocking content-integrity class + report/escalate health class) |
| `canonical_git.py` | Shared canonical-git helper: named lock `aios-canonical-git`, write-set discipline, in-lock commit/push with bounded retry — every canonical write goes through it |

## Repository layout

```
aios/
├── aios-repo-maintenance/ repo maintenance: fix list, sync, install re-sync, kakis_meta publish
├── bailey/               grounded-theory saturation judge for Dory
│   ├── references/       bailey-protocol.md (judge procedure + verdict contract),
│   │                     design-process.md (how the design was derived, the
│   │                     10-run bake-off, promotion bar)
│   └── scripts/          saturation_metrics.py (deterministic prepass),
│                         bailey_dispatch.py (one-shot judge + contract
│                         validation + call log), tests
├── bob/                  fan-out/fan-in synthesis
│   ├── references/       harness_specs.md (per-harness CLI documentation)
│   └── scripts/          bob_dispatch.py, adapters/, normalizer, scorer, synthesizer
├── dory/                 iterative plan-review loop
├── igor/                 feasibility research
├── kakis/                orchestrator
│   ├── SKILL.md
│   ├── references/       schema-v1.json, query-cookbook.md (published into kakis_meta), data-analysis-runs.md
│   └── scripts/          gate, poller, index setup, exporter, meta publisher, tests
├── kakis_memory/         OpenSearch access protocol for other agents
└── prompt-writing/       self-honing prompt engineering patterns
    ├── references/       techniques.md, pitfalls.md, vendor-annex.md,
    │                     source-allowlist.md (dated evidence
    │                     register), learning-loop.md (operator
    │                     contract), harvest/, fixtures/
    ├── scripts/          capture_lesson.py, sweep_sources.py,
    │                     drain_queue.py, check_skill.py,
    │                     canonical_git.py (shared git writer)
    ├── queue/            capture queue: content+status pairs
    │                     (captures/, status/)
    ├── reports/          committed nightly fire reports
    │                     (report-on-idle)
    └── tests/            unittest suite for the learning loop
```

## Installation

Clone into the Hermes skills directory (this repo *is* the `aios` category
folder):

```bash
git clone https://github.com/thongsia/aios ~/.hermes/skills/aios
```

The install is a live git working tree, not a snapshot: Dory's
Self-Improvement Loop commits skill improvements back into this repo (see
`dory/SKILL.md`, step S2), so the tree should never carry uncommitted skill
edits, and updates arrive via `git pull` (after a history rewrite:
`git fetch && git reset --hard origin/master`).

Prerequisites for a full Kakis run: Telegram configured in `~/.hermes/.env`
(`TELEGRAM_BOT_TOKEN`, `TELEGRAM_HOME_CHANNEL`) and at least one working Bob
harness. The OpenSearch mirror is optional — Kakis runs fine without it.
A `.env.example` at the repo root lists every setting the scripts read.

There should be enough information in the repo for an agent to help configure the pipeline. Just ask. 
