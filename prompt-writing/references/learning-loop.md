# Learning Loop — operator contract

The self-honing contract for this skill: capture → queue → drain → report.
Field lessons from real sessions are the primary channel; web sweeps only
re-read the allow-list to refresh or challenge already-stamped claims —
session experience is never gated by the source firewall. A test parses the
literal strings below and asserts equality against the script constants;
implementations must never invent thresholds.

## HARD RULES

1. All queue writes (capture, approval flip, inbox ingestion, drain rewrites)
   happen in ONE pinned durable working copy — the canonical checkout
   (`AIOS_CANONICAL_CHECKOUT`, then fixed fallback `~/workspace/refs/aios`);
   never cwd, never a loaded install. Repo identity is verified before any
   write; unresolvable canonical behaves exactly like push failure.
2. One named lock — `aios-canonical-git` — serializes every git write
   sequence on canonical: 4 attempts, exponential backoff 2s→60s, acquired
   once per writer sequence and passed down as already-held context (helpers
   raise on missing/unheld context). Held across git sequences only — never
   across network fetches or agent-judgment work.
3. Sequence numbers are allocated inside the lock from committed tree state
   (max over both queue dirs after in-lock fetch+rebase) and consumed in the
   same atomic commit. No counter files, no pre-lock snapshots.
4. Every queue entry is an immutable content file + mutable status file pair
   keyed by one seq. Foreign-dirty guard: dirty paths are diffed against the
   writer's declared write-set; foreign paths abort the writer touching
   nothing and fire `canonical-foreign-dirty`.
5. Every non-fatal failure (unresolvable canonical, lock exhaustion,
   foreign-dirty abort, push failure) drops the full content+status payload
   with a unique capture_id into `~/.hermes/prompt-writing-inbox/`; nightly
   ingestion dedupes by capture_id and deletes only after its ingest commit
   lands.
6. Rebase conflicts: abort, keep local commits, never force-reset or
   force-push, skip install sync that fire, fire `canonical-divergence`
   escalated to the owner. Owner-tier resolves.
7. Every promotion bumps the skill version (patch/minor/major by scope) and
   fully reconciles README (version row, tree entry, scripts inventory) in
   the same commit. Consolidation is rewrite-from-findings, never
   append-to-old-text; lessons enter as positive requirements.
8. After every real prompt-writing session: run the capture helper with the
   session/run reference and the lesson, or explicitly state "nothing learned
   this session". Silence is not a valid end to a session.
9. Push-ahead before install sync: canonical's ahead-of-origin queue commits
   ship FIRST — push, or rebase-then-push under the same lock and the 4-attempt
   2s→60s retry — and a failed ff-only install sync never stops that push nor
   delays a capture. Only a genuine rebase conflict stops it, then rule 6
   applies unchanged: abort, keep local commits, never force-reset or
   force-push, do NOT sync installs that fire, fire `canonical-divergence`
   escalated to the owner (owner-tier resolves).

## Fixed health constants (literal strings; test-asserted)

| constant | value |
|---|---|
| SKILL.md line budget | 220 |
| each references file | 150 |
| stale queue | >7 days |
| approved-unapplied | >24h |
| budget headroom alert | >90% |
| lock name | aios-canonical-git |
| inbox | ~/.hermes/prompt-writing-inbox/ |
| push/lock retry attempts | 4 (backoff 2s→60s) |
| sweep interval vendor_doc_hub | 14 days |
| sweep interval default | 30 days |
| sweep interval academic | 90 days |

Queue statuses (fixed enum): queued, approved-pending-apply, escalated-cap,
applied, rejected, escalated. Escalated is a non-terminal hold: every fire
re-admits all non-terminal entries; escalation auto-resumes.

Named health signals (report/escalate class, never block capture or
autonomous apply): `canonical-foreign-dirty`, `canonical-divergence`.

## Statuses, tiers, and autonomy

- Two-tier promotion: reference/annex entries apply autonomously when every
  admission check passes — dated allow-listed stamp, positive phrasing,
  fresh-context dedup/contradiction judgment against the target file, target
  under its line budget.
- SKILL.md rule changes, allow-list edits, and budget/structure changes are
  owner-tier via the existing Telegram gate; the nightly is the named applier
  within 24h of the kept reply-time stamp (approved-unapplied breach).
- First responder flips queued → approved-pending-apply exactly once; late
  or duplicate flips are no-ops keeping the first stamp.
- Cap-blocked applications take `escalated-cap`; the named unblock is an
  owner-approved split/rotate of the over-cap file within its class, applied
  by the next drain's admission re-run.
- Universal SKILL.md claims require two independent registrable domains or
  one academic-basis row; reference rows rest on one stamped row.

## Watermark windowing (sweeps)

- Each allow-list row carries a watermark: the last sweep timestamp. A sweep
  re-reads only material **published or revised after** the row's watermark,
  behind the watermark cursor — never a free crawl of the web.
- Sweep intervals key on `publisher_type` (14d/30d/90d above); per-source
  override via owner-tier note.
- Sweep is bidirectional: re-reading a source queues new candidates **and**
  revision candidates (re-stamp, demote-to-annex, retire-proposal) for every
  entry stamped from it whose guidance changed, went unreachable, or was
  retired. Revisions are handled at their target file's tier (retiring a
  SKILL.md rule is owner-tier) and counted as revised.
- A publisher_type flip queues the owner-tier row edit plus tier-routed
  per-stamped-entry revisions (annex survives any flip).

## Report-on-idle

- The weekly job (`prompt-writing-weekly`, felix cron — weekly cadence, scheduled away from the
  01:00 kakis nightly; the hour binding lives in the cron job entry) writes a
  report **every fire, including idle ones**: last drain vs schedule,
  captured/drained/promoted/revised/pending/rejected/cap-escalated counts,
  per-file budget utilization, install-drift status, per-source last-sweep
  date.
- A missing report is itself an unhealthy signal surfaced to the owner.
- Ship mode additionally asserts every install clean and at origin/master.

## Do-not-cite

The run's researcher flagged one 2023 arXiv paper as unrelated to prompting;
it must never be cited by this skill's files. The literal ID lives only in
`scripts/check_skill.py` (exact-file test exemption on the ban assertion
alone); this contract, SKILL.md, and every reference name the ban without the
ID.
