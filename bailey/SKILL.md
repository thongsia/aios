---
name: Bailey
description: "Judge theoretical saturation (grounded theory) for the Dory loop; shadow or binding."
version: 0.1.2
author: Hermes Agent
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [planning, multi-agent, saturation, grounded-theory, evaluation]
    related_skills: [Dory, Kakis]
---

# Bailey — Saturation Judge

Dory's loop delegates the "theoretical saturation" check to Bailey: a fresh-context leaf judge that codes `prompt_N` against a persistent codebook (categories, properties/dimensions, negative cases) and decides `continue | saturate` with a *demonstrated* audit trail — the grounded-theory stopping standard, not a line-count heuristic. Design derivation, the 10-run bake-off, and the promotion bar: `references/design-process.md`; judge procedure and verdict contract: `references/bailey-protocol.md`.

## When used

- Invoked by Dory Step 3 every iteration. The orchestrator never judges saturation itself in binding mode.
- **Modes:** `shadow` (default) — Bailey records its verdict while the legacy inline rules decide; `binding` — Bailey's verdict is the decision. Mode from orchestrator state (`kakis_state.json.saturation_mode`) or env `BAILEY_MODE`.

## How to dispatch (orchestrator side)

```
python3 ~/.hermes/skills/aios/bailey/scripts/saturation_metrics.py \
    --task-folder <TASK_FOLDER> --iteration N
python3 ~/.hermes/skills/aios/bailey/scripts/bailey_dispatch.py \
    --task-folder <TASK_FOLDER> --iteration N \
    [--run-workspace <RUN_WS>] [--mode shadow|binding] [--timeout 600]
```

The wrapper runs the metrics prepass if missing, builds the prefix-only file allowlist, dispatches Bailey as a one-shot `hermes chat --provider llama-11435 -m Qwen3.8-27B -t file --oneshot -Q` (a different lineage from the orchestrator/reviewer model — shared-priors mitigation), validates `saturation_N.json` against the contract, and logs a `dory_saturation` record to the run's `calls.jsonl` (auto-seq) when `--run-workspace` is given.

- **Exit 0** = valid verdict written. **Exit 2** = Bailey unavailable (timeout/invalid after 2 attempts) → the orchestrator falls back to Dory's legacy inline check for that iteration and appends to `bailey_fallback.log`. Bailey is best-effort infrastructure: it must never block the loop.
- Print line: `BAILEY mode=<mode> iteration=<N> decision=<d> confidence=<c> file=<path>`.

## Authority rules (binding mode)

- Bailey's `continue` is **binding**; the orchestrator may only override toward continue (log the override).
- `saturate` is accepted only via the wrapper's contract validation (thin/orphan/volatile empty, negative cases passed, criteria declared, evidence present).
- `suggest_self_improve` is advisory only — surfaced verbatim at Kakis Gate 1; the owner decides. Never auto-triggers Dory's self-improvement loop below N=10.
- Hard caps (N ≥ 10 → self-improvement) remain an independent backstop.

## Artifacts (in the Dory task folder; mirrored by kakis_export under module `dory_saturation`)

- `metrics_N.json` — deterministic prepass facts (diffs, similarity, all-clear, churn candidates, category mechanics, history).
- `saturation_N.json` / `saturation_N.txt` — the verdict + demonstration memo.
- `codebook_N.json` — per-iteration codebook snapshot (seeded-then-emergent categories).

## Reviewer coupling

When the latest `saturation_N.json` carries a `sampling_directive`, the next reviewer dispatch MUST include a `SATURATION PROBE` block carrying at least one named probe (owner decision 2026-12-18). This is theoretical sampling: silence only means something after the thin categories were probed.

## Pitfalls

- **Never let Bailey read beyond the prefix** — the wrapper lists allowed files; a Bailey that peeked at later iterations invalidates the judgment (same contamination class as the subplanner artifact leak).
- **Bailey unavailable ≠ stuck** — fall back, log, continue; never retry beyond the wrapper's 2 attempts.
- **The model id on llama-11435 can drift** — the served id is whatever `/v1/models` returns (currently `Qwen3.8-27B`); `--model` overrides. A 404 model error means drift, not downtime.
- **Saturation verdicts are judgments** — the shadow-mode agreement data (calls.jsonl + saturation artifacts) is the calibration source; the Gate-1 human critique is the free ground-truth label (Kakis records `post_saturation_miss`).
- **Changing a script: mocked suite + one live smoke** — run `scripts/test_bailey_dispatch.py` (subprocess fully mocked, zero LLM calls) before any push, then one live dispatch on a copy of a real Dory task folder (`prompt/review/plan_*` up to iteration N into scratch); run the smoke as a background process with notify — budget about 10 min/iteration on the local 27B (tool-loop dominated), so slow completion is normal, never re-run a still-running dispatch.
- **Offline bake-off numbers are an upper bound** — single-shot replay self-reports overstate pre-naming rates; only live shadow-mode data (dory_saturation records vs post-Gate-1 misses) counts as calibration. Report both to the owner when recommending binding mode (design-process.md §5-§6).
