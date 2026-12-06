"""The resolution store: every accepted agent resolution, kept, reused when code moves, and shareable.

A resolution is a git commit in hxlab's clone of Helix, held by refs/resolutions/<pr>/<id>:
- conflict: the resolved merge M (parents: the stack head it was made on, the PR head),
- compile: the fix commit F (parent: the merge commit it fixes).
Reuse is a 3-way merge of the earlier result onto the new head (`merge-tree --merge-base=<old head>`),
so it survives upstream changes and a different stack order. A readable index (README, meta.toml,
resolution.diff, rationale.md per resolution, and rr-cache) is regenerated from the commits onto
refs/hxlab/store, which `push` publishes as a Helix fork's `main` branch.
"""
import datetime
import os
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

from hxlab import paths, state, triage

REF = "refs/resolutions"
INDEX_REF = "refs/hxlab/store"
STATE = "store.json"
TRY = 3  # earlier resolutions tried per PR before asking the agent
HINT_CHARS = 4000


def load() -> dict[str, list[dict]]:
    return state.load(STATE, {})


def _save(recs: dict) -> None:
    state.save(STATE, recs)


def _parents(repo, commit: str) -> list[str]:
    return repo.git("rev-list", "--parents", "-n", "1", commit).stdout.split()[1:]


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def keep_rerere(repo) -> None:
    """rr-cache entries are the cheapest replay; never let gc prune them."""
    repo.git("config", "gc.rerereResolved", "36500")
    repo.git("config", "gc.rerereUnresolved", "36500")


def record(repo, n: int, kind: str, commit: str, rationale: str = "", cost_usd=None, source: str = "agent",
           channel: str = "", created: str | None = None) -> dict | None:
    """Keep `commit` as a resolution of PR `n` and remember what it was for. Idempotent."""
    recs = load()
    rid = commit[:12]
    if any(r["id"] == rid for r in recs.get(str(n), [])):
        return None
    ps = _parents(repo, commit)
    if kind == "conflict":
        if len(ps) != 2:
            return None
        onto, pr_sha = ps
        changes = repo.agent_changes(commit)
    else:
        onto = ps[0]
        mp = _parents(repo, onto)
        pr_sha = mp[1] if len(mp) == 2 else ""
        changes = _numstat(repo, onto, commit)
    master = repo.rev("refs/hxlab/master")
    upstream = repo.git("merge-base", onto, master, check=False).stdout.strip() if master else ""
    repo.git("update-ref", f"{REF}/{n}/{rid}", commit)
    rec = {"pr": n, "id": rid, "kind": kind, "commit": commit, "onto": onto, "pr_sha": pr_sha,
           "upstream": upstream, "files": sorted(changes), "agent_lines": sum(changes.values()),
           "cost_usd": cost_usd, "source": source, "channel": channel, "created": created or _now(),
           "rationale": rationale.strip()}
    recs.setdefault(str(n), []).append(rec)
    _save(recs)
    return rec


def _numstat(repo, a: str, b: str) -> dict[str, int]:
    out = repo.git("diff", "--numstat", a, b).stdout
    rows = [l.split("\t") for l in out.splitlines()]
    return {f: int(x) + int(y) for x, y, f in rows if x.isdigit() and y.isdigit()}


def _usable(repo, n: int, kind: str, pr_sha: str) -> list[dict]:
    """Records that may be replayed: same PR head (never carry an older head's code along), newest first."""
    out = [r for r in load().get(str(n), []) if r["kind"] == kind and r["pr_sha"] == pr_sha]
    out = [r for r in out if repo.rev(r["commit"]) and repo.rev(r["onto"])]
    return sorted(out, key=lambda r: r["created"], reverse=True)[:TRY]


def _carry(repo, old_base: str, head: str, old_result: str) -> str | None:
    """Tree of `old_result`'s change (relative to `old_base`) applied onto `head`, or None if it conflicts."""
    r = repo.git("merge-tree", "--write-tree", "--no-messages", f"--merge-base={old_base}", head, old_result,
                 check=False)
    return r.stdout.split("\n", 1)[0].strip() if r.returncode == 0 else None


