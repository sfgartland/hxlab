---
kind: spec
status: active
created: 2026-12-06
verified: 2026-12-09
by: migrated
migrated-from: docs/superpowers/specs/2026-12-06-resolution-store-design.md
---

# Resolution store: keep, reuse and share agent work

## Why

Agent conflict resolutions cost $0.10–0.60 each, and one `next` run spends $15–20. Today they live in
git's rr-cache (exact-text matches only, invisible, pruned after 60 days) and in merge commits that no
ref holds once a run fails. When upstream moves or the stack order changes, the conflict text changes,
rerere misses, and the agent is paid again for work it already did. The user wants that work kept,
reused when code moves, and shareable, so the store makes hxlab useful to others.

## Goals

- Every accepted agent resolution (conflict merge or compile fix) is recorded the moment it is
  accepted, independent of whether the run later succeeds.
- Reuse in order: exact rerere replay -> carry the earlier resolution onto the new head with a 3-way
  merge (no agent) -> agent call that is shown the earlier resolution and its rationale.
- Shareable: `hxlab store push <remote>` / `hxlab store pull <remote>` against any Helix fork.
- Readable: each resolution has a diff, metadata and the agent's rationale as plain files.
- Port the work already done: recorded merges still in the repo (reachable or dangling), the
  rationale notes in `resolutions/`, and the rr-cache.

Non-goals: a server, a web UI, automatic pushing, sharing approvals (each user still approves
sensitive PRs and forks themselves).
Anti-goals: replaying a resolution that was made for a different PR head (unreviewed code would ride
along); a replay that bypasses the agent-lines cap or the sensitive-path check.

## Approaches

- A. Plain files only (patch + meta + rationale). Readable, but a 3-way replay needs the exact
  pre-image blobs, which live in the author's local stack; other users would fall back to fuzzy patching.
- B. Git commits only, under `refs/resolutions/...` in a Helix fork. Most reliable replay for anyone,
  captures edits outside conflict hunks and compile fixes; not readable without git.
- **C. Both (chosen).** B's commits are authoritative and drive replay; a readable tree is generated
  from them on a `main` branch in the same repo. The files are always regenerated, never edited, so
  they cannot drift.

## Design

**Where.** Inside hxlab's existing bare clone (`helix.git`), so no objects are duplicated:
- `refs/resolutions/<pr>/<id>`: the resolved merge commit `M` (parents: stack head `H`, PR head `P`),
  or for a compile fix the fix commit `F` (parent: the merge it fixes). `<id>` is `M`'s short sha.
- `refs/hxlab/store`: a commit whose tree is the readable index, built with plumbing (no worktree):
  - `README.md`: what this is, how to use it, a table of PRs with resolution counts.
  - `resolutions/<pr>/<id>/meta.toml`: pr, title, kind (conflict|compile), pr_sha, onto, upstream
    (merge-base of `H` and master), files, agent_lines, cost_usd, source (agent|ported|pulled), created.
  - `resolutions/<pr>/<id>/resolution.diff`: `git show --cc` of `M` (only what neither side had), or
    the plain diff of `F`.
  - `resolutions/<pr>/<id>/rationale.md`: the agent's explanation.
  - `rerere/`: a copy of rr-cache (preimage/postimage per conflict hash; portable as is).
- Metadata is also kept locally in `store.json` (pr -> list of records) so lookups need no git calls.

**Recording.** `stack._merge_with_resolution` records `M` after an agent resolution is accepted (it
passed markers, cap and sensitive-path checks). `stack._try_fix` records `F` after a fix passes the
check. The rationale comes from the agent result. Recording is a ref update plus a json write, so a
crash or failed build later in the run loses nothing.

**Replay (no agent).** In `build_stack`, when `merge-tree(head, P)` conflicts: for each recorded
conflict resolution of this PR whose `pr_sha == P`, newest first, run
`git merge-tree --write-tree --merge-base=H0 head M0`. If clean, commit that tree with parents
`[head, P]`. The usual checks apply (agent lines vs cap, sensitive paths); the line count is measured
the same way as for agent merges. Compile fixes replay the same way onto the bisected commit in
`verify`, and must pass the check. Records whose `pr_sha` differs are never replayed, only used as hints.

**Hint.** If replay fails, the agent prompt gets the previous resolution diff (truncated to ~4k chars)
and rationale for the same PR, marked as earlier work on an older base to adapt, not copy.

**Sharing.** `hxlab store push <remote>` pushes `refs/resolutions/*` and `refs/hxlab/store:main`.
`hxlab store pull <remote>` fetches them, rebuilds `store.json` from the fetched `meta.toml` files
(source=pulled), and merges the remote's `rerere/` into rr-cache. Pulled resolutions replay only
under the same rule (`pr_sha` match) and the same checks; PR approval stays local.

**Port.** `hxlab store import` scans `merge #N` commits reachable from `refs/hxlab/*` and dangling
ones (`git fsck --unreachable`), keeps those whose parents conflict in `merge-tree`, records them
(source=ported), attaches the closest-in-time rationale note for that PR from `resolutions/*/*.md`,
and copies rr-cache into the index. Found 185 such merges for 104 PRs on 2026-12-06.

**Side fixes.**
- A `cargo fetch` failing with a version-resolution error (`failed to select a version`) is a broken
  build, not a temporary fetch failure: it goes through bisect/fix instead of aborting the channel.
- Raise `gc.rerereResolved`/`gc.rerereUnresolved` so rr-cache entries are not pruned.

## Left to the builder

CLI wording, exact meta fields beyond the list above, how many records to try per PR (3 is fine).
