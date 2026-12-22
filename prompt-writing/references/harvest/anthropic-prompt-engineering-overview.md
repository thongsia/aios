# Harvest — Anthropic: Prompt engineering overview

- URL: https://docs.claude.com/en/docs/build-with-claude/prompt-engineering/overview
- Allow-list row: 2 · publisher_type: vendor_doc_hub
- Accessed: 2026-12-22 (live fetch)

## Findings

- Evals-first entry contract: assumes (1) clear success criteria, (2) ways to
  empirically test against them, (3) a first draft prompt; "if not, spend time
  establishing that first."
- Not every failing eval is a prompting problem: latency/cost may be better
  solved by model choice — prompt engineering is scoped, not universal.
- Points to the best-practices hub (row 1) as "the living reference; start
  there"; techniques named there: clarity, examples, XML structuring, role
  prompting, thinking, prompt chaining.
- Meta-prompt recipe offered for bootstrapping a first draft (links to the
  vendor cookbook).

## Stamp provenance

- SKILL.md rules: R12 (measure before you claim — success criteria + empirical
  checks precede prompt tuning).
- references/learning-loop.md: model of "re-read sources on a schedule" churn
  discipline (this page self-identifies which content is living).

## Off-list contextual cites

- vendor blog "best practices for prompt engineering" (linked from page).
