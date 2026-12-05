"""The resolver agent: `claude -p` with narrow tools, checked by hxlab afterwards."""
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from hxlab import paths

PROMPT = Path(__file__).resolve().parents[2] / "prompts" / "resolve.md"
TOOLS = ["Read", "Edit", "Write", "Grep", "Glob", "Bash(hxlab sandbox-check)"]
BUDGET_USD = "2"


@dataclass
class Resolution:
    ok: bool
    rationale: str
    cost_usd: float | None = None


def prompt(pr: dict, kind: str, detail, cap: int) -> str:
    if kind == "conflict":
        task = ("Resolve the merge conflicts (marked with <<<<<<< / ======= / >>>>>>>) in: "
                + ", ".join(detail) + ". Afterwards run `hxlab sandbox-check` and fix errors your resolution caused.")
    else:
        task = ("The build fails after merging this pull request. Adapt the code so it compiles, "
                "keeping the pull request's behaviour. Errors:\n```\n" + str(detail)[-6000:] + "\n```")
    return PROMPT.read_text().format(number=pr["number"], task=task, cap=cap, title=pr.get("title", ""),
                                     body=(pr.get("body") or "")[:4000])


def resolve(wt: Path, pr: dict, kind: str, detail, cap: int) -> Resolution:
    cmd = ["claude", "-p", prompt(pr, kind, detail, cap), "--output-format", "json",
           "--allowedTools", *TOOLS, "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
           "--max-budget-usd", BUDGET_USD, "--no-session-persistence"]
    env = {**os.environ, "PATH": f"{Path(sys.executable).parent}:{os.environ.get('PATH', '')}"}
    r = subprocess.run(cmd, cwd=wt, capture_output=True, text=True, timeout=1800, env=env)
    try:
        out = json.loads(r.stdout)
    except json.JSONDecodeError:
        out = {"result": (r.stdout or r.stderr).strip()[-500:]}
    rationale = str(out.get("result", "")).strip()
    markers = _files_with_markers(wt, detail if kind == "conflict" else None)
    res = Resolution(ok=r.returncode == 0 and not markers, rationale=rationale, cost_usd=out.get("total_cost_usd"))
    _save(pr["number"], kind, res, markers)
    return res


def _files_with_markers(wt: Path, files) -> list[str]:
    names = files or [p.relative_to(wt).as_posix() for p in wt.rglob("*.rs")]
    bad = []
    for f in names:
        p = wt / f
        if p.is_file() and any(l.startswith(("<<<<<<< ", ">>>>>>> ")) for l in p.read_text(errors="replace").splitlines()):
            bad.append(f)
    return bad


def _save(n: int, kind: str, res: Resolution, markers: list[str]) -> None:
    d = paths.data_dir() / "resolutions"
    d.mkdir(exist_ok=True)
    status = "accepted" if res.ok else f"rejected (markers left in {', '.join(markers)})" if markers else "rejected"
    (d / f"{n}-{kind}.md").write_text(f"# #{n} {kind}: {status}\n\ncost: {res.cost_usd}\n\n{res.rationale}\n")


def resolver_for(prs_by_number: dict[int, dict]):
    """Adapter with the signature stack.py expects."""
    def run(wt, n, kind, detail, cap) -> bool:
        return resolve(wt, prs_by_number.get(n, {"number": n}), kind, detail, cap).ok
    return run


def limited(resolver, max_calls: int):
    """Wrap a resolver so a run makes at most `max_calls` agent calls (cost control); later calls fail."""
    count = 0

    def run(*args) -> bool:
        nonlocal count
        if count >= max_calls:
            return False
        count += 1
        return resolver(*args)

    return run
