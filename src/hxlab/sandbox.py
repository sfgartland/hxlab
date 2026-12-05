"""Run cargo inside bubblewrap: read-only system and home, writable worktree/target/cargo cache."""
import os
import subprocess
from pathlib import Path

from hxlab import paths


def command(args: list[str], cwd: Path, network: bool = False) -> list[str]:
    home = Path.home()
    cmd = [
        "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
        "--bind", str(cwd), str(cwd),
        "--bind", str(paths.target_dir()), str(paths.target_dir()),
        "--bind", str(home / ".cargo"), str(home / ".cargo"),
        "--die-with-parent", "--chdir", str(cwd),
    ]
    if network:
        cmd += ["--bind", str(home / ".rustup"), str(home / ".rustup")]
    else:
        cmd += ["--unshare-net"]
    return [*cmd, *args]


def cargo(args: list[str], cwd: Path, network: bool = False, env: dict | None = None) -> subprocess.CompletedProcess:
    """`cargo fetch` with network first, then the real command offline in the sandbox."""
    e = {**os.environ, "CARGO_TARGET_DIR": str(paths.target_dir()), "HELIX_DISABLE_AUTO_GRAMMAR_BUILD": "1",
         **(env or {})}
    if not network:
        fetch = subprocess.run(command(["cargo", "fetch"], cwd, network=True), capture_output=True, text=True, env=e)
        if fetch.returncode != 0:
            return fetch
        args = [*args, "--offline"] if args and args[0] == "cargo" else args
    return subprocess.run(command(args, cwd, network), capture_output=True, text=True, env=e)
