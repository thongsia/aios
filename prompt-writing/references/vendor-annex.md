# Vendor & Model Annex — dated, quarantined advice

Dated store for advice that is vendor-, model-, harness-, or generation-
specific. Nothing here is a SKILL.md rule; entry rows carry a stamp, and the
sweep re-reads their sources (bidirectional: rows get re-stamped, demoted, or
retired as vendor docs change). Annex entries survive any `publisher_type`
flip. Each row: advice — scope — stamp — churn note.

As-of date of this annex: **2026-12-22** (all stamps verified this date;
sweep interval 14d for `vendor_doc_hub` rows, 30d otherwise).

## Structural conventions

- XML tag structuring — Anthropic-preferred ("helps parse complex prompts
  unambiguously"); OpenAI endorses a Markdown + XML combination for section
  boundaries; Google leans Markdown/plain delimiters — so "use structured
  delimiters" is universal (techniques.md §7) but *which* convention is a
  vendor choice. [https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]
  Churn note: vendor doc hubs rewrite these conventions per generation.
- Developer-message section order Identity → Instructions → Examples →
  Context is an OpenAI-authored convention; optimal order "may vary by which
  model you are using" in their own words. [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

## Model-type & generation behavior

- Reasoning-class models take high-level goals ("senior co-worker");
  instruction-following GPT-class models want explicit step detail ("junior
  co-worker") — prompting style should match model *type*. [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]
  Churn note: the CoT-value flip for reasoning models is the canonical
  example of generation-bound advice; never promote CoT value claims to
  SKILL.md rules.
- "think step by step" / "be thorough" are ordinary prompt text, not magic
  keywords; depth-of-effort is a harness/model parameter, and keyword-based
  thinking prompts were workarounds models have outgrown. [https://code.claude.com/docs/en/best-practices · accessed 2026-12-22]
- Default-to-action: current agentic harnesses implement rather than merely
  suggest by default; explicit implement-not-suggest clauses survive only on
  surfaces that still drift to advisory mode. [https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22] · [https://code.claude.com/docs/en/best-practices · accessed 2026-12-22]
  Churn note: v1.0.1's `default_to_action` block came from an earlier era;
  kept here with its date instead of as a rule.
- Long-form data placement (long documents at the top, above the query) is
  vendor long-context guidance whose optimal placement moves with model
  generations — re-verify per model before adopting. [https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22]
- Prefilled assistant responses to force formats are deprecated by that
  vendor in favor of schema-constrained outputs; classify via tools/enum
  instead. [https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22]

## Vendor features & syntax (never in rule prose)

- `@` file references, `/verify`-style commands, memory/convention files,
  output styles, plan mode, subagents, worktree-parallel sessions: harness
  affordances of one agentic CLI; intent generalizes (attach artifacts, keep
  an independent reviewer) but syntax must not leak into prompts meant to be
  portable. [https://code.claude.com/docs/en/common-workflows · accessed 2026-12-22]
- Completion-prefix steering (answer prefix after "Output:") and
  schema-constrained JSON APIs are Gemini API features. [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]
- Structured Outputs / schema-constrained decoding as the durable way to
  enforce JSON: vendor feature, not a prompting rule. [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]
- Prompt-caching layout (stable shared prefix first, varying context last) is
  an OpenAI serving optimization that constrains section order — cost-side,
  not quality-side. [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]
- Pinned model snapshots + eval suites before upgrading: production-vendor
  practice for prompt regression. [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

## Provenance

- Vendor/model claims live only here (and in citation URLs); the checker reads
  vendor tokens in entry prose only within this file. Do-not-cite policy: see
  source-allowlist.md (token-free by rule).
