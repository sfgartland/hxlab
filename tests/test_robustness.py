import json

import pytest

from hxlab import agent, cli, lock, paths, pipeline, switch
from hxlab.cli import UserError
from hxlab.gitops import Repo


@pytest.fixture(autouse=True)
def xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def test_exhausted_agent_limit_is_reported():
    limited = agent.limited(lambda *a: True, 1)
    limited("wt", 1, "conflict", [], 60)
    assert not limited.state["exhausted"]
    limited("wt", 2, "conflict", [], 60)
    assert limited.state["exhausted"]


def test_cache_is_invalid_when_a_dropped_prs_head_changed():
    from hxlab.stack import StackResult
    res = StackResult(base="B", head="H", merged=[(1, "a")], chain=["H"], dropped={2: "conflict: x"})
    pipeline._save("next", res, [1, 2], {1: "a", 2: "b"}, repo=None)
    assert pipeline._cached("next", "B", [1, 2], {1: "a", 2: "b"}) is not None
    assert pipeline._cached("next", "B", [1, 2], {1: "a", 2: "c"}) is None


def test_stack_heads_are_kept_reachable_by_a_ref(upstream, tmp_path):
    r = Repo(tmp_path / "clone.git")
    r.ensure_clone(url=str(upstream.path))
    head = r.fetch_master()
    pipeline.keep(r, "stack/next", head)
    assert r.rev("refs/hxlab/stack/next") == head


def test_second_concurrent_run_is_refused():
    with lock.locked():
        with pytest.raises(UserError, match="another hxlab"):
            with lock.locked():
                pass


def test_hxlab_errors_become_one_line_messages(capsys):
    from hxlab.stack import StackError
    p = cli.register("boom-test", "test")
    p.set_defaults(func=lambda a: (_ for _ in ()).throw(StackError("parent build fails")))
    assert cli.main(["boom-test"]) == 1
    assert "parent build fails" in capsys.readouterr().err


def fake_build(text: str):
    d = paths.channels_dir() / "edge" / "20261205-1200-cccccccc"
    (d / "bin").mkdir(parents=True)
    (d / "runtime").mkdir()
    (d / "bin/hx").write_text("#!/bin/sh\ncat >&2 <<'X'\n" + text + "\nX\nexit 0\n")
    (d / "bin/hx").chmod(0o755)
    return d


def test_config_check_shows_the_rejected_key_from_a_multiline_error():
    d = fake_build("Bad config: TOML parse error at line 12, column 5\n   |\n12 | zen-mode = true\n   | ^^^^^^^^\nunknown field `zen-mode`\nPress <ENTER> to continue with default config")
    problems = switch.config_problems(d)
    assert any("zen-mode" in p and "unknown field" in p for p in problems)


def test_config_check_catches_language_config_errors():
    d = fake_build("Failed to parse language config: unknown field `formater`")
    assert any("formater" in p for p in switch.config_problems(d))


def test_failed_cargo_fetch_raises_instead_of_looking_like_a_broken_build(tmp_path, monkeypatch):
    import subprocess

    from hxlab import sandbox
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 101, "", "network down"))
    with pytest.raises(sandbox.FetchError):
        sandbox.cargo(["cargo", "check"], tmp_path)
