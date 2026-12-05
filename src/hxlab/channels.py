"""Channel definitions and which PRs each channel adds over its parent."""
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

KIND_ORDER = {"code-fix": 0, "code-refactor": 1, "code-feature": 2, "language": 3, "theme": 4, "other": 5}
AUTO_MAX_SIZE = 800


@dataclass
class Channel:
    name: str
    parent: str | None = None
    policy: str = "strict"
    kinds: list[str] = field(default_factory=list)
    tiers: list[str] = field(default_factory=list)
    prs: list[int] = field(default_factory=list)
    exclude: list[int] = field(default_factory=list)
    auto: bool = False
    base: str = "master"
    units: bool = False  # take fork feature units (otherwise only units named in prs)


def load_channels(default: Path, override: Path | None) -> dict[str, Channel]:
    data = tomllib.loads(default.read_text()).get("channel", {})
    if override and override.exists():
        for name, spec in tomllib.loads(override.read_text()).get("channel", {}).items():
            data[name] = {**data.get(name, {}), **spec}
    return {name: Channel(name=name, **spec) for name, spec in data.items()}


def lineage(name: str, chans: dict[str, Channel]) -> list[Channel]:
    out = []
    cur: str | None = name
    while cur:
        if cur not in chans:
            raise KeyError(f"unknown channel {cur!r}")
        out.append(chans[cur])
        cur = chans[cur].parent
    return out[::-1]


def passes_auto_rule(t: dict, clean: set[int]) -> bool:
    return (
        t["number"] in clean
        and not t["draft"]
        and not t["changes_requested"]
        and t["size"] <= AUTO_MAX_SIZE
        and not t["behaviour"]
        and not t["sensitive"]
    )


def _wants(ch: Channel, t: dict, clean: set[int]) -> bool:
    if t["number"] in ch.prs:
        return True
    if t["tier"]:
        return t["tier"] in ch.tiers
    if t["kind"] not in ch.kinds:
        return False
    return passes_auto_rule(t, clean) if ch.auto else True


def merge_order(numbers: list[int], triaged: dict[int, dict]) -> list[int]:
    def key(n: int):
        t = triaged[n]
        return (KIND_ORDER.get(t["kind"], 9), -t["maturity"], -t["demand"], n)

    return sorted(numbers, key=key)


def select(ch: Channel, triaged: dict[int, dict], approved: dict[int, str], clean: set[int],
           taken: set[int] = frozenset()) -> list[int]:
    """PRs this channel adds over its parent (`taken` = PRs already in ancestor channels), in merge order."""
    picked = []
    for n, t in triaged.items():
        if n in taken or n in ch.exclude or t["tier"] == "skip":
            continue
        if t.get("unit") and not (ch.units or n in ch.prs):
            continue
        if t["sensitive"] and approved.get(n) != t.get("sha"):  # approval pins one head commit
            continue
        if _wants(ch, t, clean):
            picked.append(n)
    return merge_order(picked, triaged)


def pr_channel(n: int) -> Channel:
    return Channel(name=f"pr-{n}", parent="master", policy="strict", prs=[n])
