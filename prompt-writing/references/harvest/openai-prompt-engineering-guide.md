# Harvest — OpenAI: Prompt engineering guide

- URL: https://platform.openai.com/docs/guides/prompt-engineering
- Allow-list row: 3 · publisher_type: vendor_doc_hub
- Accessed: 2026-12-22 (live fetch; full text archived in the run web cache)

## Findings

- Defines prompt engineering as writing effective instructions so the model
  "consistently generates content that meets your requirements."
- Message roles / `instructions` give tiered authority over user input;
  developer-message anatomy: **Identity**, **Instructions** (what to do and
  what never to do), **Examples**, **Context** (context last, near the varying
  input). Strong independent corroboration of the anatomy rule.
- Structure with Markdown headers/lists plus XML tags to mark boundaries —
  second vendor endorsing structural delimiters (universal-tier framing in
  SKILL.md; the specific Markdown+XML recipe stays annex).
- Few-shot learning section: steer a task with a handful of diverse
  input/output examples instead of fine-tuning.
- "Include relevant context information": proprietary data, or constrain to a
  chosen resource set.
- Production advice: pin model snapshots; build tests and evaluation suites
  that measure prompt behavior; "add representative fixtures, tests, and
  evaluation checks before changing production prompts."
- Model-type split: reasoning models take high-level goals ("senior
  co-worker"), GPT-type models want explicit instructions ("junior
  co-worker") — per-model-type guidance is churn-prone → vendor-annex.

## Stamp provenance

- SKILL.md rules: R1 (anatomy), R2 (outcome/goal framing), R3 (checks),
  R4 (examples-as-reference), R5 (context/artifacts), R6 (few-shot),
  R12 (evals + pinning).
- vendor-annex.md: senior/junior model-type prompting, snapshot pinning,
  Markdown+XML recipe, structured-output features.

## Off-list contextual cites

- model-spec.openai.com chain-of-command doc; per-model prompting guides.
