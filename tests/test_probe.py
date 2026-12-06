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


def test_typed_command_hook_survives_added_parameters(tmp_path):
    from hxlab import probe
    files = {
        "helix-term/src/lib.rs": "pub mod logging;\n",
        "helix-term/src/main.rs": "    let exit_code = main_impl()?;\n",
        "helix-term/src/commands.rs": "            Self::Static { fun, .. } => (fun)(cx),\n",
        "helix-term/src/commands/typed.rs": ("pub(super) fn execute_command(\n    cx: &mut compositor::Context,\n"
                                             "    cmd: &TypableCommand,\n    args: &str,\n    posargs: &Args,\n"
                                             "    event: PromptEvent,\n) -> anyhow::Result<()> {\n    body();\n}\n"),
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    probe.apply(tmp_path)
    typed = (tmp_path / "helix-term/src/commands/typed.rs").read_text()
    assert "posargs: &Args" in typed
    assert typed.index("record_command(cmd.name)") < typed.index("body();")
