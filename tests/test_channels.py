from pathlib import Path

import pytest

from hxlab import channels

ROOT = Path(__file__).resolve().parents[1]


def t(n, kind, tier=None, **kw):
    d = {"number": n, "title": f"pr {n}", "kind": kind, "tier": tier, "maturity": 0, "demand": 0,
         "draft": False, "size": 200, "changes_requested": False, "sensitive": False, "behaviour": False,
         "commands": []}
    d.update(kw)
    return d


@pytest.fixture
def chans():
    return channels.load_channels(ROOT / "channels.toml", None)


@pytest.fixture
def triaged():
    items = [
        t(1, "code-fix"), t(2, "language"), t(3, "code-feature"),
        t(15775, "code-feature", "ready"),
        t(5, "code-feature", behaviour=True),
        t(8675, "code-feature", "core", sensitive=True, sha="abc"),
        t(9215, "code-feature", "skip"),
        t(6, "code-feature", size=5000),
    ]
    return {i["number"]: i for i in items}


CLEAN = {1, 2, 3, 15775, 5, 8675, 9215, 6}


def test_fixes_takes_fixes_and_languages_not_features(chans, triaged):
    sel = channels.select(chans["fixes"], triaged, approved={}, clean=CLEAN)
    assert 1 in sel and 2 in sel and 3 not in sel


def test_next_takes_ready_and_safe_uncurated_features(chans, triaged):
    sel = channels.select(chans["next"], triaged, approved={}, clean=CLEAN)
    assert 15775 in sel and 3 in sel


def test_next_rejects_default_keymap_changes_and_large_prs(chans, triaged):
    sel = channels.select(chans["next"], triaged, approved={}, clean=CLEAN)
    assert 5 not in sel and 6 not in sel


def test_uncurated_feature_that_conflicts_with_master_is_not_auto_selected(chans, triaged):
    sel = channels.select(chans["next"], triaged, approved={}, clean=CLEAN - {3})
    assert 3 not in sel


def test_sensitive_pr_needs_approval(chans, triaged):
    assert 8675 not in channels.select(chans["steel"], triaged, approved={}, clean=CLEAN)
    assert 8675 in channels.select(chans["steel"], triaged, approved={8675: "abc"}, clean=CLEAN)


def test_skip_tier_is_never_selected(chans, triaged):
    for ch in chans.values():
        assert 9215 not in channels.select(ch, triaged, approved={}, clean=CLEAN)


def test_lineage_runs_from_root(chans):
    assert [c.name for c in channels.lineage("writing", chans)] == ["master", "fixes", "next", "writing"]


def test_merge_order_puts_fixes_before_features():
    tr = {1: t(1, "code-feature", maturity=9), 2: t(2, "code-fix"), 3: t(3, "language")}
    assert channels.merge_order([1, 2, 3], tr) == [2, 1, 3]


def test_pr_channel_is_master_plus_one_strict():
    ch = channels.pr_channel(13133)
    assert (ch.name, ch.parent, ch.policy, ch.prs) == ("pr-13133", "master", "strict", [13133])


def test_approval_of_an_older_head_does_not_admit_a_new_push(chans, triaged):
    triaged[8675]["sha"] = "new-head"
    assert 8675 not in channels.select(chans["steel"], triaged, approved={8675: "old-head"}, clean=CLEAN)
    assert 8675 in channels.select(chans["steel"], triaged, approved={8675: "new-head"}, clean=CLEAN)
