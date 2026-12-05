"""Summaries of the local log per channel and per PR, and what changed between two builds."""
import json
from collections import defaultdict

from hxlab import paths


def load_manifests() -> dict[tuple[str, str], dict]:
    out = {}
    for f in list(paths.channels_dir().glob("*/*/manifest.json")) + list((paths.data_dir() / "manifests").glob("*/*.json")):
        m = json.loads(f.read_text())
        out[(m["channel"], m["build"])] = m
    return out


def summary(events: list[dict], manifests: dict[tuple[str, str], dict], commands_by_pr: dict[int, list[str]]) -> dict:
    channels = defaultdict(lambda: {"sessions": 0, "crashes": 0, "abnormal_exits": 0, "feedback": []})
    prs = defaultdict(lambda: {"sessions": 0, "crash_sessions": 0, "commands": {}})
    owner = {c: n for n, cmds in commands_by_pr.items() for c in cmds}
    crashed: set[tuple] = set()
    for e in events:
        ch, b = e.get("ch", ""), e.get("b", "")
        in_build = [p["n"] for p in manifests.get((ch, b), {}).get("prs", [])]
        kind = e.get("ev")
        if kind == "start" and not e.get("flag"):
            channels[ch]["sessions"] += 1
            for n in in_build:
                prs[n]["sessions"] += 1
        elif kind == "panic":
            session = (ch, b, e.get("pid"))
            if session in crashed:
                continue  # several panics (threads) in one session are one crash
            crashed.add(session)
            channels[ch]["crashes"] += 1
            for n in in_build:
                prs[n]["crash_sessions"] += 1
        elif kind == "exit":
            channels[ch]["abnormal_exits"] += 1
        elif kind == "feedback":
            channels[ch]["feedback"].append(e.get("text", ""))
        elif kind == "cmds":
            for cmd, count in e.get("counts", {}).items():
                n = owner.get(cmd)
                if n is not None and n in in_build:
                    prs[n]["commands"][cmd] = prs[n]["commands"].get(cmd, 0) + count
    for n in {p["n"] for m in manifests.values() for p in m.get("prs", [])}:
        prs[n]  # every PR in a build appears, even with no use yet
    return {"channels": dict(channels), "prs": dict(prs)}


def whatsnew(old: dict, new: dict) -> dict:
    o = {p["n"]: p for p in old.get("prs", [])}
    n = {p["n"]: p for p in new.get("prs", [])}
    return {
        "added": [n[k] for k in sorted(n.keys() - o.keys())],
        "removed": [o[k] for k in sorted(o.keys() - n.keys())],
        "updated": [n[k] for k in sorted(n.keys() & o.keys()) if n[k]["sha"] != o[k]["sha"]],
    }
