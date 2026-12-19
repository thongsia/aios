# Bailey Design Process

How the saturation judge for Dory's iterative plan-review loop was designed, validated, and rolled out. Bailey answers one question each iteration: has the prompt reached **theoretical saturation** — would another round fail to produce new properties, dimensions, or relationships? This document records the reasoning behind that design so future maintainers can re-derive, challenge, or re-run the decisions rather than inherit them.

## 1. Background: the loop and the problem

Dory runs a loop: a subplanner drafts a plan from the current prompt, a subreviewer critiques it and rewrites the prompt, and the loop repeats until the prompt is judged *saturated*, at which point the refined prompt goes to Bob for plan synthesis. Two properties of the loop shape everything below:

- **The prompt is the only state.** The subplanner is deliberately forgetful (fresh context each round); if the prompt cannot produce a correct plan on its own, it is not good enough. So prompt quality is the entire deliverable of the loop.
- **The stopping decision was the orchestrator's own, made in contaminated context.** Dory's Step 3 compared the new prompt against the old one by line-count heuristics ("2 or fewer new specs, all operational", "2+ operational-only iterations", "reviewer says No new issues"). Three concrete failures motivated taking the judgment away from the orchestrator:
  1. **No audit trail.** Across 12 Kakis runs and 241 `calls.jsonl` records there were **zero `dory_saturation` records** — the module enum reserved the slot since day one, but nothing ever owned it. No saturation artifacts existed anywhere on disk; the verdict had never been demonstrable.
  2. **The reasoning is destroyed right after it is made.** Gate 1's pre-emptive session compression erases the orchestrator's saturation reasoning.
  3. **The post-mortem question is unanswerable.** Dory's own Self-Improvement Loop asks "was the saturation check too aggressive or too lenient?" With iteration counts clustering at 3 to 6 and no per-iteration evidence, the Sub-Analyst can only speculate.

A further observation from validation (§4, finding 4): in one run the orchestrator stopped at iteration 3 although all three independent checkers said continue — direct evidence that the in-context judge was not following its own rules.

## 2. The borrowed idea: theoretical saturation from grounded theory

"Saturation" here is not an information-theoretic or optimal-stopping concept. It is borrowed from **grounded theory** in qualitative research (Glaser & Strauss, 1967): data collection stops when further data yield **no new properties, dimensions, or relationships** for the categories of the emerging theory — assessed **category by category**, at the widest possible range of data, and *demonstrated* through the analytical record, not asserted (Dey, 1999: theoretical sufficiency). The owner's direction was explicit: the prompt's **conceptual completeness** is the thing being tested, so the qualitative-research methodology is adapted wholesale rather than approximated by a line-diff heuristic.

The methodological mapping is the design's backbone:

**Table 1. Grounded-theory concepts mapped onto the Dory loop.** Each borrowed mechanism has a concrete artifact or protocol step.

| Grounded theory | Dory loop equivalent |
|---|---|
| The emerging theory | `prompt_N.txt` — the specification, the loop's sufficient statistic |
| Concepts / categories | The prompt's conceptual spec areas: requirement groups, architecture concerns, edge-case classes, verification criteria |
| Properties and dimensions | The variations, constraints, boundary conditions *within* a category |
| Core category and integration (selective coding) | The Goal paragraph — every category must relate to it |
| Fieldwork and informants | The reviewer's exploration of the problem space; `review_N.txt` = fieldnotes, `plan_N.txt` = transcript |
| Constant comparative method | Every new finding compared against the persistent codebook and all prior findings |
| Theoretical sampling | The `sampling_directive`: the next reviewer dispatch is aimed at the thinnest categories |
| Negative case analysis | Constructing scenarios the current prompt fails to handle |
| Theoretical memos | The `saturation_N.txt` demonstration memo |
| Codebook | `codebook_N.json` — the new persistent artifact |
| Theoretical sufficiency (Dey) | The honest stopping standard, with its required demonstration record |

Two consequences of taking the borrowing seriously:

- **Silence is only evidence after you looked.** A round that adds nothing means something only if the thin categories were actively probed. Hence the mandatory `SATURATION PROBE` block in the next reviewer dispatch whenever Bailey issues a directive (owner decision: mandatory for at least one probe).
- **Saturation is a process, not an event** (Francis et al., 2010). Bailey maintains a codebook with per-category density and breadth, and must state its stopping criteria *before* deciding — a mechanical check for the anti-mechanical-transparency demand (Braun & Clarke, 2021).

