# Source Allow-list

The evidence register for this skill. Every evidence **stamp** in SKILL.md and
references/ resolves to a row here: an allow-listed URL followed by the
separator `· accessed` and the access date. Harvest notes and vendor-annex
rows may cite off-list URLs **contextually**; only stamps are allow-list bound.

- Owner-tier to edit any row, `publisher_type` included (see learning-loop.md).
- Rows never disappear silently; retiring a row is an owner-tier edit that sets
  `status: retired` and is proposed by the nightly sweep, applied via the gate.
- New sources enter only through a queued, approved row edit.

## Shared `publisher_type` enum

One enum keys both the rows and the sweep intervals. Values are fixed strings.

| publisher_type | sweep interval | meaning |
|---|---|---|
| `vendor_doc_hub` | 14 days | first-party vendor documentation hubs |
| (default) | 30 days | any row whose type is missing or unlisted |
| `academic` | 90 days | peer-review-track survey/paper sources (arXiv preprints included) |
| `practitioner` | 30 days | first-party or independent practitioner write-ups, guides, case studies |

Per-source intervals may be overridden by an owner-tier row note.

## Rows (12)

Seed = explicit union of the run's 8 curated sources and the 4 non-curated
v1.0.1 legacy URLs; the platform best-practices URL appears in both sets and is
one row (8 + 5 − 1 = 12).

| # | url | publisher_type | access_date | status | note |
|---|-----|----------------|-------------|--------|------|
| 1 | https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices | vendor_doc_hub | 2026-12-22 | active | Living vendor reference; self-described; model-specific + migration sections make its dated parts churn-prone (harvest: anthropic-claude-prompting-best-practices.md). |
| 2 | https://docs.claude.com/en/docs/build-with-claude/prompt-engineering/overview | vendor_doc_hub | 2026-12-22 | active | Evals-first framing: success criteria, empirical tests, draft prompt before tuning; router page into row 1. |
| 3 | https://platform.openai.com/docs/guides/prompt-engineering | vendor_doc_hub | 2026-12-22 | active | Message roles/authority, developer-message anatomy (Identity/Instructions/Examples/Context), few-shot, fixtures+evals before prompt changes, model-type prompting differences. |
| 4 | https://developers.openai.com/cookbook | vendor_doc_hub | 2026-12-22 | active | Open-source vendor recipe index (also github.com/openai/openai-cookbook); meta-prompting and application recipes; index page, content churns fast. |
| 5 | https://ai.google.dev/gemini-api/docs/prompting-strategies | vendor_doc_hub | 2026-12-22 | active | Page footer self-dates "Last updated 2026-10-13 UTC"; clear instructions, constraints, response format, examples, context, decomposition, iteration, fallbacks, grounding. |
| 6 | https://promptingguide.ai | practitioner | 2026-12-22 | active | DAIR.AI community guide (github.com/dair-ai/Prompt-Engineering-Guide); broad technique/paper index; corroborates taxonomy, not normative for rules. |
| 7 | https://arxiv.org/abs/2302.11382 | academic | 2026-12-22 | active | A Prompt Pattern Catalog (White et al., Feb 2023); pattern shape (name/context/failure/corrective) used by pitfalls.md. |
| 8 | https://arxiv.org/abs/2406.06608 | academic | 2026-12-22 | active | The Prompt Report (Schulhoff et al., v6 2025-02-26); 33-term vocabulary + 58-technique taxonomy naming techniques.md. |
| 9 | https://code.claude.com/docs/en/prompt-library | vendor_doc_hub | 2026-12-22 | active | The six outcome patterns (outcome-not-steps, self-check, reference, measurable target, artifact, answer shape); legacy v1.0.1 source. |
| 10 | https://code.claude.com/docs/en/common-workflows | vendor_doc_hub | 2026-12-22 | active | Prompt recipes per task type; tool-reference syntax (legacy v1.0.1 source; tool-specific detail quarantined in vendor-annex.md). |
| 11 | https://code.claude.com/docs/en/best-practices | vendor_doc_hub | 2026-12-22 | active | Deterministic vs non-deterministic instructions; "what you can stop doing" is a live churn ledger feeding dated harvest notes. |
| 12 | https://claude.com/blog/how-anthropic-teams-use-claude-code | practitioner | 2026-12-22 | active | First-party case-study blog (2025-07-24), not a doc hub — classified practitioner on that basis; legacy v1.0.1 source; evidences workflows, not norms. |

## Do-not-cite ban

The run's feasibility phase flagged one arXiv ID as an unrelated 2023 paper
outside the prompting field; it must never be cited by this skill. The literal
ID lives **only** in `scripts/check_skill.py` (with the checker's exact-file
test exemption); every content file names this ban without the ID, as this
sentence does. Some run notes call it a "prompting-survey" ID — it is not;
rely on the researcher's verified description, not the shorthand, and treat
anything that paper would support as uncitable.

## Stamping rules

- Stamp format: an active row's URL, then the separator `· accessed`, then
  the access date — all inside one bracket. access_date is
  the date the row's content was last verified by fetch, refreshed by sweeps.
- Field lessons stamp a `run:` or session reference plus the date;
  promotion to a SKILL.md rule additionally requires allow-listed corroboration
  (two independent registrable domains or one academic-basis row).
- A stamp whose URL is not an active row is a checker-blocking defect.
