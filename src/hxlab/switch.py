"""Switch between installed channel builds (pyenv-style), run one, and the `hx` shim."""
import os
import re
import subprocess
from pathlib import Path

from hxlab import paths
from hxlab.cli import UserError

BAD_CONFIG = re.compile(r"(Bad (?:language )?config: .*?)(?=\nPress <ENTER>|\Z)|(Failed to parse language config: .*)", re.S)


def builds(channel: str) -> list[Path]:
    d = paths.channels_dir() / channel
    if not d.is_dir():
        return []
    return sorted(p for p in d.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / "bin/hx").exists())


def channels_with_builds() -> list[str]:
    return sorted(p.name for p in paths.channels_dir().iterdir() if p.is_dir() and builds(p.name))


def resolve(spec: str) -> Path:
    channel, _, build_id = spec.partition("@")
    found = builds(channel)
    if not found:
        have = ", ".join(channels_with_builds()) or "none yet (run `hxlab up <channel>`)"
        raise UserError(f"channel {channel!r} has no builds. Channels with builds: {have}")
    if not build_id:
        return found[-1]
    exact = [b for b in found if b.name == build_id]
    if exact:
        return exact[0]
    prefixed = [b for b in found if b.name.startswith(build_id)]
    if len(prefixed) > 1:
        raise UserError(f"{build_id!r} matches several {channel} builds: {', '.join(b.name for b in prefixed)}")
    if prefixed:
        return prefixed[0]
    raise UserError(f"{channel} has no build {build_id!r}. Builds: {', '.join(b.name for b in found)}")


def env_for(build: Path) -> dict:
    return {**os.environ, "HELIX_RUNTIME": str(build / "runtime"), "HXLAB_LOG": os.environ.get("HXLAB_LOG", "usage")}


def config_problems(build: Path) -> list[str]:
    """Start the build without a terminal; Helix prints `Bad config: …` before it needs one."""
    env = {**env_for(build), "HXLAB_LOG": "off"}
    try:
        # A new session has no controlling terminal, so Helix can't take over the user's tty.
        r = subprocess.run([str(build / "bin/hx")], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           env=env, timeout=15, start_new_session=True)
        out = r.stderr + r.stdout
    except subprocess.TimeoutExpired as e:
        out = (e.stderr or b"").decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
    return [(m.group(1) or m.group(2)).strip() for m in BAD_CONFIG.finditer(out)]


def current() -> Path | None:
    link = paths.data_dir() / "current"
    return link.resolve() if link.is_symlink() and link.resolve().exists() else None


def use(spec: str, force: bool = False) -> Path:
    build = resolve(spec)
    problems = config_problems(build)
    if problems and not force:
        raise UserError(f"{build.parent.name}@{build.name} rejects your Helix config:\n  " + "\n  ".join(problems)
                        + "\nFix the config or pass --force.")
    link = paths.data_dir() / "current"
    tmp = paths.data_dir() / ".current.tmp"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(build)
    tmp.replace(link)
    write_shim()
    return build


def run(spec: str, args: list[str]) -> int:
    build = resolve(spec)
    return subprocess.call([str(build / "bin/hx"), *args], env=env_for(build))


SHIM = """#!/bin/sh
# hxlab shim: runs the active channel build (`hxlab use <channel>` changes it).
d="{current}"
if [ ! -x "$d/bin/hx" ]; then
    echo "hxlab: no active build; run 'hxlab use <channel>'" >&2
    exit 1
fi
b=$(readlink -f "$d")  # the build that runs, even if `hxlab use` switches meanwhile
export HELIX_RUNTIME="$b/runtime"
export HXLAB_LOG="${{HXLAB_LOG:-usage}}"
"$b/bin/hx" "$@"
code=$?
if [ "$code" -ge 128 ] && [ "$HXLAB_LOG" != off ]; then
    log="{logdir}/$(date -u +%Y-%m).jsonl"
    build=$(basename "$b")
    channel=$(basename "$(dirname "$b")")
    printf '{{"t":%s,"ev":"exit","ch":"%s","b":"%s","code":%s}}\\n' "$(date +%s)" "$channel" "$build" "$code" >> "$log"
fi
exit "$code"
"""


def write_shim() -> Path:
    bindir = paths.data_dir() / "bin"
    bindir.mkdir(exist_ok=True)
    shim = bindir / "hx"
    shim.write_text(SHIM.format(current=paths.data_dir() / "current", logdir=paths.log_dir()))
    shim.chmod(0o755)
    return shim
