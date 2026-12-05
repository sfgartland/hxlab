import json
import time

import pytest

from conftest import sh
from hxlab import agent, build, cli, logs, paths, report, stack, switch
from hxlab.cli import UserError
from hxlab.gitops import Repo


@pytest.fixture(autouse=True)
def xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def fake_build(channel, build_id):
    d = paths.channels_dir() / channel / build_id
    (d / "bin").mkdir(parents=True)
    (d / "runtime").mkdir()
    (d / "bin/hx").write_text("#!/bin/sh\nexit 0\n")
    (d / "bin/hx").chmod(0o755)
    (d / "manifest.json").write_text(json.dumps({"channel": channel, "build": build_id, "prs": []}))
    return d


# M1
def test_install_error_names_the_channel(tmp_path):
    wt = tmp_path / "wt"
    (wt / "runtime").mkdir(parents=True)
    with pytest.raises(build.BuildError, match="next"):
        build.install("next", "B2", wt, tmp_path / "missing", {"channel": "next"})


# M3
def test_resolutions_are_kept_per_channel_and_not_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "SANDBOX", False)
    monkeypatch.setattr(agent, "command", lambda wt, p: ["sh", "-c", "echo '{\"result\":\"ok\"}'"])
    wt = tmp_path / "wt"
    wt.mkdir()
    agent.resolve(wt, {"number": 7}, "conflict", [], 60, channel="next")
    agent.resolve(wt, {"number": 7}, "conflict", [], 60, channel="next")
    assert len(list((paths.data_dir() / "resolutions" / "next").glob("7-conflict-*.md"))) == 2


# M5
def test_shim_records_the_build_that_ran():
    text = switch.write_shim().read_text()
    assert text.index('b=$(readlink -f "$d")') < text.index('"$b/bin/hx" "$@"')
    assert 'build=$(basename "$b")' in text


# M8
def test_bad_pr_channel_name_is_a_message(capsys):
    from hxlab import pipeline
    with pytest.raises(UserError, match="pr-abc"):
        pipeline.resolve_channel("pr-abc", pipeline.load_channels())


# M9
def test_ambiguous_build_prefix_is_an_error():
    fake_build("next", "20261205-1200-aaaa")
    fake_build("next", "20261205-1300-bbbb")
    with pytest.raises(UserError, match="matches"):
        switch.resolve("next@20261205")


# M11
def test_two_panics_in_one_session_count_once():
    m = {("next", "B1"): {"channel": "next", "build": "B1", "prs": [{"n": 1}]}}
    ev = lambda **k: {"t": 1, "ch": "next", "b": "B1", "pid": 9, **k}
    s = report.summary([ev(ev="start"), ev(ev="panic"), ev(ev="panic")], m, {})
    assert s["channels"]["next"]["crashes"] == 1 and s["prs"][1]["crash_sessions"] == 1


# M12
def test_log_files_are_named_by_utc_month(monkeypatch):
    monkeypatch.setenv("TZ", "Pacific/Kiritimati")  # UTC+14: local month differs at month end
    time.tzset()
    logs.append({"t": 0, "ev": "x"})
    utc = time.strftime("%Y-%m", time.gmtime())
    assert (paths.log_dir() / f"{utc}.jsonl").exists()
    assert "date -u +%Y-%m" in switch.write_shim().read_text()


# M2
def test_agent_lines_only_for_prs_still_merged(upstream, tmp_path):
    prs = {1: {"a.txt": "one\nA\nthree\n"}, 2: {"a.txt": "one\nB\nthree\n"}, 3: {"broken.txt": "x\n"}}
    for n, f in prs.items():
        upstream.pr(n, f)
    r = Repo(tmp_path / "clone.git")
    r.ensure_clone(url=str(upstream.path))
    r.fetch_master()
    r.fetch_prs([1, 2, 3])

    def resolver(wt, n, kind, detail, cap):
        if kind == "conflict":
            (wt / "a.txt").write_text("one\nA and B\nthree\n")
            return True
        return False

    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2, 3], "adaptive", resolver)
    res.agent_lines[99] = 5  # stale entry from an earlier round
    check = lambda c: (r.git("cat-file", "-e", f"{c}:broken.txt", check=False).returncode != 0, "broken")
    res = stack.verify(r, res, "adaptive", check, resolver)
    assert set(res.agent_lines) <= {n for n, _ in res.merged}


# M6
def test_failed_refetch_is_reported_as_stale(upstream, tmp_path):
    upstream.pr(1, {"b.txt": "b\n"})
    r = Repo(tmp_path / "clone.git")
    r.ensure_clone(url=str(upstream.path))
    r.fetch_master()
    r.fetch_prs([1])
    sh(upstream.path, "update-ref", "-d", "refs/pull/1/head")
    have, stale = r.fetch_prs_report([1])
    assert stale == {1}


# M4
def test_children_with_looser_policy_retry_what_a_strict_ancestor_dropped():
    from hxlab import pipeline
    from hxlab.stack import StackResult
    fixes = StackResult(base="b", head="h", dropped={5: "conflict: a.rs", 6: "ref missing", 7: "breaks build: e"})
    assert pipeline.retry_candidates([("strict", fixes)], "adaptive") == [5, 7]
    assert pipeline.retry_candidates([("strict", fixes)], "strict") == []


# M7
def test_agent_limit_is_accepted_by_build_and_up():
    from hxlab import commands  # noqa: F401
    assert cli._parser.parse_args(["build", "next", "--agent-limit", "5"]).agent_limit == 5
    assert cli._parser.parse_args(["up", "next", "--agent-limit", "2"]).agent_limit == 2


# M10
def test_build_commit_pins_probe_and_lockfile(upstream, tmp_path):
    r = Repo(tmp_path / "clone.git")
    r.ensure_clone(url=str(upstream.path))
    head = r.fetch_master()
    with r.worktree(head) as wt:
        (wt / "Cargo.lock").write_text("# regenerated\n")
        sha = build.commit_build(r, wt, "next", "B1")
    assert r.git("rev-parse", f"{sha}^").stdout.strip() == head
    assert "regenerated" in r.git("show", f"{sha}:Cargo.lock").stdout


# M13
def test_build_falls_back_to_no_probe_when_the_probe_breaks_compilation(upstream, tmp_path, monkeypatch):
    r = Repo(tmp_path / "clone.git")
    r.ensure_clone(url=str(upstream.path))
    head = r.fetch_master()
    wt = r.checkout("build", head)
    monkeypatch.setattr(build.probe, "apply", lambda wt: (wt / "probe.rs").write_text("broken"))
    compile_ = lambda wt: (not (wt / "probe.rs").exists(), "probe error")
    ok, probed, err = build.compile_with_fallback(r, wt, head, compile_, log=lambda m: None)
    assert ok and not probed


def test_retries_merge_after_the_channels_own_selection():
    from hxlab import pipeline
    tr = {1: {"kind": "code-fix", "maturity": 0, "demand": 0}, 2: {"kind": "code-feature", "maturity": 9, "demand": 0}}
    assert pipeline.order_with_retries([2], [1], tr) == [2, 1]
