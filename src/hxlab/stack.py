"""Stack PRs onto a parent commit, then verify the result builds, bisecting to drop or fix breakers."""
from dataclasses import dataclass, field
from typing import Callable

from hxlab import resolve, store, triage
from hxlab.gitops import Repo

CAPS = {"strict": 0, "adaptive": 60, "liberal": 400}
Check = Callable[[str], tuple[bool, str]]
# resolver(wt, pr_number, kind ("conflict"|"compile"), detail, cap) -> bool
Resolver = Callable[..., bool]


class StackError(Exception):
    pass


@dataclass
class StackResult:
    base: str
    head: str
    merged: list[tuple[int, str]] = field(default_factory=list)
    chain: list[str] = field(default_factory=list)
    dropped: dict[int, str] = field(default_factory=dict)
    agent_lines: dict[int, int] = field(default_factory=dict)


def build_stack(repo: Repo, parent_head: str, prs: list[int], policy: str,
                resolver: Resolver | None = None, pins: dict[int, str] | None = None) -> StackResult:
    res = StackResult(base=parent_head, head=parent_head)
    for n in prs:
        sha = (pins or {}).get(n) or repo.rev(f"refs/hxlab/pr/{n}")
        if not sha:
            res.dropped[n] = "ref missing"
            continue
        m = repo.merge_tree(res.head, sha)
        if m.clean:
            commit, agent = repo.commit(m.tree, [res.head, sha], f"merge #{n}"), 0
        else:
            commit, agent = _replayed(repo, res.head, n, sha, policy)
            if commit is None:
                commit, agent = _merge_with_resolution(repo, res.head, n, sha, policy, resolver)
            if commit is None:
                res.dropped[n] = agent
                continue
        res.head = commit
        res.merged.append((n, sha))
        res.chain.append(commit)
        if agent:
            res.agent_lines[n] = agent
    return res


def _has_markers(path) -> bool:
    try:
        return any(l.startswith(("<<<<<<< ", ">>>>>>> ")) for l in path.read_text(errors="replace").splitlines())
    except (FileNotFoundError, IsADirectoryError):
        return False


def _rr_snapshot(repo) -> dict[str, bool]:
    rr = repo.path / "rr-cache"
    return {d.name: (d / "postimage").exists() for d in rr.iterdir()} if rr.is_dir() else {}


def _rr_forget(repo, before: dict[str, bool]) -> None:
    """Remove resolutions recorded since `before`, so a rejected resolution is never replayed."""
    import shutil

    rr = repo.path / "rr-cache"
    if not rr.is_dir():
        return
    for d in rr.iterdir():
        if d.name not in before:
            shutil.rmtree(d, ignore_errors=True)
        elif not before[d.name]:
            (d / "postimage").unlink(missing_ok=True)


def _replayed(repo, head, n, sha, policy):
    """An earlier resolution of this PR head carried onto `head` (no agent), checked like a fresh one."""
    commit = store.replay_merge(repo, head, n, sha)
    if commit is None:
        return None, 0
    changes = repo.agent_changes(commit, exclude=list(resolve.TAKE_OURS))
    agent = sum(changes.values())
    if agent > CAPS[policy] or any(triage.is_sensitive_path(f) for f in changes):
        return None, 0
    return commit, agent


def _record(repo, n, kind, commit, resolver, source="agent"):
    st = getattr(resolver, "state", {}) if resolver else {}
    last = st.get("last") if source == "agent" else None
    store.record(repo, n, kind, commit, rationale=getattr(last, "rationale", ""),
                 cost_usd=getattr(last, "cost_usd", None), source=source, channel=st.get("channel", ""))


def _merge_with_resolution(repo, head, n, sha, policy, resolver):
    cap = CAPS[policy]
    recorded = _rr_snapshot(repo)
    with repo.worktree(head) as wt:
        repo.git("-c", "rerere.autoUpdate=false", "merge", "--no-ff", "--no-commit", sha, cwd=wt, check=False)
        conflicted = repo.git("diff", "--name-only", "--diff-filter=U", cwd=wt).stdout.split()
        left = resolve.mechanical(repo, wt, conflicted)
        mechanical = [f for f in conflicted if f not in left]
        marked = [f for f in left if _has_markers(wt / f)]
        replayed = [f for f in left if f not in marked]  # rerere wrote an earlier agent resolution
        carried = store.carry_files(repo, head, n, sha, marked) if marked else None
        if carried:  # files an earlier resolution of this PR head still resolves; the agent gets the rest
            tree, files = carried
            repo.git("checkout", tree, "--", *files, cwd=wt)
            marked = [f for f in marked if f not in files]
            replayed += files
        if marked:
            if cap == 0 or resolver is None:
                return None, "conflict: " + ", ".join(marked)
            if not resolver(wt, n, "conflict", marked, cap):
                if getattr(resolver, "state", {}).get("exhausted"):
                    return None, f"conflict: agent call limit reached ({', '.join(marked)})"
                return None, "conflict: agent could not resolve " + ", ".join(marked)
        repo.git("add", "-A", cwd=wt)
        repo.git("commit", "-q", "--no-edit", "-m", f"merge #{n}", cwd=wt)
        commit = repo.git("rev-parse", "HEAD", cwd=wt).stdout.strip()
    if not (marked or replayed):
        return commit, 0
    changes = repo.agent_changes(commit, exclude=mechanical)
    agent = sum(changes.values())
    sensitive = sorted(f for f in changes if triage.is_sensitive_path(f))
    reason = None
    if sensitive:
        reason = "agent changed sensitive path " + ", ".join(sensitive)
    elif agent > cap:
        reason = f"agent wrote {agent} lines (cap {cap})" + (" (recorded resolution)" if replayed and not marked else "")
    if reason:
        _rr_forget(repo, recorded)
        return None, reason
    _record(repo, n, "conflict", commit, resolver, "agent" if marked else "carried" if carried else "rerere")
    return commit, agent