## 3. Design decisions

**Table 2. The design decisions, with rationale and the constraint each one answers.**

| Decision | Rationale |
|---|---|
| Separate leaf agent, not orchestrator logic | Removes the judgment from the context that is incentivized to end the loop; immune to the compression erasure of Gate 1 |
| Separate model lineage (`hermes chat --provider llama-11435`, currently a Qwen 27B via vllm) | Shared-priors mitigation: the reviewer and the judge must not be the same model agreeing with itself; `delegate_task` pins providers only globally, so Bailey goes through the one-shot CLI |
| Prefix-only reading: Bailey may read only artifacts with index at most N | Contamination discipline; a judge that peeked at later iterations invalidates its own verdict, the same failure class as the subplanner artifact leak |
| Cannot act: no delegation, no edits, no questions | A leaf judge that can edit the prompt or call its own subagents becomes a second planner |
| Persistent codebook, seeded-then-emergent categories (owner decision) | Six categories seeded from the Goal paragraph; new categories must emerge from evidence, mirroring how GT treats pre-existing concepts |
| Verdict contract, machine-validated | `decision, confidence, rule_applied, criteria_declared, thin/orphan/volatile category lists, negative_cases, evidence quotes, sampling_directive` — the wrapper rejects `saturate` if any category list is non-empty or evidence is missing; a `continue` must name what the next round would find |
| Evidence must be quote-level with file and line anchors | "Looks converged" is not a demonstration; the bake-off showed quote-anchored judgments were the ones that turned out right |
| Asymmetric authority | `continue` is binding; the orchestrator may only override toward continue; `saturate` must pass contract validation. Stopping early is the expensive error |
| Shadow-first rollout (owner decision) | Legacy rules keep deciding for the first 3 to 5 live runs while Bailey's verdicts are recorded for calibration |
| Best-effort infrastructure | Wrapper exit 2 (timeout, malformed after retries) falls back to the legacy inline check with a `bailey_fallback.log` entry; Bailey can degrade the audit trail but never block the loop |
| `suggest_self_improve` advisory only, surfaced at Gate 1 (owner decision) | The judge flags "the prompt converged but the run still failed downstream"; the human decides — no auto-trigger below N=10 even at high confidence |
| Hard caps remain independent | N at or above 10 still triggers the Self-Improvement Loop regardless of Bailey |

The deterministic part stays deterministic: `saturation_metrics.py` computes the raw diffs, review similarity, all-clear detection, churn candidates, and category mechanics into `metrics_N.json` before Bailey sees anything. Bailey spends its judgment on what a script cannot decide — whether a changed line is a *new spec* or a rewrite of an existing one (the entailment test), and whether a category is thin.

## 4. Validation: the offline three-method bake-off

Before building anything, the three candidate checkers were replayed independently by ten fresh subagents (one per run) over the artifacts of the **10 usable historical Kakis runs** (of 12 Dory workspaces; two were degenerate, with 0 and 1 iterations), prefix-only, each checker blind to the others. Ground truth: defect classes that execution or the user's Gate-1 critique surfaced *after* the loop stopped.

- **legacy** — Dory's inline rules as written.
- **v1** — novelty judge: continue only if the next round is expected to add a structural spec (an optimal-stopping-flavored formulation).
- **v2** — the grounded-theory judge described in §3.

**Table 3. Bake-off scoreboard over the 10 usable runs.** "Premature stop" = stopped earlier than execution ground truth; "pre-named" = named the later-materializing defect class before the stop; "rounds saved" = iterations a checker would have cut.

| Measure | legacy | v1 novelty | v2 grounded theory |
|---|---|---|---|
| Premature stops | 8 of 10 | 8 of 10 (identical to legacy) | 2 of 10 |
| Pre-named post-stop defect class | 0 of 10 | 0 of 10 | 5 of 10 |
| Rounds saved | — | 0 | 0 |
| Extra rounds vs actual | — | — | about 5 across 10 runs |

Findings that shaped the final design:

