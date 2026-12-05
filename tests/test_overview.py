from pathlib import Path

from hxlab import channels, pipeline

ROOT = Path(__file__).resolve().parents[1]


def t(n, kind, tier=None, **kw):
    d = {"number": n, "title": f"pr {n}", "kind": kind, "tier": tier, "maturity": 0, "demand": 0, "draft": False,
         "size": 100, "changes_requested": False, "sensitive": False, "behaviour": False, "commands": [], "sha": f"s{n}"}
    d.update(kw)
    return d


def test_overview_lists_every_channel_with_state():
    chans = channels.load_channels(ROOT / "channels.toml", None)
    triaged = {n: x for n, x in {
        1: t(1, "code-fix"), 2: t(2, "code-feature", "ready"),
        8675: t(8675, "code-feature", "core", sensitive=True),
        15910: t(15910, "code-feature", "stretch", sensitive=True),
    }.items()}
    rows = {r["name"]: r for r in pipeline.channel_overview(
        chans, triaged, approved={}, clean={1, 2}, builds={"next": 2}, active="next",
        stacked={"fixes": {"merged": [[1, "s1"]], "dropped": {}}})}
    assert set(rows) == set(chans)
    assert rows["fixes"]["selected"] == 1 and rows["fixes"]["merged"] == 1
    assert rows["next"]["builds"] == 2 and rows["next"]["active"]
    assert rows["steel"]["needs_approval"] == [8675]
    assert rows["writing"]["needs_approval"] == [15910]
    assert rows["master"]["parent"] is None and rows["fixes"]["parent"] == "master"
