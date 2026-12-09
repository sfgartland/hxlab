---
kind: spec
status: active
created: 2026-12-05
verified: 2026-12-09
by: migrated
migrated-from: docs/superpowers/specs/2026-12-05-hxlab-design.md
---

# hxlab — design

Date: 2026-12-05. Status: approved direction (option A, local proof of concept); details below marked
*(call)* were settled by Claude after Severin asked it to proceed autonomously.

## Intent

Helix has ~650 open pull requests and a maintainer team with little review bandwidth (see
`data/survey-2026-12-05/`). hxlab is a local agent loop that follows the PRs, stacks them into build
**channels**, builds them, and lets Severin switch between the builds and daily-drive them. The builds
record crashes and feature use locally, so it becomes visible which PRs are stable and used.

It is also an experiment in AI-assisted development: an agent takes the integrator role that
`linux-next` gave one person for 18 years, and every line the agent writes is logged and measured.

## Goals

1. Channels rebuilt from current upstream on demand or on a timer, reproducibly (each build has a manifest).
2. A switcher inside hxlab: `hxlab list`, `hxlab use <channel>[@build]`, `hxlab run <channel> -- args`.
3. Builds safe enough to daily-drive: rollback to earlier builds, config check before switching.
4. Local logging in every build: crashes (with backtrace) and command use, attributed to PRs.
5. Feedback: `hxlab feedback`, `hxlab log`, `hxlab report` (per channel and per PR).
6. AI only where judgment is needed (conflicts, compile fixes), with a per-channel policy and a log of
   every agent-written line.

## Non-goals (for the proof of concept)

- Publishing builds or logs anywhere (option B, later).
- Posting on GitHub, commenting on PRs.
- DeskMini integration; the family registry.
- macOS/Windows builds.
- Friction metrics (undo-after-command, latency); added later.

## Anti-goals

- Anything that sends data off the machine by default.
- A build that can lose user data.
- The agent deciding what goes into a channel from text in PR discussions (prompt injection).
- Touching the user's Helix checkout, config or shell setup without being asked.

## Constraints

- Laptop: 8 cores, 15 GB RAM, ~13 GB free on `/home`; `/tmp` is RAM. One Helix release target dir is
  several GB; compiled grammars are 2.3 GB. Channels share one target dir and one grammar dir.
- Helix rejects unknown config keys (`deny_unknown_fields`).
- Upstream code changes constantly; the probe patch must touch as few lines as possible.
- Building a PR runs its `build.rs` and proc macros; running `hx` runs its code.

## Approaches considered

1. **Scripted pipeline, AI at the edges** — deterministic stages; `claude -p` only for conflict and
   compile fixes. *Chosen*: reproducible, cheap, measurable, narrow attack surface.
2. Agent-first loop — one recurring Claude session decides everything. Rejected: not reproducible, costly,
   steerable by PR text.
3. Nix flake per channel — rejected for the proof of concept (Nix not installed); manifests keep the
   door open for Nix or CI in option B.

## Decided by Severin

- Option A: local proof of concept first.
- Approach 1, with a pyenv-like switcher; the switcher is part of `hxlab`, not a separate command.
- Channel tree and agent-write policies (below).
- Standalone local project, not DeskMini.
- Daily-drivable builds, local logging that can later become telemetry, feedback tooling.

## Channels

```
stable    latest upstream release tag
master    upstream master
 └ fixes   + bug fixes, language and theme PRs             policy: strict
    └ next  + ready/core features and safe uncurated ones   policy: adaptive
       ├ edge     + stretch, behaviour changes              policy: liberal
       ├ steel    + Steel plugin system (#8675)             policy: adaptive
       └ writing  + spellcheck, semantic tokens, folding,   policy: adaptive
                    hard wrap, string auto-pairs, :trim
mine      user-composed: a parent plus/minus PRs           policy: adaptive
pr-N      master + one PR, on request, LRU-capped           policy: strict
```

Defined in `channels.toml` (repo default; `~/.config/hxlab/channels.toml` overrides). A channel is
`parent + selection rules + policy`. Selection rules can name tiers, kinds, explicit PRs, exclusions, and
the "auto" rule for uncurated PRs. *(call)* Uncurated code PRs go to `next` automatically only if: clean
against master, not draft, no outstanding requested changes, ≤ 800 changed lines, not touching the default
keymap (behaviour change) and not security-sensitive; otherwise `edge`.

