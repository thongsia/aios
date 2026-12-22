# Harvest — Google Gemini: Prompt design strategies

- URL: https://ai.google.dev/gemini-api/docs/prompting-strategies
- Allow-list row: 5 · publisher_type: vendor_doc_hub
- Accessed: 2026-12-22 (live fetch; page footer self-reports "Last updated 2026-10-13 UTC")

## Findings

- "Clear and specific instructions": questions, tasks, entity, and completion
  input types; specificity is the primary customization lever.
- "Constraints": tell the model what to do and what not to do; length and
  scope constraints stated explicitly.
- "Response format": constrain length units (word/sentence/paragraph), format
  via system instruction; JSON-style completion prefixes steer structure
  (vendor feature; structured-output API is the durable path → annex).
- "Zero-shot vs few-shot prompts" with "Optimal number of examples" and
  "Consistent formatting": few-shot examples must be diverse and formatted
  identically to the wanted output.
- "Add context": supply information the model cannot know; examples plus
  context beat re-describing them.
- "Break down prompts into components" and "Chain prompts" for multi-step
  tasks — independent corroboration of decomposition (techniques.md
  Decomposition family).
- "Prompt iteration strategies", "Fallback responses", "Grounding and code
  execution": iterate against model outputs, define graceful fallbacks, ground
  answers in retrieved/executed evidence.
- Gemini-3 and agentic sections are model-generation-specific → quarantined
  out of universal claims (annex/harvest only).

## Stamp provenance

- SKILL.md rules: R1 (anatomy via input-type + constraint + format framing),
  R7 (format), R8 (clarity), R9 (decomposition), R10 (grounding), R6 (examples,
  optimal-number), R3 (iteration/checks).
- vendor-annex.md: completion-prefix JSON, Gemini-3 tips, agentic system
  template.

## Off-list contextual cites

- ai.google.dev structured-output and prompt-gallery pages (linked from page).
