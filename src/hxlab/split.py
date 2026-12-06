"""Split a fork into features ("units") that behave like PRs."""
import json
import subprocess
from pathlib import Path

from hxlab import paths, state

UNIT_BASE = 1_000_000
PROMPT = Path(__file__).resolve().parents[2] / "prompts" / "split.md"


def commit_list(repo, master: str, head: str) -> list[dict]:
    """Fork commits not in master (patch-equivalent ones skipped), oldest first, with their files."""
    cherry = repo.git("cherry", master, head).stdout.split("\n")
    shas = [l[2:].strip() for l in cherry if l.startswith("+ ")]
    out = []
    for sha in shas:
        info = repo.git("show", "--no-patch", "--format=%P%x09%s", sha).stdout.strip()
        parents, _, subject = info.partition("\t")
        if len(parents.split()) > 1:
            continue  # merge commit
        files = repo.git("show", "--name-only", "--format=", sha).stdout.split()
        out.append({"sha": sha, "subject": subject, "files": files})
    return out


def _quote(s: str) -> str:
    return s.replace("</untrusted", "<\\/untrusted")


def prompt(fork: str, commits: list[dict], pr_titles: dict[int, str]) -> str:
    lines = "\n".join(f"{c['sha'][:7]} {_quote(c['subject'])} [{', '.join(c['files'][:5])}]" for c in commits)
    prs = "\n".join(f"#{n} {_quote(t)}" for n, t in sorted(pr_titles.items()))
    return PROMPT.read_text().format(fork=fork, commits=lines, prs=prs)


def parse_features(text: str, commits: list[dict]) -> list[dict]:
    data = None
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                data, _ = dec.raw_decode(text[i:])
                if isinstance(data, dict) and "features" in data:
                    break
            except json.JSONDecodeError:
                continue
    if not data:
        raise ValueError("the agent's reply has no features JSON")
    full = [c["sha"] for c in commits]
    used: set[str] = set()
    feats = []
    for f in data["features"]:
        shas = []
        for s in f.get("commits", []):
            match = [x for x in full if x.startswith(str(s)) and len(str(s)) >= 1]
            if match and match[0] not in used:
                shas.append(match[0])
                used.add(match[0])
        shas.sort(key=full.index)
        if shas:
            feats.append({"id": str(f.get("id") or f"feature-{len(feats) + 1}"), "title": str(f.get("title", "")),
                          "summary": str(f.get("summary", "")), "commits": shas,
                          "competes_with": [int(n) for n in f.get("competes_with", []) if str(n).isdigit()]})
    left = [s for s in full if s not in used]
    if left:
        feats.append({"id": "other", "title": "Other changes", "summary": "Commits not grouped into a feature.",
                      "commits": left, "competes_with": []})
    return feats


def _registry() -> dict[str, dict]:
    return state.load("units.json", {})


def _cherry_pick(repo, start: str, shas: list[str]) -> str | None:
    with repo.worktree(start) as wt:
        r = repo.git("cherry-pick", "--allow-empty", "--keep-redundant-commits", "-x", *shas, cwd=wt, check=False)
        if r.returncode != 0:
            repo.git("cherry-pick", "--abort", cwd=wt, check=False)
            return None
        return repo.git("rev-parse", "HEAD", cwd=wt).stdout.strip()


def build_units(repo, fork: str, head: str, master: str, feats: list[dict]) -> dict[str, dict]:
    """Cherry-pick each feature onto the fork's merge-base with master; a feature that only applies on top
    of an earlier one is built on it (depends_on). Registers stable unit ids and refs/hxlab/pr/<id>."""
    base = repo.git("merge-base", master, head).stdout.strip()
    reg = _registry()
    ids = {(u["fork"], u["key"]): int(k) for k, u in reg.items()}
    next_id = max([UNIT_BASE, *map(int, reg)]) + 1
    files = {c: set(repo.git("show", "--name-only", "--format=", c).stdout.split()) for f in feats for c in f["commits"]}
    built: list[dict] = []
    out: dict[str, dict] = {}
    for f in feats:
        uid = ids.get((fork, f["id"]))
        if uid is None:
            uid, next_id = next_id, next_id + 1
        mine = set().union(*(files[c] for c in f["commits"]))
        unit = {"id": uid, "fork": fork, "key": f["id"], "title": f["title"], "summary": f["summary"],
                "commits": f["commits"], "competes_with": f["competes_with"], "fork_head": head, "base": base,
                "depends_on": None, "status": "unbuildable", "head": None}
        result = _cherry_pick(repo, base, f["commits"])
        if result is None:
            for dep in reversed([b for b in built if b["files"] & mine]):
                result = _cherry_pick(repo, dep["head"], f["commits"])
                if result:
                    unit["depends_on"] = dep["id"]
                    break
        if result:
            unit.update(status="built", head=result)
            repo.git("update-ref", f"refs/hxlab/pr/{uid}", result)
            built.append({"id": uid, "head": result, "files": mine})
        out[str(uid)] = unit
    keep = {k: u for k, u in reg.items() if u["fork"] != fork}
    state.save("units.json", {**keep, **out})
    return out


def run_agent(fork: str, commits: list[dict], pr_titles: dict[int, str]) -> str:
    from hxlab import agent

    empty = paths.data_dir() / "work" / "split-empty"
    empty.mkdir(parents=True, exist_ok=True)
    text = prompt(fork, commits, pr_titles)
    cmd = agent.command(empty, text, tools="", allowed=[], budget="3")
    r = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=1800)
    try:
        return str(json.loads(r.stdout).get("result", ""))
    except json.JSONDecodeError:
        return r.stdout


def split_fork(name: str, use_agent: bool = True, log=print) -> dict[str, dict]:
    from hxlab import pipeline
    from hxlab.cli import UserError

    sync = state.load("sync.json") or {}
    head = pipeline.fork_root(name, sync.get("forks", {}), pipeline.approved_forks())
    repo = state.repo()
    commits = commit_list(repo, sync["master"], head)
    log(f"fork {name}: {len(commits)} commits not in upstream")
    if not commits:
        raise UserError(f"fork {name!r} has no commits beyond upstream")
    if use_agent:
        titles = {p["number"]: p["title"] for p in state.load("prs.json", [])}
        feats = parse_features(run_agent(name, commits, titles), commits)
    else:  # one feature per commit
        feats = [{"id": c["sha"][:7], "title": c["subject"], "summary": "", "commits": [c["sha"]], "competes_with": []}
                 for c in commits]
    log(f"fork {name}: {len(feats)} features; cherry-picking each onto upstream")
    return build_units(repo, name, head, sync["master"], feats)


def unit_prs(units: dict[str, dict], approved_forks: dict[str, str], files: dict[int, list[str]]) -> list[dict]:
    """Built units whose fork is approved at the head they were split from, shaped like GitHub PRs."""
    out = []
    for u in units.values():
        if u["status"] != "built" or approved_forks.get(u["fork"]) != u["fork_head"]:
            continue
        fl = files.get(u["id"], [])
        out.append({
            "number": u["id"], "title": f"[{u['fork']}] {u['title']}", "isDraft": False, "mergeable": "UNKNOWN",
            "additions": 0, "deletions": 0, "author": {"login": f"fork:{u['fork']}"}, "labels": {"nodes": []},
            "reviews": {"nodes": []}, "files": {"nodes": [{"path": f} for f in fl]},
            "reactions": {"totalCount": 0}, "heart": {"totalCount": 0}, "closingIssuesReferences": {"nodes": []},
            "body": u["summary"], "unit": True, "competes_with": u["competes_with"], "depends_on": u["depends_on"],
        })
    return out
