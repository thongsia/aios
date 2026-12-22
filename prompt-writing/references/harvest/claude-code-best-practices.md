# Harvest — Claude Code: Best practices

- URL: https://code.claude.com/docs/en/best-practices
- Allow-list row: 11 · publisher_type: vendor_doc_hub
- Accessed: 2026-12-22 (live fetch; long page, full text in run web cache)

## Findings

- Deterministic vs non-deterministic instructions: prompts/skill text are the
  model's *judgment*; hooks/deny-rules/managed settings are enforced every
  time. Rule guidance: put must-always/must-never requirements in enforced
  mechanisms, keep judgment calls as prompt text → pitfalls.md "Hopeful
  Constraint" corrective.
- "Tell the model what it can't see": models reliably self-serve anything in
  the repo; supply only the off-repo facts (meeting decisions, environment
  secrets, unstated preferences). Test before writing context down: could it
  find this by reading, and would it actually look?
- Specific prompts save a round of corrections: name the file, the symptom,
  and what "fixed" looks like up front (corroborates R8 with row 1).
- "think step by step" / "be thorough" are ordinary text, not keywords; effort
  control is the main lever — classic CoT-keyword advice is generation-bound →
  annex churn ledger.
- "What you can stop doing": a self-published list of advice that model
  generations made unnecessary. This is the clearest published instance of
  prompt-advice churn and justifies the dated-harvest + sweep design; any
  undated universal claim will eventually land in a table like this.
- Independent reviewer pattern: a second session reviews without having
  watched the work (informs pitfalls.md self-review blindness corrective).

## Stamp provenance

- SKILL.md rules: R8 (specific prompts), R12 (checks before "done").
- pitfalls.md: Hopeful Constraint, Self-Review Blindness, Over-Steering.
- vendor-annex.md: effort/keyword note, enforced-mechanism split, harness
  affordances.

## Off-list contextual cites

- None used.
