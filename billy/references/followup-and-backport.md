# Follow-up and convention backport playbook

Deep procedures behind Billy's two post-upload pitfalls. SKILL.md carries the standing rules; this file is the how-to when you are actually running a follow-up round or a multi-repo backport.

## Follow-up changes after upload

Later user corrections are pushed as new commits to the SAME repo from `local_clone` (rebase onto `origin/main` if the user committed themselves; never force-push). Never create a second repo for the same study.

Edit surface decision:
- If a README staging/generation script owns the README prose (check the run workspace, e.g. `WS/stage_readme.py`, and `~/.hermes/cache/scratch/`), it is the single source of truth: apply every prose edit to the script and re-run it. Direct patches to the clone's README are silently clobbered the next time the script regenerates — that is the mechanism; a regenerated README is the clone's only legitimate source. Keep any such script in the run workspace, not just in scratch (scratch is pruned after 24h).
- If no generator owns the prose, the no-hand-edit rule does not apply: edit the clone's README and push a follow-up commit, then verify the served label count.

After every follow-up commit:
1. Byte-compare the served files against local: `gh api repos/<o>/<r>/contents/<path> --jq .content | base64 -d | cmp - <local>`.
2. Bump `repo.commit` in `kakis_state.json` (atomic tmp + rename, as in the initial upload).
3. Best-effort re-run `kakis_export.py` — the review loop runs many small rounds and each round needs the same verification, not just the first upload. The mirrored run doc does NOT carry the `repo` block (exporter run-doc fields are run metadata + artifact/call counts only), so a commit-only bump needs no re-export — local state is canonical; skip the (possibly heavy/OOM-kill) export there.

Redelivered requests: if the same edit request arrives twice (messaging platforms redeliver), do not re-apply blindly — verify state first (grep the clone for the target sentence, check `git log -1` and the remote tip). If the edit is already pushed, report "already done" with the commit instead of making a duplicate change.

## Convention backport across study repos

When the user wants a presentation change applied to "my other recent kakis studies":

1. Enumerate with `gh repo list thongsia`.
2. Fetch each README via `gh api -H "Accept: application/vnd.github.raw+json" repos/thongsia/<r>/contents/README.md` and grep for the old text (404 = run not published, skip).
3. For each hit, decide the edit surface first: a README generator owns the prose (run workspace top-level `*.py`, e.g. `stage_readme.py`, or the repo's `src/`) → patch the generator and rebuild; no generator → the no-hand-edit rule does not apply — patch the clone and push (see above).
4. Renaming a section heading must also update its TOC label and anchor in the same commit.
5. A repo with no run workspace (pre-kakis study, e.g. the public `coe-ev-rebate-analysis`) is outside the stated scope — list it as a candidate and let the user decide; if included, treat it as a plain clone edit (no state/mirror sync has a workspace to point at).
