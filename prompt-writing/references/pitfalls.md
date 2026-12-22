# Pitfalls — Pattern Catalog shape

Each entry follows the Prompt Pattern Catalog format (row 7): **Name /
Context / Failure mode / Corrective positive requirement**. The corrective is
always a positive requirement to add to the prompt — a bare prohibition is a
checker defect. Stamps resolve via references/source-allowlist.md. Do-not-cite:
the arXiv paper the run's researcher flagged (see source-allowlist.md).

## P1. Kitchen Sink

- **Context**: One prompt is asked to carry several unrelated outcomes.
- **Failure mode**: partial completion, format bleed between tasks, no way to
  tell which half failed; agent harnesses silently drop the tail.
- **Corrective positive requirement**: one outcome per prompt; sequence
  related outcomes as a prompt chain or dispatch independent ones as separate
  calls, each carrying its own verification step. [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]

## P2. Vague Directive

- **Context**: "Fix the login bug" — intent lives only in the writer's head.
- **Failure mode**: model guesses scope, tone, and definition of done;
  multi-round correction loops replace one good prompt.
- **Corrective positive requirement**: state the observed symptom, the target
  artifact, and what "fixed"/"done" looks like, in the first sentence. [https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]

## P3. Missing Check

- **Context**: Model reports success; nothing in the prompt tests it.
- **Failure mode**: "done" claims fail on first contact with reality;
  reviewers become the test suite.
- **Corrective positive requirement**: every prompt includes an executable
  check — run, test, compare, or verify against a named artifact — and asks
  for its output. [https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://code.claude.com/docs/en/best-practices · accessed 2026-12-22]

## P4. Over-Steering

- **Context**: Writer micromanages step-by-step how to reach an outcome the
  model can plan itself.
- **Failure mode**: steps encode yesterday's repo layout; model follows the
  stale path instead of the correct one, and constraints conflict mid-task.
- **Corrective positive requirement**: specify the outcome and the checks;
  delegate the path, and say which decisions the model may make on its own. [https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

## P5. Second-Hand Context

- **Context**: Writer describes an error, log, screenshot, or spec from memory.
- **Failure mode**: model fixes the description, not the artifact; details
  that decide the answer never arrive.
- **Corrective positive requirement**: attach the primary artifact itself
  (error text, log, image, diff) and point at the canonical reference to
  match. [https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

## P6. Format Silence

- **Context**: Output will be parsed, published, or reused; format unstated.
- **Failure mode**: correct content arrives in the wrong shape; downstream
  consumers break or silently truncate.
- **Corrective positive requirement**: name the format, length, and audience,
  and show a mini-example of the wanted shape when precision matters. [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22] · [https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22]

## P7. Unmeasured Done

- **Context**: Performance/coverage/size goals phrased as adjectives
  ("faster", "cleaner").
- **Failure mode**: no termination condition; model stops at plausible, not
  at target.
- **Corrective positive requirement**: state the metric and threshold plus
  what to show as proof (report, diff, measurement). [https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22]

## P8. Hopeful Constraint

- **Context**: A must-never-happen rule lives only in prompt prose.
- **Failure mode**: probabilistic compliance; wording strength does not buy
  guarantees — the violation still occurs at worst-case timing.
- **Corrective positive requirement**: state the rule positively in the
  prompt *and* route must-always/never requirements to enforced mechanisms
  outside the prompt layer. [https://code.claude.com/docs/en/best-practices · accessed 2026-12-22]

## P9. Self-Review Blindness

- **Context**: The same prompt/chain that produced the work also grades it.
- **Failure mode**: confident self-endorsement; blind spots reproduce
  themselves in the check.
- **Corrective positive requirement**: the check is a different operation
  (tests, build, diff against reference, separate review pass), not a request
  to "double-check". [https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]

## P10. Stale Authority

- **Context**: Undated prompt advice (from blogs, memory, or last year's
  docs) carried into a new model generation.
- **Failure mode**: workarounds for solved problems become dead weight or
  harm (keyword magic, forced prefill); vendor docs themselves publish
  "stop doing" lists.
- **Corrective positive requirement**: every adopted claim carries a source
  URL + access date, is re-read on the sweep schedule, and moves to the dated
  vendor annex when a re-read shows it was generation-specific. [https://code.claude.com/docs/en/best-practices · accessed 2026-12-22] · [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]

## P11. Hallucinated Grounding

- **Context**: Answer must rest on supplied documents/sources.
- **Failure mode**: fluent answer cites nothing or paraphrases nothing;
  fabrications pass the smell test.
- **Corrective positive requirement**: require quotes (with locations) from
  the source material first, then the answer derived from those quotes;
  "not found in source" is an allowed output. [https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]

## P12. Example Drift

- **Context**: Few-shot examples provided for format/style control.
- **Failure mode**: examples contradict each other or the instructions on
  format; model imitates the examples' inconsistencies.
- **Corrective positive requirement**: examples share one exact output format
  with each other and with the stated format spec, span the input's real
  diversity, and each demonstrates the check or decision the task needs. [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22] · [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
