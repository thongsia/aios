# Harvest — Claude Code: Prompt library

- URL: https://code.claude.com/docs/en/prompt-library
- Allow-list row: 9 · publisher_type: vendor_doc_hub
- Accessed: 2026-12-22 (live fetch)

## Findings

- The page's "What makes these prompts work" section states the six outcome
  patterns verbatim: **Describe the outcome, not the steps** (works without
  naming a single file path), **Give it a way to check its own work** (run,
  test, compare, verify in the same prompt so the model iterates), **Point at
  a reference** (name an existing file/test/pattern to match), **State the
  measurable target** (metric + threshold so completion is unambiguous),
  **Give it the artifact** (paste errors, logs, screenshots, plan output),
  **Say how you want the answer** (format, length, audience).
- These six are the spine of SKILL.md rules R2–R5 and R7; universal status was
  earned by cross-stamping with row 3 (outcome/verification framing,
  context/examples sections) and row 5 (constraints, response format).
- Tool-specific affordances (the `@` file-reference syntax, `/verify`, output
  styles) are quarantined to vendor-annex.md, not carried into rule prose.
- Explicitly derived from the other Anthropic rows (common-workflows,
  best-practices, teams blog) — treated as one registrable domain, so it can
  never single-handedly satisfy the two-domain rule.

## Stamp provenance

- SKILL.md rules: R2, R3, R4, R5, R7 (each cross-stamped with a second domain).

## Off-list contextual cites

- resources.anthropic.com "Scaling agentic coding" PDF (linked from page).
