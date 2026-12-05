"""Classify pull requests: kind, maturity, sensitivity, behaviour change, commands added."""
import re
import tomllib
from pathlib import Path
from typing import Literal

Tier = Literal["ready", "core", "stretch", "skip"]
MAINTAINERS = {"the-mikedavis", "archseer", "pascalkuthe", "dead10ck", "kirawi", "sudormrfbin", "gabydd"}
DEFAULT_KEYMAP = "helix-term/src/keymap/default.rs"
SENSITIVE_CODE = re.compile(r"^\+.*(std::process|Command::new|TcpStream|UnixListener|sudo)", re.M)


def _files(pr: dict) -> list[str]:
    return [f["path"] for f in pr["files"]["nodes"]]


def _labels(pr: dict) -> list[str]:
    return [l["name"] for l in pr["labels"]["nodes"]]


def classify(pr: dict) -> str:
    files = _files(pr)
    title = pr["title"].lower()
    code = [f for f in files if re.match(r"helix-[a-z-]+/src/|xtask/|helix-term/tests", f) or f.endswith(".rs")]
    if "dependencies" in _labels(pr) or (
        files and not code and all(f.endswith(("Cargo.lock", "Cargo.toml")) or f.startswith(".github") for f in files)
    ):
        return "deps/ci"
    if files and all(f.startswith(("runtime/themes", "book/")) for f in files) and any(
        f.startswith("runtime/themes") for f in files
    ):
        return "theme"
    if files and not code and all(f.startswith(("runtime/", "languages.toml", "book/")) for f in files):
        return "docs" if all(f.startswith("book/") for f in files) else "language"
    if not code:
        return "other"
    if re.match(r"^(fix|bug|fixes|correct|prevent|avoid|don't|do not|handle)\b|^fix[:(]", title) or re.search(
        r"panic|crash", title
    ):
        return "code-fix"
    if re.match(r"^(refactor|chore|perf|minor|cleanup|style|test|ci|docs?)\b", title):
        return "code-refactor"
    return "code-feature"


def maintainer_verdicts(pr: dict) -> tuple[list[str], list[str], int]:
    """(approved_by, changes_requested_by, maintainer_review_count), latest verdict per maintainer."""
    revs = [r for r in pr["reviews"]["nodes"] if r.get("author") and r["author"]["login"] in MAINTAINERS]
    last: dict[str, str] = {}
    for r in sorted(revs, key=lambda r: r.get("submittedAt") or ""):
        if r["state"] in ("APPROVED", "CHANGES_REQUESTED"):
            last[r["author"]["login"]] = r["state"]
    approved = sorted(k for k, v in last.items() if v == "APPROVED")
    changes = sorted(k for k, v in last.items() if v == "CHANGES_REQUESTED")
    return approved, changes, len(revs)


def demand(pr: dict) -> int:
    return (
        pr["reactions"]["totalCount"]
        + pr["heart"]["totalCount"]
        + sum(i["reactions"]["totalCount"] for i in pr["closingIssuesReferences"]["nodes"])
    )


def maturity(pr: dict) -> int:
    approved, changes, nrev = maintainer_verdicts(pr)
    labels = _labels(pr)
    m = 3 * len(approved) - 3 * len(changes) + min(nrev, 4)
    m += {"MERGEABLE": 2, "CONFLICTING": -1}.get(pr.get("mergeable"), 0)
    m += -4 if pr["isDraft"] else 0
    m += 2 * ("S-waiting-on-review" in labels) - 2 * ("S-waiting-on-author" in labels)
    m += -2 * ("S-needs-discussion" in labels) - 3 * ("S-experimental" in labels)
    m += -5 * ("R-wontfix" in labels) - 2 * ("S-inactive" in labels)
    m += 1 if any("test" in f for f in _files(pr)) else 0
    m += 2 if (pr.get("author") or {}).get("login") in MAINTAINERS else 0
    return m


SENSITIVE_SUFFIXES = ("Cargo.toml", "build.rs", "rust-toolchain.toml")
SENSITIVE_PREFIXES = (".cargo/", ".claude/")
SENSITIVE_NAMES = ("CLAUDE.md", "AGENTS.md")


def is_sensitive_path(f: str) -> bool:
    return f.endswith(SENSITIVE_SUFFIXES) or f.startswith(SENSITIVE_PREFIXES) or f.split("/")[-1] in SENSITIVE_NAMES


def is_sensitive(pr: dict, diff: str) -> bool:
    if any(is_sensitive_path(f) for f in _files(pr)):
        return True
    return bool(SENSITIVE_CODE.search(diff))


def changes_behaviour(pr: dict) -> bool:
    return DEFAULT_KEYMAP in _files(pr)


_STATIC = re.compile(r"^\+\s+([a-z_][a-z0-9_]*),\s*\"", re.M)
_TYPED = re.compile(r"^\+\s*name:\s*\"([^\"]+)\"", re.M)


_FILE = re.compile(r"^diff --git a/(\S+) ", re.M)
COMMAND_FILES = ("helix-term/src/commands.rs", "helix-term/src/commands/typed.rs")


def added_commands(diff: str) -> list[str]:
    """Command names a diff adds to the command files: static `name, "doc",` and typable `name: "..."`."""
    found: list[str] = []
    parts = _FILE.split(diff)  # [preamble, path1, body1, path2, body2, ...]
    for path, body in zip(parts[1::2], parts[2::2]):
        if path == COMMAND_FILES[0]:
            found += _STATIC.findall(body)
        if path in COMMAND_FILES:
            found += _TYPED.findall(body)
    return found


def load_tiers(path: Path) -> dict[int, dict]:
    if not path.exists():
        return {}
    data = tomllib.loads(path.read_text())
    return {int(k): v for k, v in data.get("pr", {}).items()}


def triage(prs: list[dict], diffs: dict[int, str], tiers: dict[int, dict]) -> dict[int, dict]:
    out = {}
    for pr in prs:
        n = pr["number"]
        diff = diffs.get(n, "")
        approved, changes, _ = maintainer_verdicts(pr)
        out[n] = {
            "number": n,
            "title": pr["title"],
            "kind": classify(pr),
            "maturity": maturity(pr),
            "demand": demand(pr),
            "draft": pr["isDraft"],
            "size": pr["additions"] + pr["deletions"],
            "changes_requested": bool(changes),
            "approved": bool(approved),
            "sensitive": is_sensitive(pr, diff),
            "behaviour": changes_behaviour(pr),
            "commands": added_commands(diff),
            "tier": tiers.get(n, {}).get("tier"),
        }
        if pr.get("unit"):
            out[n].update(unit=True, competes_with=pr.get("competes_with", []), depends_on=pr.get("depends_on"))
    return out
