---
kind: spec
status: active
created: 2026-12-05
verified: 2026-12-09
by: migrated
migrated-from: docs/superpowers/specs/2026-12-05-hxlab-forks-design.md
---

# hxlab — forks, fork features, and mixes (design addendum)

Date: 2026-12-05. Approved direction from Severin: include popular forks; split big forks into features
treated like PRs (not merged whole); find which mixes of PRs and fork features work together.

## Forks

`forks.toml` (repo default, `~/.config/hxlab/forks.toml` override): `[fork.<name>] url, branch, mode`
where mode is `channel` (build the fork as is) and/or `split` (turn it into feature units).
Seed: `evil` (usagi-flow/evil-helix main), `gj1118` (gj1118/helix master), `driver`
(the-mikedavis/helix driver), `unstable` (Helix-Unstable/helix-unstable unstable).

`hxlab sync` fetches each fork branch to `refs/hxlab/fork/<name>`. Every fork is unreviewed third-party
code: it is used only after `hxlab approve fork:<name>`, which pins its current head
(`[fork]` table in approved.toml). A new push needs re-approval.

## Mode 1: fork channel

Channel `fork-<name>`: root = the approved fork head (no parent), built with the probe (falls back without
it if anchors moved). Switching, rollback, logs and reports work as for any channel.

## Mode 2: fork features as units

`hxlab split <fork>`: one sandboxed agent session (same confinement as the resolver, read-only tools) reads
`git log --no-merges <merge-base>..<fork>` with file stats and returns JSON features:
`{id, title, summary, commits[], competes_with[]}` — `competes_with` names open PRs implementing the same
thing (given a list of open PR titles). hxlab then builds each feature by cherry-picking its commits in
order onto the fork's merge-base with master (no agent); a feature whose commits don't apply alone is
merged into the feature it depends on, or marked `unbuildable`. Each built feature gets a unit id
(`1_000_000 + n`, registered in `units.json` with its label `fork:feature`) and a ref
`refs/hxlab/pr/<id>`, so triage, channels, approval, bisect and reports treat it exactly like a PR. Units
inherit the fork's approval pin (a fork re-approval invalidates its units).

## Mixes

`hxlab mixes [--channel next]` over candidates = units and PRs that merge cleanly into the channel's
parent:
- pairwise textual compatibility: merge-tree of (parent+A) with B;
- competing pairs: same curated group with overlapping files, the same added command names, or a fork
  feature's `competes_with`;
- known build incompatibilities from bisect results (a PR dropped as "breaks build" after another);
- suggested mixes: greedy maximum-weight sets of mutually compatible, non-competing candidates
  (weight = demand + your recorded use), per curated group and overall; `hxlab mixes --apply <n>`
  writes a suggestion into `mine`.

## Not in scope

A GUI channel (Helide-style frontend), merging big forks whole.
