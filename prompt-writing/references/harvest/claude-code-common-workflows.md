# Harvest — Claude Code: Common workflows

- URL: https://code.claude.com/docs/en/common-workflows
- Allow-list row: 10 · publisher_type: vendor_doc_hub
- Accessed: 2026-12-22 (live fetch)

## Findings

- Prompt recipes organized by task intent (understand a codebase, find
  relevant code, fix bugs, refactor, add tests, PRs, docs, images), each
  showing the outcome-first prompt shape rather than fixed scripts.
- Bug recipe models "give the artifact + ask for a check": share the error,
  ask for fix recommendations, apply, verify — corroborates R3/R5 framing.
- Non-code folders work the same way (notes vaults, markdown sets) — the
  workflow patterns are not code-exclusive, supporting universal framing.
- Tool syntax (`@` references, resume, worktrees, plan mode, subagents,
  headless piping) is harness-specific → annex; the *intent* patterns
  (pre-review a plan before edits; delegate exploration so only findings
  return) informed the pitfalls.md "Kitchen Sink" corrective requirement.

## Stamp provenance

- SKILL.md rules: R3, R5 (cross-domain second stamps from rows 3/5 keep
  those claims two-domain).
- pitfalls.md: Kitchen Sink, Missing Check corrective requirements.

## Off-list contextual cites

- claude.com blog migration post (linked from refactor section; not stamped).
