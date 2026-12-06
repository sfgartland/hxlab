import subprocess
from pathlib import Path

import types

import pytest


@pytest.fixture(autouse=True)
def _isolated_xdg(tmp_path, monkeypatch):
    """No test may read or write the real ~/.local/share/hxlab (resolution store, state)."""
    for var, sub in (("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_CONFIG_HOME", "config")):
        monkeypatch.setenv(var, str(tmp_path / sub))


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def upstream(tmp_path):
    """A small upstream repo: master with a.txt, PR refs refs/pull/N/head."""
    up = tmp_path / "up"
    up.mkdir()
    sh(up, "init", "-q", "-b", "master")
    sh(up, "config", "user.email", "t@t"); sh(up, "config", "user.name", "t")
    (up / "a.txt").write_text("one\ntwo\nthree\n")
    sh(up, "add", "a.txt"); sh(up, "commit", "-qm", "base")

    def pr(n: int, files: dict[str, str]):
        sh(up, "checkout", "-q", "-b", f"pr{n}", "master")
        for name, text in files.items():
            (up / name).write_text(text)
            sh(up, "add", name)
        sh(up, "commit", "-qm", f"pr {n}")
        sh(up, "update-ref", f"refs/pull/{n}/head", "HEAD")
        sh(up, "checkout", "-q", "master")

    return types.SimpleNamespace(path=up, pr=pr)
