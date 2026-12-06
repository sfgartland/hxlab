"""Run cargo inside bubblewrap.

Writable: the worktree, hxlab's target dir and hxlab's own CARGO_HOME. Everything else is read-only;
/run (session D-Bus, systemd user socket) and /tmp are empty; all namespaces are unshared (network only
for `cargo fetch`), the environment is cleared to an allowlist, and the process gets a new session.
"""
import os
import subprocess
from pathlib import Path

from hxlab import paths

ENV_ALLOW = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "RUSTUP_HOME", "RUSTUP_TOOLCHAIN")
RESOLVE_DIR = Path("/run/systemd/resolve")


def environment(extra: dict | None = None) -> dict:
    env = {k: os.environ[k] for k in ENV_ALLOW if k in os.environ}
    env.update({
        "CARGO_HOME": str(paths.cargo_home()),
        "CARGO_TARGET_DIR": str(paths.target_dir()),
        "HELIX_DISABLE_AUTO_GRAMMAR_BUILD": "1",
        "RUSTUP_HOME": os.environ.get("RUSTUP_HOME", str(Path.home() / ".rustup")),
    })
    env.update(extra or {})
    return env


def command(args: list[str], cwd: Path, network: bool = False, env: dict | None = None,
            extra_binds: list[Path] = ()) -> list[str]:
    cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
           "--tmpfs", "/run"]
    if network and RESOLVE_DIR.is_dir():
        cmd += ["--ro-bind", str(RESOLVE_DIR), str(RESOLVE_DIR)]  # /etc/resolv.conf points here
    for d in (cwd, paths.target_dir(), paths.cargo_home(), *extra_binds):
        cmd += ["--bind", str(d), str(d)]
    cmd += ["--unshare-all"] + (["--share-net"] if network else [])
    cmd += ["--new-session", "--die-with-parent", "--clearenv"]
    for k, v in environment(env).items():
        cmd += ["--setenv", k, v]
    return [*cmd, "--chdir", str(cwd), *args]


class FetchError(Exception):
    """`cargo fetch` failed (network or registry): a temporary failure, not a broken build."""


class UnapprovedSource(Exception):
    """The lockfile resolved a git dependency to a commit nobody approved."""


ALLOWED_GIT: set[str] | None = None  # set by the pipeline; None disables the check (tests, sandbox-check)


UNRESOLVABLE = ("failed to select a version", "failed to resolve patches", "cyclic package dependency",
                "failed to parse manifest", "failed to load manifest")


def _unresolvable(stderr: str) -> bool:
    return any(s in stderr for s in UNRESOLVABLE)


def cargo(args: list[str], cwd: Path, network: bool = False, env: dict | None = None) -> subprocess.CompletedProcess:
    """`cargo fetch` with network first, then the real command offline in the sandbox."""
    if not network:
        fetch = subprocess.run(command(["cargo", "fetch"], cwd, network=True, env=env), capture_output=True, text=True)
        if fetch.returncode != 0 and _unresolvable(fetch.stderr):
            return fetch  # the merged Cargo manifests contradict each other: a broken build, not a hiccup
        if fetch.returncode != 0:
            raise FetchError("cargo fetch failed: " + " ".join(fetch.stderr.strip().splitlines()[-3:]))
        if ALLOWED_GIT is not None:
            from hxlab import locks

            bad = locks.unexpected(cwd, ALLOWED_GIT)
            if bad:
                raise UnapprovedSource("git dependency resolved to an unapproved commit: " + ", ".join(bad)
                                       + " (approve the PR that pins it, or the stack lost its lockfile pin)")
        args = [*args, "--offline"] if args and args[0] == "cargo" else args
    return subprocess.run(command(args, cwd, network, env), capture_output=True, text=True)
