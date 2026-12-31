# hxlab

A local agent loop that stacks open [Helix](https://github.com/helix-editor/helix) pull requests into
build **channels**, builds them with a small logging probe, and lets you switch between the builds and
daily-drive them. It is an experiment in what an AI integrator can do that `linux-next`'s single human
integrator could not — and every line the agent writes is logged.

Design: `docs/specs/2026-12-05-hxlab-design.md`. The survey it grew out of:
`data/survey-2026-12-05/`.

## Install

```sh
git clone https://github.com/sfgartland/hxlab && uv tool install -e ./hxlab
hxlab sync --reference ~/src/helix   # own clone, borrows objects from your checkout
hxlab grammars ~/src/helix/runtime/grammars   # share compiled grammars (hard links)
hxlab up fixes next
hxlab use next
```

`hxlab use` writes a shim at `~/.local/share/hxlab/bin/hx` that starts the active build. hxlab never
edits your shell config; to make it your `hx`, add for example

```sh
alias hx=~/.local/share/hxlab/bin/hx
```

Personal runtime overrides (your markdown queries, for instance) go in `~/.config/helix/runtime/`,
which every Helix build reads before its own runtime.

## Channels

```
stable    latest upstream release tag
master    upstream master
 └ fixes   + bug fixes, language and theme PRs             strict
    └ next  + ready/core features and safe uncurated ones   adaptive
       ├ edge     + stretch, behaviour changes              liberal
       ├ steel    + Steel plugin system (#8675)             adaptive
       └ writing  + spellcheck, semantic tokens, folding…   adaptive
mine      your own: a parent plus/minus PRs                 adaptive
pr-N      master + one PR                                   strict
```

Edit `~/.config/hxlab/channels.toml` to override (same format as `channels.toml` here) and
`~/.config/hxlab/tiers.toml` to change curated verdicts, then `hxlab triage`.

**Policies** limit what the resolver agent may write per PR: strict 0 lines (conflicting or breaking PRs
are dropped), adaptive 60 (resolve conflicts, fix breakage the merge caused), liberal 400 (port stale
PRs). Agent-written lines are counted from the merge commit and recorded in each build's manifest; the
agent's reasoning is in `~/.local/share/hxlab/resolutions/`.

**Sensitive PRs** (touching `Cargo.toml`, `build.rs`, `rust-toolchain.toml`, or adding process,
socket or sudo code) only enter a channel after `hxlab approve <N>`, which shows those changes and pins
the PR's current commit. A new push needs a new approval. Steel, for example: `hxlab approve 8675`.

cargo runs in `bwrap` with the network off (after `cargo fetch`) and your home read-only, so PR build
scripts can only write to the worktree and the build cache. Running a build still runs its code.

## Commands

| | |
|---|---|
| `hxlab sync` | fetch master and every open PR, triage them |
| `hxlab stack <ch>` | stack a channel (and its parents) and check that it builds; bisects to drop or fix breakers |
| `hxlab build <ch>` / `hxlab up [ch…]` | build and install (last 3 builds kept) |
| `hxlab list` / `use <ch>[@build]` / `run <ch> -- args` | switch, roll back, try once |
| `hxlab log` / `report` / `whatsnew <ch>` | what was recorded, per channel and per PR; what changed |
| `hxlab feedback "…"` | a note about the active build (inside Helix: `:sh hxlab feedback "…"`) |
| `hxlab approve <N> … fork:<name>` | review and pin sensitive PRs or forks |
| `hxlab channels` / `forks` | every channel / fork with its state |
| `hxlab split <fork>` | turn a fork into PR-like feature units |
| `hxlab mixes [--judge] [--apply]` | which PRs and fork features work together |

## Forks

`forks.toml` lists forks hxlab follows (evil-helix, gj1118, a maintainer's `driver` branch,
helix-unstable). Forks are unreviewed code: `hxlab approve fork:<name>` pins one head.

- **As a channel:** `hxlab build fork-gj1118` builds the fork as it is, with the probe.
- **As features:** `hxlab split gj1118` asks the agent (one sandboxed call, no tools) to group the fork's
  commits into features, flags features that compete with open PRs, and cherry-picks each feature onto
  upstream. Each feature becomes a unit (#1000001…) that behaves like a PR: `edge` takes them all, and any
  channel can name them in `prs`.
- `hxlab forks` shows approval state and unit counts.

## Mixes

`hxlab mixes` tests which curated PRs and fork features go together on master: every pair is test-merged,
duplicates are detected (same new command, fork hints, or `--judge`: one agent call on pairs that touch
the same area), PRs built on other PRs are kept together, and your own recorded use outweighs community
demand. It prints a suggested mix, the duplicates it kept one of, and the conflicts the agent would
resolve. `hxlab mixes --apply` writes the mix into channel `mine`; `--on next` mixes on top of a channel.

## Resolution store

Every conflict resolution and build fix the agent makes is kept the moment it is accepted, as a commit
under `refs/resolutions/<pr>/<id>` in hxlab's clone, with its explanation and cost. When the same PR
head conflicts again, even after upstream moved or the stack order changed, hxlab first merges the
earlier resolution onto the new stack with git's 3-way merge (no agent call); only if that conflicts
does it ask the agent, showing it the earlier resolution to adapt. Replays get the same checks as new
resolutions (size cap, sensitive paths, the build). A resolution made for an older PR head is never
replayed, only shown as a hint.

- `hxlab store`: how many resolutions are recorded and what they cost.
- `hxlab store show <pr>`: a PR's resolutions with explanations and diffs.
- `hxlab store import`: record resolutions left by runs from before the store existed.
- `hxlab store push <remote>` / `hxlab store pull <remote>`: share through any Helix fork. Push
  publishes `refs/resolutions/*` and a readable index (README, per-resolution `meta.toml`,
  `resolution.diff`, `rationale.md`, and the rerere records) as the fork's `main` branch.

## Privacy

Everything stays on this machine, in `~/.local/state/hxlab/log/YYYY-MM.jsonl`. `HXLAB_LOG` sets the level:
`off`, `crashes`, or `usage` (the shim's default; the binary alone defaults to `crashes`). Recorded:
session start and end, crashes with backtrace, how often each command is used, abnormal exits, your
feedback notes. Never file contents or paths. `hxlab log` shows all of it.

## Licence

MIT, see `LICENSE`. It covers hxlab itself. The survey in `data/` quotes pull requests and reviews from Helix's GitHub page; those
texts belong to their authors, and Helix has its own licence (MPL-2.0).
