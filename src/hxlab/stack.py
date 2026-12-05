"""Stack PRs onto a parent commit, then verify the result builds, bisecting to drop or fix breakers."""
from dataclasses import dataclass, field
from typing import Callable

from hxlab import resolve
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


def _merge_with_resolution(repo, head, n, sha, policy, resolver):
    cap = CAPS[policy]
    with repo.worktree(head) as wt:
        repo.git("merge", "--no-ff", "--no-commit", sha, cwd=wt, check=False)
        unresolved = repo.git("diff", "--name-only", "--diff-filter=U", cwd=wt).stdout.split()
        unresolved = resolve.mechanical(repo, wt, unresolved)
        agent_files = list(unresolved)
        if unresolved:
            if cap == 0 or resolver is None:
                return None, "conflict: " + ", ".join(unresolved)
            if not resolver(wt, n, "conflict", unresolved, cap):
                return None, "conflict: agent could not resolve " + ", ".join(unresolved)
            repo.git("add", "-A", cwd=wt)
        repo.git("commit", "-q", "--no-edit", "-m", f"merge #{n}", cwd=wt)
        commit = repo.git("rev-parse", "HEAD", cwd=wt).stdout.strip()
    agent = repo.agent_lines(commit, agent_files) if agent_files else 0
    if agent > cap:
        return None, f"agent wrote {agent} lines (cap {cap})"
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
        fixed = _try_fix(repo, res.chain[i], n, err_i, policy, resolver)
        prefix_merged = res.merged[:i]
        prefix_chain = res.chain[:i]
        if fixed:
            commit, lines = fixed
            prefix_merged, prefix_chain = res.merged[: i + 1], prefix_chain + [commit]
            res.agent_lines[n] = res.agent_lines.get(n, 0) + lines
        else:
            res.dropped[n] = "breaks build: " + _first_error(err_i)
        start = prefix_chain[-1] if prefix_chain else res.base
        rest = [m for m, _ in res.merged[i + 1:]]
        tail = build_stack(repo, start, rest, policy, resolver, pins=dict(res.merged))
        res = StackResult(
            base=res.base, head=tail.head, merged=prefix_merged + tail.merged, chain=prefix_chain + tail.chain,
            dropped={**res.dropped, **tail.dropped}, agent_lines={**res.agent_lines, **tail.agent_lines},
        )


def _try_fix(repo, commit, n, err, policy, resolver):
    cap = CAPS[policy] - 0
    if cap == 0 or resolver is None:
        return None
    with repo.worktree(commit) as wt:
        if not resolver(wt, n, "compile", err, cap):
            return None
        repo.git("add", "-A", cwd=wt)
        if not repo.git("diff", "--cached", "--quiet", cwd=wt, check=False).returncode:
            return None
        repo.git("commit", "-q", "-m", f"hxlab: adapt #{n} to the stack", cwd=wt)
        fixed = repo.git("rev-parse", "HEAD", cwd=wt).stdout.strip()
    added = repo.git("diff", "--numstat", commit, fixed).stdout
    lines = sum(int(a) for a, *_ in (l.split("\t") for l in added.splitlines()) if a.isdigit())
    return (fixed, lines) if lines <= cap else None


def _first_error(err: str) -> str:
    for line in err.splitlines():
        if "error" in line:
            return line.strip()[:200]
    return err.strip().splitlines()[-1][:200] if err.strip() else "unknown error"
