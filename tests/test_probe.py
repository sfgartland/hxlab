import pytest

from hxlab import probe, state


@pytest.fixture
def master_wt():
    r = state.repo()
    master = r.rev("refs/hxlab/master")
    if not master:
        pytest.skip("needs a synced hxlab clone (run `hxlab sync`)")
    with r.worktree(master) as wt:
        yield r, wt


def test_apply_adds_module_and_four_hooks(master_wt):
    r, wt = master_wt
    probe.apply(wt)
    changed = set(r.git("diff", "--name-only", cwd=wt).stdout.split())
    assert changed == {"helix-term/src/lib.rs", "helix-term/src/main.rs", "helix-term/src/commands.rs",
                       "helix-term/src/commands/typed.rs"}
    assert (wt / "helix-term/src/hxlab_probe.rs").exists()


def test_missing_anchor_raises(tmp_path):
    (tmp_path / "helix-term/src/commands").mkdir(parents=True)
    for f in ("lib.rs", "main.rs", "commands.rs", "commands/typed.rs"):
        (tmp_path / "helix-term/src" / f).write_text("// nothing to hook\n")
    with pytest.raises(probe.ProbeError):
        probe.apply(tmp_path)
