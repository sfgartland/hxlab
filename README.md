# hxlab

A local agent loop that stacks open [Helix](https://github.com/helix-editor/helix) pull requests into
build **channels**, builds them with a small logging probe, and lets you switch between the builds and
daily-drive them. It is an experiment in what an AI integrator can do that `linux-next`'s single human
integrator could not — and every line the agent writes is logged.

Design: `docs/superpowers/specs/2026-12-05-hxlab-design.md`. The survey it grew out of:
`data/survey-2026-12-05/`.

## Install

```sh
uv tool install -e ~/programing_linux/hxlab
hxlab sync --reference ~/programing_linux/helix   # own clone, borrows objects from your checkout
hxlab grammars ~/programing_linux/helix/runtime/grammars   # share compiled grammars (hard links)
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
| `hxlab approve <N>` | review and pin a sensitive PR |

## Privacy

Everything stays on this machine, in `~/.local/state/hxlab/log/YYYY-MM.jsonl`. `HXLAB_LOG` sets the level:
`off`, `crashes`, or `usage` (the shim's default; the binary alone defaults to `crashes`). Recorded:
session start and end, crashes with backtrace, how often each command is used, abnormal exits, your
feedback notes. Never file contents or paths. `hxlab log` shows all of it.