def replay_merge(repo, head: str, n: int, sha: str) -> str | None:
    """A merge of PR `n` (head `sha`) onto `head`, carried over from an earlier resolution; no agent."""
    for rec in _usable(repo, n, "conflict", sha):
        tree = _carry(repo, rec["onto"], head, rec["commit"])
        if tree:
            return repo.commit(tree, [head, sha], f"merge #{n}\n\nhxlab: replayed resolution {rec['id']}")
    return None


def carry_files(repo, head: str, n: int, sha: str, files: list[str]) -> tuple[str, list[str]] | None:
    """When a whole earlier resolution no longer carries over, some of its files may: returns (tree,
    files of `files` that the earlier resolution of this PR head resolves cleanly onto `head`)."""
    for rec in _usable(repo, n, "conflict", sha):
        r = repo.git("merge-tree", "--write-tree", "--name-only", "--no-messages", f"--merge-base={rec['onto']}",
                     head, rec["commit"], check=False)
        if r.returncode not in (0, 1):
            continue
        tree, *conflicted = [l for l in r.stdout.splitlines() if l]
        ok = [f for f in files if f not in conflicted
              and repo.git("cat-file", "-e", f"{tree}:{f}", check=False).returncode == 0]
        if ok:
            return tree, ok
    return None


def replay_fix(repo, commit: str, n: int) -> str | None:
    """A compile fix for PR `n` at `commit`, carried over from an earlier fix; no agent."""
    ps = _parents(repo, commit)
    sha = ps[1] if len(ps) == 2 else ""
    for rec in _usable(repo, n, "compile", sha):
        tree = _carry(repo, rec["onto"], commit, rec["commit"])
        if tree and tree != repo.git("rev-parse", f"{commit}^{{tree}}").stdout.strip():
            return repo.commit(tree, [commit], f"hxlab: adapt #{n} to the stack\n\nreplayed fix {rec['id']}")
    return None


def diff(repo, rec: dict) -> str:
    if rec["kind"] == "conflict":
        return repo.git("show", "--cc", "--format=", rec["commit"], check=False).stdout
    return repo.git("diff", rec["onto"], rec["commit"], check=False).stdout


def hint(repo, n: int, kind: str) -> str:
    """The newest earlier resolution of this PR (any head), for the agent to adapt rather than redo."""
    recs = [r for r in load().get(str(n), []) if r["kind"] == kind and repo.rev(r["commit"])]
    if not recs:
        return ""
    rec = max(recs, key=lambda r: r["created"])
    d = diff(repo, rec)
    if len(d) > HINT_CHARS:
        d = d[:HINT_CHARS] + "\n[... truncated]"
    return (f"Resolution {rec['id']} of this pull request on an older base ({rec['created'][:10]}). The code "
            f"has moved since, so adapt it rather than copy it.\nIts explanation: {rec['rationale'][:1500]}\n"
            f"Its diff (combined diff: lines starting with ++ or -- are the resolution itself):\n{d}")


# ---- readable index -------------------------------------------------------------------------------

README = """# hxlab resolution store

Conflict resolutions and build fixes that hxlab made while stacking open Helix
pull requests into test builds. Each one is a real git commit under `refs/resolutions/<pr>/<id>`;
the files here are generated from those commits so they can be read and reviewed.

- `resolutions/<pr>/<id>/resolution.diff`: what the resolver wrote. For a conflict this is a combined
  diff of the merge; lines starting with `++` or `--` are the resolution itself, not either side.
- `resolutions/<pr>/<id>/meta.toml`: the PR head it was made for, the stack head it was made on, the
  upstream commit underneath, files, size, cost, and where it came from.
- `resolutions/<pr>/<id>/rationale.md`: the resolver's explanation.
- `rerere/`: git rerere records (preimage/postimage per conflict), usable as is in `.git/rr-cache`.

hxlab reuses a resolution only for the same PR head, by merging it onto the new stack with git's
3-way merge, and checks it like a fresh one (size cap, sensitive paths, the build).

Use with hxlab: `hxlab store pull <this repo's url>`; publish your own with `hxlab store push <remote>`.

## Pull requests

| PR | title | resolutions |
|----|-------|-------------|
"""


