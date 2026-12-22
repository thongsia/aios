# Harvest — The Prompt Report (arXiv 2406.06608)

- URL: https://arxiv.org/abs/2406.06608
- Allow-list row: 8 · publisher_type: academic
- Accessed: 2026-12-22 (run docs/ abstract cache; HTML v6 fetched live for
  vocabulary and taxonomy section headings)

## Findings

- Schulhoff et al., v6 2025-02-26. Vocabulary of 33 terms, taxonomy of 58
  text prompting techniques, 40 other-modality techniques; PRISMA-style
  systematic review; scope limited to prefix, hard (discrete), task-agnostic
  prompts.
- Prompt components (terminology §1.2.1): **directive**, **examples**
  (exemplars/shots), **output formatting**, **style instructions**, **role**
  (persona), **additional information**; plus **prompt chain**, **prompting
  technique**, **prompt engineering**, **prompt template**, **exemplar**.
  The naming backbone for references/techniques.md.
- Taxonomy families verified in HTML v6 headings: In-Context Learning
  (few-shot design decisions: exemplar quantity, ordering, label distribution,
  label quality, format, similarity; KNN, Vote-K, SG-ICL, prompt mining),
  Zero-shot techniques (role, style, emotion prompting; S2A, RaR, RE2,
  Self-Ask), Thought generation (Zero/Few-Shot CoT, Step-Back, Analogical,
  Tab-CoT, Auto-CoT, Memory-of-Thought, Contrastive CoT), Decomposition
  (Least-to-Most, DECOMP, Plan-and-Solve, Tree of Thoughts, Skeleton-of-Thought,
  Faithful CoT), Structured reasoning (Self-Consistency, Universal
  Self-Consistency, RCoT), Prompt engineering (Meta Prompting, APE).
- Cautions it raises that vendor docs do not: structuring outputs can hurt on
  some tasks (disputed); anthropomorphic "think" language should be used
  carefully — both keep CoT/structure claims out of SKILL.md's universal set.
- Authors maintain a living term/technique list (LearnPrompting.org) —
  precedent for this skill's dated-harvest design.

## Stamp provenance

- references/techniques.md: every entry name; SKILL.md academic-basis stamps on
  R1, R6, R9, R11.

## Off-list contextual cites

- learnprompting.org (maintained list, linked from paper; not stamped).
