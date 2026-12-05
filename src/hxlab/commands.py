"""Subcommand registrations."""
from pathlib import Path

from hxlab import state
from hxlab.cli import register


def _sync(args):
    info = state.sync(Path(args.reference).expanduser() if args.reference else None)
    print(f"master {info['master'][:9]}: {info['prs']} open PRs, {info['fetched']} fetched, "
          f"{info['clean']} merge cleanly into master")


p = register("sync", "Fetch upstream master and all open pull requests, then triage them.")
p.add_argument("--reference", help="an existing local Helix checkout to borrow git objects from")
p.set_defaults(func=_sync)


def _triage(args):
    print(f"triaged {state.retriage()} PRs")


p = register("triage", "Re-triage the synced PRs (after editing tiers.toml); no network.")
p.set_defaults(func=_triage)


def _stack(args):
    from hxlab import pipeline

    res, _ = pipeline.stack_channel(args.channel, use_agent=not args.no_agent, fresh=args.fresh)
    for n, why in sorted(res.dropped.items()):
        print(f"  dropped #{n}: {why}")


p = register("stack", "Stack a channel's PRs (and its parents') and check that the result builds.")
p.add_argument("channel")
p.add_argument("--no-agent", action="store_true", help="never call the resolver agent (drop instead)")
p.add_argument("--fresh", action="store_true", help="restack this channel even if nothing changed")
p.set_defaults(func=_stack)


def _sandbox_check(args):
    import os

    from hxlab import sandbox

    r = sandbox.cargo(["cargo", "check", "--workspace", "--all-targets", "--message-format", "short"], Path(os.getcwd()))
    errors = [l for l in r.stderr.splitlines() if "error" in l or "warning: unused" in l]
    print("\n".join(errors[-80:]) if r.returncode else "cargo check passed")
    return r.returncode


p = register("sandbox-check", "Run cargo check on the current directory inside the sandbox.")
p.set_defaults(func=_sandbox_check)
