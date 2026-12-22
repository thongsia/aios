# Queue layout — prompt-writing self-honing loop

One pinned durable location for all queue entries: the **canonical checkout**
(`AIOS_CANONICAL_CHECKOUT`, then fixed fallback `~/workspace/refs/aios`; never
cwd, never a loaded install). Every queue write — capture, approval flip,
inbox ingestion, drain status rewrite — executes **only** through
`prompt-writing/scripts/canonical_git.py` inside the single named lock
`aios-canonical-git`. No other code runs git on canonical; no counter files,
no pre-lock snapshots, no nightly-only seq counters.

## Entry pair (one entry = two files, keyed by one seq)

| file | path | mutability |
|---|---|---|
| content | `prompt-writing/queue/captures/<seq6>-content.md` | **immutable** once committed — never rewritten; a correction allocates a new seq |
| status | `prompt-writing/queue/status/<seq6>-status.json` | separately written; the only mutable half of the pair |

- `<seq6>` is the sequence number zero-padded to 6 digits (`000007`), identical
  in both files. The dirs are the "both queue dirs" of the operator contract.
- Status JSON carries at least `{"seq": <int>, "status": "<enum>",
  "updated_at_utc": "<ISO8601>"}` plus writer-defined fields (`capture_id`,
  `approval`, `reason`, ...). `canonical_git.py` validates the enum and
  auto-stamps `updated_at_utc`.

## Seq allocation (hard rule)

`seq = 1 + max(committed seq over BOTH queue dirs)`, computed **inside the
held `aios-canonical-git` lock, after an in-lock fetch+rebase**, against
**committed tree state** (`git ls-tree HEAD`, never the working tree, never a
pre-lock snapshot), and **consumed in the same atomic commit** that writes the
content+status pair. Concurrent captures therefore land exactly once as
distinct pairs (each next writer sees the previous entry committed before it
allocates). Allocation + `write_entry` + `commit_and_push` all happen in one
writer sequence opened by `begin_writer_sequence(...)`.

## Status enum (fixed) and transitions

`queued`, `approved-pending-apply`, `escalated-cap`, `applied`, `rejected`,
`escalated` — enforced by `STATUS_TRANSITIONS` in `canonical_git.py`;
illegal transitions raise `InvalidStatusTransitionError` and write nothing.

| from → allowed to |
|---|
| queued → approved-pending-apply · applied · rejected · escalated · escalated-cap (self-ok, idempotent re-admit) |
| approved-pending-apply → applied · rejected · escalated · escalated-cap (self-ok; **never back to queued** — first responder flips exactly once) |
| escalated-cap → queued · approved-pending-apply · applied · rejected · escalated (self-ok; owner-approved split/rotate lets the next drain's admission re-run advance it) |
| escalated → queued · approved-pending-apply · applied · rejected · escalated-cap (self-ok; **non-terminal hold** — every fire re-admits all non-terminal entries, escalation auto-resumes) |
| applied, rejected → ∅ (terminal) |

Non-terminal: `queued`, `approved-pending-apply`, `escalated-cap`,
`escalated` (re-admitted every fire via
`WriterSession.read_non_terminal()`). Terminal: `applied`, `rejected`.

## Failure sink

Every terminal failure (`canonical-unresolvable`, `lock-exhausted`,
`canonical-foreign-dirty`, `canonical-divergence`, `push-failed`) drops the
complete payload as JSON with a unique `capture_id` into
`~/.hermes/prompt-writing-inbox/` and exits non-fatally. Nightly ingestion
dedupes by `capture_id` and deletes a drop only after its ingest commit lands.

## Using it from other scripts

```python
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import canonical_git as cg

with cg.begin_writer_sequence(["prompt-writing/references/pitfalls.md"]) as s:
    seq = s.allocate_seq()                      # in-lock, post-sync, committed state
    cpath, spath = s.write_entry(seq, "# lesson\n", {"status": "queued"})
    s.commit_and_push("prompt-writing: capture " + str(seq), [cpath, spath])
```

Declared write-set = repo-relative paths (or `dir/` prefixes) this sequence
owns; the two queue dirs are always included automatically. Any dirty path
outside it aborts the writer touching nothing and fires
`canonical-foreign-dirty`. Read-only diagnostics need no lock:
`canonical_git.py resolve | queue-list | probe | selftest`.
