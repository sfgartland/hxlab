import pytest

from conftest import sh
from hxlab import forks, paths, pipeline
from hxlab.gitops import Repo

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def test_default_forks_load():
    f = forks.load_forks(ROOT / "forks.toml", None)
    assert f["gj1118"].branch == "master" and "split" in f["gj1118"].mode
    assert f["evil"].mode == ["channel"]


def test_fork_branch_is_fetched_to_its_own_ref(upstream, tmp_path):
    fork = tmp_path / "fork"
    sh(tmp_path, "clone", "-q", str(upstream.path), str(fork))
    sh(fork, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "fork change")
    r = Repo(tmp_path / "clone.git")
    r.ensure_clone(url=str(upstream.path))
    sha = r.fetch_fork("myfork", str(fork), "master")
    assert sha and r.rev("refs/hxlab/fork/myfork") == sha
    assert r.fetch_fork("gone", str(tmp_path / "nope"), "master") is None


def test_fork_approvals_are_read_from_their_own_table():
    (paths.config_dir() / "approved.toml").write_text('[pr]\n12 = "a"\n[fork]\ngj1118 = "b"\n')
    assert pipeline.approved() == {12: "a"}
    assert pipeline.approved_forks() == {"gj1118": "b"}


def test_fork_channels_are_generated_for_channel_mode():
    chans = pipeline.load_channels()
    ch = chans["fork-gj1118"]
    assert ch.parent is None and ch.base == "fork:gj1118"
    assert "fork-evil" in chans


def test_fork_channel_root_needs_an_approved_current_head():
    from hxlab.cli import UserError
    with pytest.raises(UserError, match="approve fork:gj1118"):
        pipeline.fork_root("gj1118", synced={"gj1118": "abc"}, approved={})
    with pytest.raises(UserError, match="new commits"):
        pipeline.fork_root("gj1118", synced={"gj1118": "new"}, approved={"gj1118": "old"})
    assert pipeline.fork_root("gj1118", synced={"gj1118": "abc"}, approved={"gj1118": "abc"}) == "abc"
