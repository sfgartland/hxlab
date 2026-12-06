"""Git operations on hxlab's own bare clone of Helix."""
import contextlib
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

UPSTREAM = "https://github.com/helix-editor/helix"
IDENTITY = ["-c", "user.name=hxlab", "-c", "user.email=hxlab@localhost"]


class GitError(Exception):
    pass


@dataclass
class MergeResult:
    clean: bool
    tree: str
    conflicts: list[str] = field(default_factory=list)


class Repo:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.work_root = self.path.parent / "work"

    def git(self, *args: str, check: bool = True, cwd: Path | None = None) -> subprocess.CompletedProcess:
        cmd = ["git", *IDENTITY, "-C", str(cwd or self.path), *args]
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")  # Helix has non-UTF-8 test files
        if check and r.returncode != 0:
            raise GitError(f"git {' '.join(args)}: {r.stderr.strip()}")
        return r

    def ensure_clone(self, url: str = UPSTREAM, reference: Path | None = None) -> None:
        if (self.path / "HEAD").exists():
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        cmd = ["git", "clone", "--bare", "--quiet"]
        if reference:
            cmd += ["--reference-if-able", str(reference), "--dissociate"]
        r = subprocess.run([*cmd, url, str(self.path)], capture_output=True, text=True)
        if r.returncode != 0:
            raise GitError(f"clone failed: {r.stderr.strip()}")
        self.git("config", "rerere.enabled", "true")
        self.git("config", "rerere.autoUpdate", "false")  # replayed resolutions must stay visible
        self.git("config", "gc.rerereResolved", "36500")  # resolutions cost money; never prune them
        self.git("config", "gc.rerereUnresolved", "36500")

    def fetch_master(self) -> str:
        self.git("fetch", "--quiet", "origin", "+refs/heads/master:refs/hxlab/master", "--tags")
        return self.rev("refs/hxlab/master")

    def fetch_prs(self, numbers: list[int], batch: int = 200) -> set[int]:
        nums = list(numbers)
        for i in range(0, len(nums), batch):
            specs = [f"+refs/pull/{n}/head:refs/hxlab/pr/{n}" for n in nums[i:i + batch]]
            r = self.git("fetch", "--quiet", "origin", *specs, check=False)
            if r.returncode != 0:  # a missing ref fails the batch; retry one by one
                for s in specs:
                    self.git("fetch", "--quiet", "origin", s, check=False)
        return {n for n in nums if self.rev(f"refs/hxlab/pr/{n}")}

    def fetch_prs_report(self, numbers: list[int]) -> tuple[set[int], set[int]]:
        """(PRs with a local ref, PRs whose fetch failed so the local ref may be out of date)."""
        nums = list(numbers)
        stale = set()
        for i in range(0, len(nums), 200):
            specs = [f"+refs/pull/{n}/head:refs/hxlab/pr/{n}" for n in nums[i:i + 200]]
            if self.git("fetch", "--quiet", "origin", *specs, check=False).returncode != 0:
                for n, s in zip(nums[i:i + 200], specs):
                    if self.git("fetch", "--quiet", "origin", s, check=False).returncode != 0:
                        stale.add(n)
        have = {n for n in nums if self.rev(f"refs/hxlab/pr/{n}")}
        return have, stale & have

    def fetch_fork(self, name: str, url: str, branch: str) -> str | None:
        """Fetch a fork's branch to refs/hxlab/fork/<name>; None if it can't be fetched."""
        r = self.git("fetch", "--quiet", "--no-tags", url, f"+refs/heads/{branch}:refs/hxlab/fork/{name}", check=False)
        return self.rev(f"refs/hxlab/fork/{name}") if r.returncode == 0 else None

    def rev(self, ref: str) -> str | None:
        r = self.git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
        return r.stdout.strip() or None

    def merge_tree(self, base: str, ref: str) -> MergeResult:
        r = self.git("merge-tree", "--write-tree", "--name-only", "--no-messages", base, ref, check=False)
        lines = r.stdout.strip().split("\n")
        if r.returncode == 0:
            return MergeResult(True, lines[0])
        if r.returncode == 1:
            return MergeResult(False, lines[0], [l for l in lines[1:] if l])
        raise GitError(f"merge-tree {base} {ref}: {r.stderr.strip()}")

    def commit(self, tree: str, parents: list[str], msg: str) -> str:
        args = ["commit-tree", tree, "-m", msg]
        for p in parents:
            args += ["-p", p]
        return self.git(*args).stdout.strip()

    def diff(self, base: str, ref: str) -> str:
        return self.git("diff", f"{base}...{ref}", check=False).stdout

    @contextlib.contextmanager
    def worktree(self, commit: str):
        self.work_root.mkdir(parents=True, exist_ok=True)
        wt = Path(tempfile.mkdtemp(prefix="wt-", dir=self.work_root))
        self.git("worktree", "add", "--quiet", "--detach", "--force", str(wt), commit)
        try:
            yield wt
        finally:
            self.git("worktree", "remove", "--force", str(wt), check=False)
            shutil.rmtree(wt, ignore_errors=True)
            self.git("worktree", "prune", check=False)

    def checkout(self, name: str, commit: str) -> Path:
        """A persistent worktree (stable path keeps cargo's incremental cache valid) moved to `commit`."""
        wt = self.work_root / name
        if not (wt / ".git").exists():
            self.work_root.mkdir(parents=True, exist_ok=True)
            self.git("worktree", "prune", check=False)
            self.git("worktree", "add", "--quiet", "--detach", "--force", str(wt), commit)
        else:
            self.git("checkout", "--quiet", "--detach", "--force", commit, cwd=wt)
            self.git("clean", "-fdxq", cwd=wt)
        return wt

    def agent_changes(self, merge_commit: str, exclude: list[str] = ()) -> dict[str, int]:
        """Per file, lines the merge added or removed relative to both parents (`++`/`--` in the combined
        diff): what whoever resolved the merge wrote, as opposed to what either side brought."""
        spec = ["--", "."] + [f":(exclude){f}" for f in exclude]
        out = self.git("show", "--cc", "--format=", merge_commit, *spec).stdout
        changes: dict[str, int] = {}
        current = None
        for l in out.splitlines():
            if l.startswith("diff --cc ") or l.startswith("diff --combined "):
                current = l.split(" ", 2)[2]
            elif current and ((l.startswith("++") and not l.startswith("+++ ")) or
                              (l.startswith("--") and not l.startswith("--- "))):
                changes[current] = changes.get(current, 0) + 1
        return changes

    def agent_lines(self, merge_commit: str, paths: list[str] | None = None) -> int:
        """Lines in a merge result that exist in neither parent (combined diff `++` lines)."""
        out = self.git("show", "--cc", "--format=", merge_commit, "--", *(paths or [])).stdout
        return sum(1 for l in out.splitlines() if l.startswith("++") and not l.startswith("+++"))
