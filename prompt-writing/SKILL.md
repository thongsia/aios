---
name: prompt-writing
description: "Write production-grade prompts from evidence-stamped universal rules; a living skill that captures session lessons and hones itself through a capture-queue-drain learning loop."
version: 2.0.0
author: Hermes Agent
license: MIT
platforms: [linux, macos]
metadata:
  hermes:
    tags: [prompt-engineering, writing, evidence-stamped, self-improving]
---

# Prompt Writing

Rules that hold across model vendors and generations, each stamped with its
evidence. Depth (technique catalogue, pitfall patterns, vendor-specific
conventions, per-source harvests) lives in `references/`; this file carries
only universal, earned rules and pointers. This is a living skill: every real
prompt-writing session ends by capturing a lesson or explicitly stating
"nothing learned this session" (see Workflow step 8).

## How to read the evidence

- A stamp is an allow-listed source URL followed by `· accessed` and its
  access date; field-derived claims instead stamp a `run:` or session
  reference plus the date.
- A universal rule here is supported by **two independent registrable
  domains or one academic basis**; vendor-specific guidance lives only in the
  dated `references/vendor-annex.md`, and churn-prone detail only in dated
  `references/harvest/` notes.
- Rule prose carries no vendor or model names; citation URLs in stamps are
  exempt. Do-not-cite: one 2023 arXiv paper the run's researcher flagged as
  unrelated must never be cited — its literal ID lives only in
  `scripts/check_skill.py`; see the token-free note in the allow-list.

## Universal rules

### R1 — Anatomy: goal, reference, constraint, verification, output format

Every prompt names, in this order: the goal (the directive), what to align to
(files, examples, prior artifacts), the constraints, how the result will be
verified, and the exact output format. Elements you omit, the model invents.
[https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

### R2 — Describe the outcome, not the steps

Say what the finished result is and which decisions the model may make
itself; let it find its own paths. `add rate limiting to the public API and
make sure existing tests still pass` works without naming a single file.
[https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

### R3 — Give it a way to check its own work

Ask for run, test, compare, or verify in the same prompt against a named
artifact, so the model iterates instead of asserting success. The check must
be a different operation than the generation (see pitfalls P3/P9), never a
request to "double-check".
[https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

### R4 — Point at a reference

Name an existing file, test, pattern, or earlier output to match so the result
is consistent with what already exists; a named reference replaces a page of
description.
[https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

### R5 — Give it the artifact, not a description

Paste or attach the primary source — error text, log, screenshot, diff, spec —
instead of your memory of it; the model reads the source rather than your
paraphrase.
[https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]

### R6 — Steer shape with few-shot examples

When format, tone, or structure must be exact, show 2–3 diverse input/output
examples written in exactly the wanted output format; consistent formatting
across examples beats piling on more of them.
[https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22] · [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]

### R7 — Say how you want the answer

Name the format, length, and audience of the reply so it fits how the output
gets used; parsing or publishing consumers need this, not taste.
[https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]

### R8 — Be clear, direct, and specific

State the intent, symptom, and what "done" looks like explicitly; if you want
more than the literal task, ask for it rather than hoping it is inferred.
Ambiguity is decided by the model, not by you.
[https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]

### R9 — Decompose: one outcome per prompt

Complex work becomes a chain of single-outcome prompts (plan, then execute,
then verify) instead of one kitchen-sink prompt; sequencing keeps each check
meaningful.
[https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22] · [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]

### R10 — Ground answers in quotes

For source-based work, require quotes from the material first, then the
answer derived from those quotes; "not found in the sources" is an allowed
output. This is the cheap hallucination brake on long inputs.
[https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]

### R11 — Persona in one sentence

A one- or two-sentence role/persona focuses behavior and style; long biographies
add tokens, not capability.
[https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

### R12 — Measure before you claim

Before tuning, define success criteria and a way to test against them
empirically; after changing a prompt, run the tests/evals that cover it.
Prompt changes ship with the same fixture-and-eval discipline as code.
[https://docs.claude.com/en/docs/build-with-claude/prompt-engineering/overview · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

## Anti-patterns (quick check)

Kitchen sink · vague directive · missing check · over-steering · second-hand
context · format silence · unmeasured done · hopeful constraint · self-review
blindness · stale authority · hallucinated grounding · example drift — full
pattern entries with corrective positive requirements in
`references/pitfalls.md`.

## Workflow for writing prompts

1. Write the **anatomy** (R1): goal, reference, constraint, verification,
   output format.
2. Attach the **artifacts** (R5) and name the **references** (R4) to match.
3. Add **examples** only if shape must be exact (R6); keep their format
   identical (pitfalls P12).
4. State format, length, audience (R7); make every constraint positive and
   route never-exceptions to enforced mechanisms (pitfalls P8).
5. Include an executable **check** (R3) and a measurable target (pitfalls
   P7); split multi-outcome work (R9).
6. Run it; if output drifts, diagnose against `references/pitfalls.md`
   before rewriting prose.
7. For vendor/platform-specific behavior, consult the dated
   `references/vendor-annex.md` — and its date.
8. **Capture the lesson** (mandatory close): run the capture helper with the
   session/run reference and the lesson, or explicitly state
   `nothing learned this session`. See `references/learning-loop.md`.

## Cross-skill principle (verbatim, checker-verified)

Dory's plan-rewrite principle depends on this skill's patterns; the block is
byte-verified against `references/fixtures/dory_rule9.txt` and must not be
edited independently.

<!-- BEGIN DORY-RULE-9 -->
9. Apply the patterns from the `prompt-writing` skill. When writing the improved prompt, follow these principles: describe the outcome, not the steps; give the agent a way to verify its own work (tests, build, comparison); point at references when possible (existing patterns, examples); state measurable targets for performance/coverage goals; say how the answer should be delivered (format, audience). The improved prompt should follow the anatomy: Goal + Reference + Constraint + Verification + Output format.
<!-- END DORY-RULE-9 -->

## Depth — where detail lives

- Technique catalogue (taxonomy-named, stamped): `references/techniques.md`
- Pitfall patterns with corrective requirements: `references/pitfalls.md`
- Vendor/model/generation-specific, dated: `references/vendor-annex.md`
- Evidence register (12 rows, owner-tier): `references/source-allowlist.md`
- Per-source dated findings: `references/harvest/`
- Self-honing operator contract: `references/learning-loop.md`
