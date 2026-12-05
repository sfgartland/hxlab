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