def _toml_value(v) -> str:
    if v is None:
        return '""'
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    s = str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{s}"'


META_KEYS = ("pr", "id", "kind", "commit", "onto", "pr_sha", "upstream", "files", "agent_lines", "cost_usd",
             "source", "channel", "created")


def write_index(repo) -> str | None:
    """Regenerate the readable tree from the records and commit it onto refs/hxlab/store."""
    recs = load()
    titles = {p["number"]: p.get("title", "") for p in state.load("prs.json", [])}
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "tree"  # the temporary index lives beside it, never inside
        root.mkdir()
        rows = []
        for key in sorted(recs, key=int):
            kept = [r for r in recs[key] if repo.rev(r["commit"])]
            if not kept:
                continue
            title = titles.get(int(key), "")
            rows.append(f"| #{key} | {title.replace('|', '/')} | {len(kept)} |")
            for r in kept:
                d = root / "resolutions" / key / r["id"]
                d.mkdir(parents=True)
                (d / "meta.toml").write_text("".join(f"{k} = {_toml_value(r.get(k))}\n" for k in META_KEYS)
                                             + f"title = {_toml_value(title)}\n")
                (d / "resolution.diff").write_text(diff(repo, r))
                (d / "rationale.md").write_text((r.get("rationale") or "(no explanation recorded)") + "\n")
        (root / "README.md").write_text(README + "\n".join(rows) + "\n")
        rr = repo.path / "rr-cache"
        if rr.is_dir():
            for e in rr.iterdir():
                if (e / "postimage").exists():
                    shutil.copytree(e, root / "rerere" / e.name)
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(td) / ".index")}
        g = ["git", "-c", "user.name=hxlab", "-c", "user.email=hxlab@localhost", f"--git-dir={repo.path}",
             f"--work-tree={root}"]
        subprocess.run([*g, "add", "-A", "."], env=env, check=True, capture_output=True)
        tree = subprocess.run([*g, "write-tree"], env=env, check=True, capture_output=True, text=True).stdout.strip()
    prev = repo.rev(INDEX_REF)
    if prev and repo.git("rev-parse", f"{prev}^{{tree}}").stdout.strip() == tree:
        return prev
    commit = repo.commit(tree, [prev] if prev else [], f"{sum(len(v) for v in recs.values())} resolutions")
    repo.git("update-ref", INDEX_REF, commit)
    return commit


# ---- sharing --------------------------------------------------------------------------------------

def push(repo, remote: str) -> None:
    write_index(repo)
    repo.git("push", "--quiet", remote, f"+{REF}/*:{REF}/*", f"+{INDEX_REF}:refs/heads/main")


def pull(repo, remote: str) -> int:
    """Fetch someone's store; adopt resolutions we don't have and their rerere records. Returns new count."""
    repo.git("fetch", "--quiet", "--no-tags", remote, f"+{REF}/*:{REF}/*", "+refs/heads/main:refs/hxlab/store-pulled")
    tree = "refs/hxlab/store-pulled"
    names = repo.git("ls-tree", "-r", "--name-only", tree).stdout.split()
    have = {r["id"] for rs in load().values() for r in rs}
    added = 0
    recs = load()
    for name in names:
        parts = name.split("/")
        if parts[0] == "resolutions" and parts[-1] == "meta.toml":
            meta = tomllib.loads(repo.git("show", f"{tree}:{name}").stdout)
            if meta["id"] in have or not repo.rev(meta["commit"]):
                continue
            rationale = repo.git("show", f"{tree}:{'/'.join(parts[:-1])}/rationale.md", check=False).stdout
            rec = {k: meta.get(k) for k in META_KEYS}
            rec.update(pr=int(meta["pr"]), source="pulled", rationale=rationale.strip())
            recs.setdefault(str(rec["pr"]), []).append(rec)
            have.add(meta["id"])
            added += 1
        elif parts[0] == "rerere" and len(parts) == 3:
            dest = repo.path / "rr-cache" / parts[1] / parts[2]
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(subprocess.run(["git", f"--git-dir={repo.path}", "show", f"{tree}:{name}"],
                                                capture_output=True, check=True).stdout)
    _save(recs)
    return added