1. **The novelty judge was indistinguishable from legacy.** Identical decisions 10 of 10. The all-clear line dominates every stop in both; the compute-saving story is simply unsupported — these loops never over-iterated. v1 was rejected as a standalone design; only its entailment test survived, folded into v2.
2. **The reviewer's all-clear is a rubber stamp.** 9 of 10 final reviews literally said "No new issues — spec is complete", including one round where the reviewer added a structural correction *underneath* that line. Hence: the all-clear is subordinated — it can never override structural additions or failed negative cases.
3. **The grounded-theory judge's foresight was real but must not be over-claimed.** The 5-of-10 pre-namings were grep-verified against the source prompts (for example: the `created_at` fallback defect later found in execution while `created_at` appears in none of prompts 0 through 5; the cache-arithmetic and comparator-provenance edge cases matching the user's two Gate-1 amendments verbatim). But these were self-reported single-shot replays — an upper bound, not a guarantee (§5 shows the first live sample landing below it).
4. **Tier-1 counting must be entailment-filtered, not raw diffs.** Reviewers rewrite from scratch, so raw added-line counts carry plus-or-minus 17 to 18 lines of pure rewording noise; counting them would deny a genuinely converged round. The bake-off caught this defect in the v0.2 design and the wrapper now feeds only entailment-filtered spec candidates.
5. **Two defect classes were unreachable from artifacts by any method**: device-behaviour bugs (a keyboard-animation rendering issue found only in execution) and silent data corruption (a comma-string parse silently zeroing a counter for 19 months). Bailey certifies *protocol-relative* sufficiency only; execution remains a separate feedback loop.

## 5. First live sample and current state

The wrapper's first end-to-end run (shadow) used the strongest replay case — `win-pt-2025-chains`, iteration 5, the historical stop — against the real endpoint: exit 0 in about 10 minutes 15 seconds, contract-valid `saturation_5.json`, a 6-category `codebook_5.json` with spec-line anchors and density/breadth mechanics, and an 8.8 KB demonstration memo. Bailey returned `saturate @ 0.85`, agreeing with the actual stop and correctly filtering the raw 2-added/2-removed diff to two operational corrections — the exact rewrite-noise case the Tier-1 rule was built for.

Two honest deltas from the bake-off: Bailey **did not** pre-name the `created_at`/PoC-timing defect at i5 that the replay had predicted (the codebook recorded the PoC/date territory without marking it thin), and the wall-clock cost is about 10 minutes per iteration on the 27B judge. Both are logged; both are what shadow mode exists to measure.

**Rollout state (owner-approved).** Bailey 0.1.x ships in **shadow mode by default** (`kakis_state.json.saturation_mode`; set `binding` only on explicit instruction). Dory 1.2.0 dispatches it at Step 3 every iteration and carries its sampling directives into the reviewer prompt; Kakis 0.8.3 surfaces the advisory flag verbatim at Gate 1 and mirrors every `saturation_*`, `codebook_*`, `metrics_*` artifact and `dory_saturation` call record into the OpenSearch memory.

## 6. Calibration and the promotion bar

The calibration loop is what makes the design falsifiable after deployment:

- Every iteration's verdict, metrics, and codebook land in `calls.jsonl` (`dory_saturation`) and the OpenSearch mirror — the audit trail whose absence motivated the whole design.
- The Gate-1 human critique is free ground truth: a user objection that shows a defect Bailey had at hand is recorded as `post_saturation_miss`.
- Dory's Self-Improvement Loop question 5 ("too aggressive or too lenient?") now cites the saturation artifacts as primary evidence instead of speculation.

**Promotion to binding requires, over 3 to 5 live runs:** (a) pre-naming at least the class-level rate seen in the bake-off on any run whose defects surface after Gate 1; (b) at most one extra round per run beyond actual; (c) a complete verdict plus codebook per iteration, mirrored. Demotion is automatic: contract-validation failure or timeouts fall back to legacy rules per-iteration, and `bailey_fallback.log` accumulates the reasons.

## References

Core: Glaser & Strauss (1967) theoretical saturation; Dey (1999) theoretical sufficiency; Francis et al. (2010) codebook density/breadth and the process-not-event standard; Guest, Bunce & Johnson (2006) emergence curves; Hennink, Kaiser & Marconi (2017) code vs meaning saturation; Saunders et al. (2018) saturation models and information power; Braun & Clarke (2021) the transparency demand; Lincoln & Guba (1985) audit trail and negative case analysis; theoretical sampling and constant comparison per Strauss & Corbin (1998).

Background only (superseded by the owner's grounded-theory redirection): the optimal-stopping framing of self-refinement plateaus (Madaan et al., 2023) and compute-optimal iteration work.
