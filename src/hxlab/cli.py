"""hxlab command line."""
import argparse
import sys

_parser = argparse.ArgumentParser(prog="hxlab", description="Stack Helix pull requests into build channels.")
_sub = _parser.add_subparsers(dest="cmd", metavar="<command>")


def register(name: str, help: str) -> argparse.ArgumentParser:
    """Add a subcommand; set its handler with p.set_defaults(func=...)."""
    return _sub.add_parser(name, help=help, description=help)


def main(argv: list[str] | None = None) -> int:
    from hxlab import commands  # noqa: F401  registers subcommands

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)  # progress shows up in logs as it happens

    args = _parser.parse_args(argv)
    if not getattr(args, "func", None):
        _parser.print_help()
        return 0
    try:
        return args.func(args) or 0
    except Exception as e:  # hxlab's own errors are messages for the person, not tracebacks
        if not (isinstance(e, UserError) or type(e).__module__.startswith("hxlab.")):
            raise
        print(f"hxlab: {e}", file=sys.stderr)
        return 1


class UserError(Exception):
    """An error with a message meant for the person running hxlab."""