# ---- porting earlier runs -------------------------------------------------------------------------

def _notes() -> dict[int, list[tuple[str, str, float | None, str, str]]]:
    """Rationale notes hxlab wrote before the store existed: pr -> [(stamp, rationale, cost, kind, channel)]."""
    out: dict[int, list] = {}
    for f in (paths.data_dir() / "resolutions").glob("*/*.md"):
        stem = f.stem.split("-")
        if len(stem) < 4 or not stem[0].isdigit():
            continue
        text = f.read_text(errors="replace")
        head, _, rest = text.partition("\n")
        if "accepted" not in head:
            continue
        cost = None
        body = rest
        if rest.lstrip().startswith("cost:"):
            line, _, body = rest.lstrip().partition("\n")
            try:
                cost = float(line.split(":", 1)[1])
            except ValueError:
                pass
        channel = "" if f.parent.name == "_" else f.parent.name
        out.setdefault(int(stem[0]), []).append((stem[2] + stem[3], body.strip(), cost, stem[1], channel))
    return out


def import_existing(repo, log=print) -> int:
    """Record resolved merges and fixes left by earlier runs: reachable from refs/hxlab/* or dangling."""
    keep_rerere(repo)
    reach = repo.git("log", "--format=%H", "--glob=refs/hxlab/stack", "--glob=refs/hxlab/build",
                     "--glob=refs/hxlab/last", "--not", "refs/hxlab/master", check=False).stdout.split()
    log("looking for commits earlier runs left behind (git fsck, about a minute)...")
    fsck = repo.git("fsck", "--unreachable", "--no-reflogs", "--no-progress", check=False).stdout
    dangling = [l.split()[2] for l in fsck.splitlines() if l.startswith("unreachable commit")]
    commits = list(dict.fromkeys(reach + dangling))
    notes = _notes()
    added = 0
    for i in range(0, len(commits), 500):
        out = repo.git("log", "--no-walk=unsorted", "--format=%H %ct %P%x09%s", *commits[i:i + 500]).stdout
        for line in out.splitlines():
            meta, _, subject = line.partition("\t")
            sha, ct, *ps = meta.split()
            created = datetime.datetime.fromtimestamp(int(ct)).isoformat(timespec="seconds")
            if subject.startswith("merge #") and len(ps) == 2:
                n, kind = int(subject.split("#")[1].split()[0]), "conflict"
                if repo.merge_tree(ps[0], ps[1]).clean:
                    continue
                if any(triage.is_sensitive_path(f) for f in repo.agent_changes(sha, exclude=["Cargo.lock"])):
                    continue  # hxlab never accepts these; a dangling one was rejected
            elif subject.startswith("hxlab: adapt #") and len(ps) == 1:
                n, kind = int(subject.split("#")[1].split()[0]), "compile"
            else:
                continue
            stamp = created.replace("-", "").replace("T", "").replace(":", "")
            cands = [x for x in notes.get(n, []) if x[3] == kind] or notes.get(n, [])
            note = min(cands, key=lambda x: abs(int(x[0][:12]) - int(stamp[:12])), default=None)
            if record(repo, n, kind, sha, rationale=note[1] if note else "", cost_usd=note[2] if note else None,
                      source="ported", channel=note[4] if note else "", created=created):
                added += 1
    write_index(repo)
    return added
