import json

import pytest

from hxlab import logs, paths, report


@pytest.fixture(autouse=True)
def xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def write_log(lines):
    (paths.log_dir() / "2026-12.jsonl").write_text("".join(lines))


def ev(**kw):
    return json.dumps({"t": 1, "ch": "next", "b": "B1", "pid": 10, **kw}) + "\n"


def test_truncated_line_is_skipped_and_valid_events_kept():
    write_log([ev(ev="start"), '{"t":2,"ev":"cm', ev(ev="end", code=0)])
    events = list(logs.events())
    assert [e["ev"] for e in events] == ["start", "end"]
    assert logs.skipped_lines() == 1


MANIFESTS = {("next", "B1"): {"channel": "next", "build": "B1", "prs": [{"n": 1}, {"n": 2}]}}


def test_panic_counts_against_every_pr_in_the_build():
    events = [json.loads(ev(ev="start")), json.loads(ev(ev="panic", msg="boom", loc="x.rs:1"))]
    s = report.summary(events, MANIFESTS, {})
    assert s["channels"]["next"]["crashes"] == 1
    assert s["prs"][1]["crash_sessions"] == 1 and s["prs"][2]["crash_sessions"] == 1


def test_command_use_is_attributed_to_the_pr_that_added_it():
    events = [json.loads(ev(ev="start")), json.loads(ev(ev="cmds", counts={"goto_hover": 3, "move_char_left": 9}))]
    s = report.summary(events, MANIFESTS, {2: ["goto_hover"]})
    assert s["prs"][2]["commands"] == {"goto_hover": 3}
    assert s["prs"][1]["commands"] == {}


def test_whatsnew_lists_added_removed_and_updated():
    old = {"prs": [{"n": 1, "sha": "a", "title": "one"}, {"n": 2, "sha": "b", "title": "two"}]}
    new = {"prs": [{"n": 2, "sha": "c", "title": "two"}, {"n": 3, "sha": "d", "title": "three"}]}
    w = report.whatsnew(old, new)
    assert [p["n"] for p in w["added"]] == [3]
    assert [p["n"] for p in w["removed"]] == [1]
    assert [p["n"] for p in w["updated"]] == [2]


def test_feedback_records_active_channel(tmp_path):
    d = paths.channels_dir() / "next" / "B1"
    (d / "bin").mkdir(parents=True)
    (d / "bin" / "hx").write_text("")
    (paths.data_dir() / "current").symlink_to(d)
    e = logs.feedback("blame popup flickers")
    assert (e["ev"], e["ch"], e["b"], e["text"]) == ("feedback", "next", "B1", "blame popup flickers")
    assert list(logs.events())[-1]["text"] == "blame popup flickers"
