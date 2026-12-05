"""Git dependencies must resolve to commits someone approved (or master already uses).

A `Cargo.toml` git dependency without `rev = …` floats on the branch head; only `Cargo.lock` pins it. If
the pin is lost while stacking, `cargo fetch` would pull code nobody reviewed. hxlab therefore allows only
git sources that appear in master's lockfile or in the lockfile of an approved PR head.
"""
import re
from pathlib import Path

_GIT = re.compile(r'^source = "(git\+[^"]+)"', re.M)


def git_sources(lock_text: str) -> set[str]:
    return set(_GIT.findall(lock_text))


def allowed(repo, master: str, approved: dict[int, str]) -> set[str]:
    out = set()
    for sha in [master, *approved.values()]:
        r = repo.git("show", f"{sha}:Cargo.lock", check=False)
        if r.returncode == 0:
            out |= git_sources(r.stdout)
    return out


def unexpected(wt: Path, allowed_sources: set[str]) -> list[str]:
    lock = wt / "Cargo.lock"
    if not lock.exists():
        return []
    return sorted(git_sources(lock.read_text()) - allowed_sources)