def bisect(chain: list[str], check: Check) -> int:
    """Index of the first failing commit, given the last one fails and the parent passes."""
    lo, hi = 0, len(chain) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if check(chain[mid])[0]:
            lo = mid + 1
        else:
            hi = mid
    return lo


def verify(repo: Repo, res: StackResult, policy: str, check: Check, resolver: Resolver | None = None) -> StackResult:
    while True:
        ok, err = check(res.head)
        if ok:
            return res
        if not res.merged:
            raise StackError(f"parent build fails:\n{err[-2000:]}")
        i = bisect(res.chain, check)
        if i == 0 and not check(res.base)[0]:
            raise StackError("parent build fails")
        n, _ = res.merged[i]
        err_i = check(res.chain[i])[1] if i != len(res.chain) - 1 else err
        fixed = _try_fix(repo, res.chain[i], n, err_i, policy, resolver, res.agent_lines.get(n, 0), check)
        prefix_merged = res.merged[:i]
        prefix_chain = res.chain[:i]
        prefix_agent = {m: res.agent_lines[m] for m, _ in res.merged[:i] if m in res.agent_lines}
        if fixed:
            commit, lines = fixed
            prefix_merged, prefix_chain = res.merged[: i + 1], prefix_chain + [commit]
            prefix_agent[n] = res.agent_lines.get(n, 0) + lines
        else:
            res.dropped[n] = "breaks build: " + _first_error(err_i)
        start = prefix_chain[-1] if prefix_chain else res.base
        rest = [m for m, _ in res.merged[i + 1:]]
        tail = build_stack(repo, start, rest, policy, resolver, pins=dict(res.merged))
        res = StackResult(
            base=res.base, head=tail.head, merged=prefix_merged + tail.merged, chain=prefix_chain + tail.chain,
            dropped={**res.dropped, **tail.dropped},
            agent_lines={},
        )
        kept = {m for m, _ in res.merged}
        res.agent_lines = {m: v for m, v in {**prefix_agent, **tail.agent_lines}.items() if m in kept}


def _try_fix(repo, commit, n, err, policy, resolver, used, check):
    """Ask the agent to make the stack compile at `commit`; accept only a fix within the PR's remaining
    cap, touching no sensitive path, that actually passes the check."""
    cap = CAPS[policy] - used
    if cap <= 0:
        return None
    replayed = store.replay_fix(repo, commit, n)
    if replayed:
        lines, files = _fix_size(repo, commit, replayed)
        if lines <= cap and not any(triage.is_sensitive_path(f) for f in files) and check(replayed)[0]:
            return replayed, lines
    if resolver is None:
        return None
    with repo.worktree(commit) as wt:
        if not resolver(wt, n, "compile", err, cap):
            return None
        repo.git("add", "-A", cwd=wt)
        if not repo.git("diff", "--cached", "--quiet", cwd=wt, check=False).returncode:
            return None
        repo.git("commit", "-q", "-m", f"hxlab: adapt #{n} to the stack", cwd=wt)
        fixed = repo.git("rev-parse", "HEAD", cwd=wt).stdout.strip()
    lines, files = _fix_size(repo, commit, fixed)
    if lines > cap or any(triage.is_sensitive_path(f) for f in files):
        return None
    if not check(fixed)[0]:
        return None
    _record(repo, n, "compile", fixed, resolver)
    return fixed, lines


def _fix_size(repo, a, b) -> tuple[int, list[str]]:
    rows = [l.split("\t") for l in repo.git("diff", "--numstat", a, b).stdout.splitlines()]
    return sum(int(x) + int(y) for x, y, _ in rows if x.isdigit() and y.isdigit()), [f for *_, f in rows]


def _first_error(err: str) -> str:
    for line in err.splitlines():
        if "error" in line:
            return line.strip()[:200]
    return err.strip().splitlines()[-1][:200] if err.strip() else "unknown error"