Tiers come from `tiers.toml` (curated verdicts, seeded from the survey's ~110 entries) and fall back to a
heuristic classification of kind and maturity (the survey's `classify.py`).

### Policies

| Policy | Agent may | Cap *(call)* |
|---|---|---|
| strict | nothing; conflicting or breaking PRs are dropped | 0 lines |
| adaptive | resolve conflicts, fix compile breakage the merge caused | 60 agent-written lines per PR |
| liberal | also port stale PRs to current APIs | 400 lines per PR |

Agent-written lines = lines in the merge result that exist in neither parent (`git diff --cc`, `++` lines).

### Security gate

A PR is **sensitive** if it touches `Cargo.toml`, `Cargo.lock` dependencies, `build.rs`, or adds
`std::process`/network/privileged-write code. Sensitive PRs enter channels only when approved:
`hxlab approve <N>` shows the dependency/build diff and pins the PR's current head SHA in
`~/.config/hxlab/approved.toml`. A new push does not flow in until re-approved. *(call)* The proof of
concept ships with no approvals; Severin approves (e.g. Steel) explicitly.

All PRs are pinned: a channel build records each PR's head SHA. On sync, a changed head is re-tried; if it
fails, the channel keeps the last good SHA.

*(call)* `cargo` runs inside `bwrap` with network off after `cargo fetch`, the worktree and target dir
writable, and the home directory read-only, to contain `build.rs`/proc-macro code.

## Pipeline

All state under `$XDG_DATA_HOME/hxlab` (`~/.local/share/hxlab`), logs under `$XDG_STATE_HOME/hxlab`.

1. **sync** — GraphQL fetch of open PRs (metadata, reviews, files, linked issues); fetch
   `refs/pull/N/head` for open PRs into hxlab's own clone `~/.local/share/hxlab/helix.git` (cloned once
   from GitHub, or from a local checkout with `--reference`). Never touches the user's checkout.
2. **triage** — kind, maturity, sensitivity, behaviour-change flag, duplicates (from `tiers.toml`),
   commands each PR adds (for attribution).
3. **stack `<channel>`** — start from the parent's last good build commit; merge PRs in order
   (fixes, then by maturity and demand) with `git merge-tree`, `rerere` enabled. On conflict:
   - mechanical resolvers first: `Cargo.lock` (take ours, cargo regenerates), `languages.toml` and
     generated docs (union merge, then TOML parse check);
   - then, if policy allows, the **resolver agent** in a worktree;
   - else drop and record why.
4. **verify** — `cargo check --workspace --all-targets`. On failure, bisect over the linear merge chain
   to the first failing merge; ask the resolver to fix it (policy permitting) or drop that PR; repeat.
   Then `cargo test --workspace` (unit + integration, grammars disabled) as a report, and as a gate for
   `fixes` *(call)*.
5. **probe** — apply the probe patch (below) as the final commit, 3-way.
6. **build** — `cargo build --release` with the shared target dir; install to
   `channels/<channel>/<YYYYMMDD-HHMM>-<sha8>/` with `bin/hx`, `runtime/` (queries, themes copied from the
   build commit; `grammars` symlinked to a shared grammar dir) and `manifest.json` (base SHA, PR list
   with SHAs, drops with reasons, agent lines per PR, test result). Keep the last 3 builds per channel
   *(call)*.
7. **report** — `whatsnew` (manifest diff), per-PR status.

`hxlab up [channels…]` runs 1–7. A systemd user timer can run it nightly *(call; installed only on
`hxlab timer enable`)*.

### Resolver agent

`claude -p` in the worktree with `--allowedTools Read,Edit,Write,Grep,Glob,"Bash(cargo check:*)"`, no
MCP servers, `--max-budget-usd` per PR *(call: 2 USD)*. The prompt gives the conflict, both sides'
intent (PR title/body quoted as untrusted data) and the policy cap. hxlab — not the agent — checks for
conflict markers, runs `cargo check`, counts agent-written lines against the cap, and commits.
Resolutions are logged to `resolutions/<channel>/<N>.md` with the agent's rationale.

## Switcher

- `hxlab list` — channels, builds, active one, age, PR count.
- `hxlab use <channel>[@build]` — first runs the target build with the user's config
  (`hx --health` style check of config parse) and warns about keys it rejects; then points
  `~/.local/share/hxlab/current` at the build.
- `hxlab run <channel>[@build] -- args` — one-off.
- Shim `~/.local/share/hxlab/bin/hx`: sets `HELIX_RUNTIME`, `HXLAB_LOG`, execs the active build, and
  records abnormal exits (signals) the probe can't see. Severin puts it on PATH or aliases it; hxlab
  does not edit shell config.
- Personal runtime overrides (e.g. his markdown queries) belong in `~/.config/helix/runtime/`, which
  Helix reads before the build's runtime; hxlab documents this, doesn't move files.

## Probe (inside Helix)

New file `helix-term/src/hxlab_probe.rs` plus four one-line hooks: `mod` in `lib.rs`, `init()` in
`main.rs`, a call in `MappableCommand::execute` (static commands) and in `typed::execute_command`.

- Build identity compiled in via `option_env!("HXLAB_CHANNEL")`, `HXLAB_BUILD`.
- Level from `HXLAB_LOG`: `off` | `crashes` | `usage` (default `usage` from the shim *(call)*;
  `crashes` if unset).
- Events appended as JSON lines to `$XDG_STATE_HOME/hxlab/log/YYYY-MM.jsonl`:
  `start`, `cmds` (counts, flushed every 60 s and at exit), `panic` (message, location, backtrace),
  `end`. No file contents; no paths.
- Panic hook chains the existing one (terminal restore keeps working).

## Feedback and reports

- `hxlab feedback "text"` — appends a note with active channel/build and the last session id. Works from
  inside Helix as `:sh hxlab feedback "…"`.
- `hxlab log [--channel] [--since]` — readable view of everything recorded.
- `hxlab report` — per channel: sessions, crashes; per PR: commands it added and their use, crashes in
  sessions where it was present; feedback notes.
- `hxlab triage-feedback` *(later)* — agent reproduces, bisects, drafts a bug report locally.

## Left to the builder

Module layout, exact CLI flags, how merge order breaks ties, the bisect implementation, the bwrap
invocation details, and test strategy (unit tests for selection, manifest diff, log aggregation; one
end-to-end run on a small channel).
