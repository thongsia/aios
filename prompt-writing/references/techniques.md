# Techniques — catalogue named by The Prompt Report's taxonomy

Names follow the 58-technique taxonomy and 33-term vocabulary of The Prompt
Report (row 8). Entry = name, one-line use, and stamps. Universal-tier
evidence only here: vendor/per-generation behavior routes to
references/vendor-annex.md. A stamp is an allow-listed URL plus the separator
`· accessed` and its date, in brackets; rows resolve via
references/source-allowlist.md. Do-not-cite: the arXiv paper the run's
researcher flagged (see source-allowlist.md) is off-limits everywhere.

## 1. Prompt anatomy (vocabulary, §1.2.1)

- **Directive** — the core intent, as instruction or question.
- **Exemplars (shots)** — demonstrations of the task being done.
- **Output formatting / style instructions** — structure vs tone/genre of the
  wanted answer.
- **Role (persona)** — persona steering writing and style.
- **Additional information** — supplied facts outside training data ("context"
  is an overloaded word for this).
- **Prompt template / prompt chain** — parameterized prompt; sequence feeding
  each output into the next template.
- Basis for SKILL.md's anatomy rule. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

## 2. In-Context Learning (few-shot family)

- **Few-shot prompting** — steer a task with a handful of input/output
  examples instead of fine-tuning. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]
- **Exemplar design decisions** — quantity, ordering, label distribution,
  label quality, format, similarity to the test input; keep example format
  identical to the wanted output format. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]
- **KNN / Vote-K / SG-ICL / prompt mining** — automated exemplar selection;
  reach for these when hand-picked examples plateau. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]

## 3. Zero-shot techniques

- **Role prompting** — name the persona/expertise in the instructions. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22]
- **Style prompting** — specify tone/genre/register (distinct from structural
  format). [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]
- **Emotion prompting** — affective statements; treat as experimental,
  evidence base is thin and dated. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
- **Rephrase-and-Respond / Re-reading / Self-Ask / S2A** — transform or
  re-attend to the input before answering; use when misread instructions
  dominate failures. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]

## 4. Thought generation (CoT family)

- **Chain-of-Thought (zero-/few-shot)** — elicit intermediate reasoning steps;
  strongest on math/symbolic reasoning. Effect is model-generation dependent
  (reasoning-model flip): value judgments live in vendor-annex.md. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
- **Step-Back / Analogical / Tab-CoT / Auto-CoT / Memory-of-Thought** —
  variants that abstract first, prime with analogous problems, tabulate, or
  auto-build exemplar chains. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
- **Contrastive CoT** — include wrong-then-corrected reasoning to prune error
  paths. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]

## 5. Decomposition family

- **Least-to-Most** — solve easiest subproblem first, feed forward. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
- **Plan-and-Solve** — devise a plan, then execute it stepwise. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]
- **Decomposed prompting (DECOMP)** — split into sub-problems routed to
  separate prompts/functions. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
- **Tree of Thoughts** — branch, evaluate, continue promising steps; for
  search/planning tasks. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
- **Skeleton-of-Thought** — outline sub-answers, expand (parallelizable). [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
- **Prompt chaining** — sequence templates, each output parameterizing the
  next. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]

## 6. Structured reasoning / verification family

- **Self-Consistency / Universal Self-Consistency** — sample diverse paths,
  majority-select (programmatically or by model). [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
- **Reversing CoT (RCoT)** — reconstruct the question from the answer to
  validate. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22]
- These generalize into SKILL.md's verification rule: ask the prompt for an
  independent check (test, build, compare, verify), not an opinion of
  correctness. [https://code.claude.com/docs/en/prompt-library · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]

## 7. Prompt-engineering techniques (iterating on prompts)

- **Meta prompting** — ask a model to generate or improve the prompt itself;
  seed from a template, keep human review before adoption. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://docs.claude.com/en/docs/build-with-claude/prompt-engineering/overview · accessed 2026-12-22]
- **Automatic Prompt Engineer (APE) / optimization loops** — search candidate
  prompts against scores; needs the eval suite from SKILL.md R12 first. [https://arxiv.org/abs/2406.06608 · accessed 2026-12-22] · [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22]
- **Structured delimiters** — separate sections so parts are unambiguous
  (vendor flavor choices in vendor-annex.md). [https://platform.openai.com/docs/guides/prompt-engineering · accessed 2026-12-22] · [https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22]

## 8. Grounding family

- **Quote-first answering** — extract supporting quotes, then answer from
  them; the cheap hallucination brake for long-context tasks. [https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices · accessed 2026-12-22] · [https://ai.google.dev/gemini-api/docs/prompting-strategies · accessed 2026-12-22]

## Choosing

Pick by failure signature; every technique earns its place only against a
measured baseline (SKILL.md R12). New candidate techniques enter via the
learning loop (references/learning-loop.md), stamped, never appended ad hoc.
