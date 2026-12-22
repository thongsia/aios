# Harvest — Anthropic: Prompting best practices

- URL: https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices
- Allow-list row: 1 · publisher_type: vendor_doc_hub
- Accessed: 2026-12-22 (run docs/ cache from the feasibility fetch; headings and cited passages re-verified in cache)

## Findings

- Self-described living reference; organized as model-specific guidance first,
  general principles after (clarity, context, examples, XML structuring, role,
  long context, self-knowledge), then output/formatting, tool use, thinking,
  agentic systems, capability tips, migration considerations.
- "Be clear and direct": explicit instructions; ask for extras rather than
  hoping the model infers from vague prompts.
- "Use examples effectively": few-shot examples are among the most reliable
  format/tone/structure levers; make examples diverse and structured.
- XML tags help parse prompts mixing instructions/context/examples/inputs — a
  vendor preference, corroborated (Markdown + XML) by row 3; quarantined to
  vendor-annex.md rather than a universal rule.
- Long-form data at the top of the prompt above the query: guidance is
  model-generation dependent → churn-prone; annex + this dated note.
- "Ground responses in quotes" for long-document tasks: quote first, then act.
- Latest agentic models act rather than merely suggest when explicitly
  directed; "default to action" prompt blocks are harness-era advice → annex.
- Prefilled responses are a migrating pattern: vendor directs toward structured
  outputs / direct instructions → churn-prone, dated here.

## Stamp provenance

- SKILL.md rules: R8 (clarity), R6 (examples), R10 (quote-grounding), R11 (role),
  R5 (artifact/context).
- vendor-annex.md rows: XML preference, long-doc placement, prefill migration,
  default-to-action, overthinking/effort notes.

## Off-list contextual cites

- resources.anthropic.com enterprise PDF (linked from row 9; not stamped).
