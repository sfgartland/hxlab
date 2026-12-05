import json
import os

import pytest

from hxlab import paths, switch
from hxlab.cli import UserError


@pytest.fixture(autouse=True)
def xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def fake_build(channel: str, build_id: str, bad_config: bool = False):
    d = paths.channels_dir() / channel / build_id
    (d / "bin").mkdir(parents=True)
    (d / "runtime").mkdir()
    hx = d / "bin" / "hx"
    msg = 'echo "Bad config: unknown field \\`zen-mode\\`" >&2' if bad_config else "true"
    hx.write_text(f"#!/bin/sh\n{msg}\nexit 0\n")
    hx.chmod(0o755)
    (d / "manifest.json").write_text(json.dumps({"channel": channel, "build": build_id, "prs": []}))
    return d


def test_use_channel_without_builds_names_channels_that_have_builds():
    fake_build("master", "20261205-1200-aaaaaaaa")
    with pytest.raises(UserError, match="master"):
        switch.use("next")


def test_use_specific_build_points_current_at_it():
    fake_build("next", "20261204-1200-aaaaaaaa")
    newer = fake_build("next", "20261205-1200-bbbbbbbb")
    old = paths.channels_dir() / "next" / "20261204-1200-aaaaaaaa"
    switch.use("next@20261204-1200-aaaaaaaa")
    assert (paths.data_dir() / "current").resolve() == old
    switch.use("next")
    assert (paths.data_dir() / "current").resolve() == newer


def test_rejected_config_refuses_without_force():
    fake_build("edge", "20261205-1200-cccccccc", bad_config=True)
    with pytest.raises(UserError, match="zen-mode"):
        switch.use("edge")
    switch.use("edge", force=True)
    assert (paths.data_dir() / "current").resolve().name == "20261205-1200-cccccccc"


def test_shim_exports_the_active_runtime():
    shim = switch.write_shim()
    text = shim.read_text()
    assert 'HELIX_RUNTIME="$d/runtime"' in text and os.access(shim, os.X_OK)


def test_failed_install_leaves_nothing_and_keeps_current(tmp_path):
    from hxlab import build
    good = fake_build("next", "20261205-1200-aaaaaaaa")
    switch.use("next")
    wt = tmp_path / "wt"
    (wt / "runtime/queries").mkdir(parents=True)
    with pytest.raises(build.BuildError):
        build.install("next", "20261206-1200-bbbbbbbb", wt, tmp_path / "missing-hx", {"channel": "next"})
    assert [b.name for b in switch.builds("next")] == [good.name]
    assert switch.current() == good


def test_install_links_grammars_and_writes_manifest(tmp_path):
    from hxlab import build
    wt = tmp_path / "wt"
    (wt / "runtime/queries/rust").mkdir(parents=True)
    (wt / "runtime/queries/rust/highlights.scm").write_text("(x)")
    (wt / "runtime/grammars").mkdir()
    hx = tmp_path / "hx"
    hx.write_text("#!/bin/sh\n"); hx.chmod(0o755)
    d = build.install("next", "20261206-1200-bbbbbbbb", wt, hx, {"channel": "next", "prs": []})
    assert (d / "runtime/queries/rust/highlights.scm").exists()
    assert (d / "runtime/grammars").resolve() == paths.grammar_dir()
    assert json.loads((d / "manifest.json").read_text())["channel"] == "next"


def test_prune_keeps_three_newest_and_the_active_build():
    from hxlab import build
    ids = [f"2026120{i}-1200-aaaaaaa{i}" for i in range(1, 6)]
    for i in ids:
        fake_build("next", i)
    switch.use(f"next@{ids[0]}")
    build.prune("next", keep=3)
    assert [b.name for b in switch.builds("next")] == [ids[0], *ids[2:]]
