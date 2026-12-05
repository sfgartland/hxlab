"""Synced state on disk: PR metadata, diffs, triage, merge-cleanliness."""
import json
from pathlib import Path

from hxlab import paths, triage
from hxlab.gitops import Repo

ROOT = Path(__file__).resolve().parents[2]


def repo() -> Repo:
    return Repo(paths.repo_dir())


def _f(name: str) -> Path:
    return paths.data_dir() / name


def save(name: str, obj) -> None:
    tmp = _f(name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    tmp.replace(_f(name))


def load(name: str, default=None):
    p = _f(name)
    return json.loads(p.read_text()) if p.exists() else default


def tiers_path() -> Path:
    user = paths.config_dir() / "tiers.toml"
    return user if user.exists() else ROOT / "tiers.toml"


def sync(reference: Path | None, fetch=None) -> dict:
    from hxlab import gh

    r = repo()
    r.ensure_clone(reference=reference)
    master = r.fetch_master()
    prs = (fetch or gh.fetch_open_prs)()
    have, stale = r.fetch_prs_report([p["number"] for p in prs])
    diffs_dir = paths.data_dir() / "diffs"
    diffs_dir.mkdir(exist_ok=True)
    diffs, heads, clean = {}, {}, []
    for p in prs:
        n = p["number"]
        if n not in have:
            continue
        heads[n] = r.rev(f"refs/hxlab/pr/{n}")
        diffs[n] = r.diff(master, heads[n])
        (diffs_dir / f"{n}.diff").write_text(diffs[n])
        if r.merge_tree(master, heads[n]).clean:
            clean.append(n)
    triaged = triage.triage([p for p in prs if p["number"] in have], diffs, triage.load_tiers(tiers_path()))
    for n, t in triaged.items():
        t["sha"] = heads[n]
    from hxlab import pipeline

    fork_heads = {}
    for name, f in pipeline.load_forks().items():
        sha = r.fetch_fork(name, f.url, f.branch)
        if sha:
            fork_heads[name] = sha
    save("prs.json", prs)
    save("triage.json", {str(k): v for k, v in triaged.items()})
    save("sync.json", {"master": master, "clean": sorted(clean), "stale": sorted(stale), "forks": fork_heads,
                       "missing": sorted({p["number"] for p in prs} - have)})
    return {"master": master, "prs": len(prs), "fetched": len(have), "clean": len(clean), "stale": len(stale)}


def retriage() -> int:
    """Recompute triage from the saved PRs and diffs (after editing tiers.toml or triage rules)."""
    prs = load("prs.json", [])
    diffs_dir = paths.data_dir() / "diffs"
    have = {int(p.stem) for p in diffs_dir.glob("*.diff")}
    diffs = {n: (diffs_dir / f"{n}.diff").read_text() for n in have}
    old = triaged()
    t = triage.triage([p for p in prs if p["number"] in have], diffs, triage.load_tiers(tiers_path()))
    for n, v in t.items():
        v["sha"] = old.get(n, {}).get("sha") or repo().rev(f"refs/hxlab/pr/{n}")
    save("triage.json", {str(k): v for k, v in t.items()})
    return len(t)


def triaged() -> dict[int, dict]:
    return {int(k): v for k, v in (load("triage.json") or {}).items()}
