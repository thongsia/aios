# Research-notes capture (no run workspace)

Billy's study-repo conventions applied when the user asks to capture interactive research notes — a research conversation, a web-research deliverable — into a new private repo "in Billy's style". No Kakis run produced the content; there is no run workspace to stage from.

## What stays unchanged

Everything from the main SKILL.md except the run-dependent steps: local clone at `~/workspace/<name>` with a fresh `git init -b main`; the layout; the README conventions and the `verify_readme_labels.py` gate; the tilde sweep; the credential sweep; the size gate; the curated `.gitignore`; the single squashed commit; the private repo under `thongsia`; `gh repo create --source=. --push`; authenticated post-push verification (the private-404 trap applies in full).

## What changes

- **Step 1 (identify the run): N/A.** The content is the conversation's deliverable. Do not scan `kakis-runs/`, do not pick a "most recent run", and never fabricate a run workspace to force Step 8 to work.
- **Step 2 (naming): the user's phrasing wins** over the run-slug rule. Kebab-case the name the user gave; verify availability with `gh repo view thongsia/<name>` (404 = free).
- **Step 3 (staging): map research deliverables by role** (there is no run-workspace table):
  - Full research report (self-contained prose, every claim attributed to a fetched source) → `docs/REPORT.md`
  - Machine-readable matrices / catalogues → `tables/*.csv`
  - Source fetch log (URL, access date, method: full fetch vs snippet, which report sections it supports) + sha256 file inventory → `verification/` (`sources.md`, `file_inventory.txt`)
  - Distilled session trail (question sequence, sources consulted per question, gates run) → `pipeline/research_log.md` — the artifact trail IS the pipeline record
  - No `src/`, no `charts/`, no `data/`: never create empty dirs, never fabricate pipeline code or figures.
  - `pipeline/research_log.md` is a DISTILLED trail, not a verbatim chat transcript.
  - The file inventory enumerates every staged file (tab-separated: path, sha256, size_bytes, role); it excludes itself and says so.
- **Step 8 (record in run state): N/A.** No `kakis_state.json`, no `notification.log`, no `kakis_export.py` — skip all three without fabricating, and say so in one line in the report to the user. The repo itself is the record.

## Descriptor words must match actual contents

The description pattern and commit subject use content words, not fixed boilerplate: no `data/` dir → "(sources, pipeline record, report)", not "(data, …)"; the commit subject becomes "<Title-case name>: report, tables, sources, pipeline record, verification" (swap "data" for "sources"). The descriptor is a promise about contents — copying it verbatim from a precedent repo that had a data dir misdescribes this one.

## Gates for this variant

- Run `verify_readme_labels.py` on BOTH `README.md` and `docs/REPORT.md` — both are presentation documents and both must pass; each numbers its own exhibits from 1, independently of the other (a report's "Table 1" and the README's "Table 1" are different exhibits; in-body references resolve within the same document).
- `docs/REPORT.md` follows the same discipline as the README: top-level sections numbered 1..N (the gate enforces it), tables captioned `**Table N.**` and referenced in-body.
- README and report stand on their own: no conversational residue ("you asked", "we discussed"), no reference to prior analyses; state in the README that the research is agent-executed (no pipeline code; the artifact trail is the pipeline record).
- The source-fetch log is the provenance backbone of a notes capture: every numerical or factual claim in the report attributes to a source listed there, with method and coverage noted per source.

## Pitfalls

- Do not invent a run workspace or a `repo` state block to force Step 8 recording — there is no state to record; skipping is the correct outcome, and the user should be told it was skipped and why.
- Do not stage raw conversation transcripts; stage the distilled trail.
- Do not borrow a precedent repo's description wording verbatim — match the parenthetical to what this repo actually contains.
