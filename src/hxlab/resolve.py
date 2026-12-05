"""Mechanical conflict resolution for files where both sides' additions can simply be kept."""
import tomllib
from fnmatch import fnmatch
from pathlib import Path

TAKE_OURS = ("Cargo.lock",)
UNION = ("languages.toml", "book/src/generated/*.md", "book/src/*.md")


def mechanical(repo, wt: Path, files: list[str]) -> list[str]:
    """Resolve what can be resolved without judgment; return the files still unresolved."""
    left = []
    for f in files:
        if f in TAKE_OURS:
            repo.git("checkout", "--ours", "--", f, cwd=wt)
            repo.git("add", "--", f, cwd=wt)
        elif f.endswith(".toml") and any(fnmatch(f, pat) for pat in UNION) and _toml_additions(repo, wt, f):
            repo.git("add", "--", f, cwd=wt)
        elif not f.endswith(".toml") and any(fnmatch(f, pat) for pat in UNION) and _union(repo, wt, f):
            repo.git("add", "--", f, cwd=wt)
        else:
            left.append(f)
    return left


def _stage(repo, wt: Path, f: str, i: int) -> str | None:
    r = repo.git("show", f":{i}:{f}", cwd=wt, check=False)
    return r.stdout if r.returncode == 0 else None


def blocks(text: str) -> list[str]:
    """Split TOML text into top-level blocks, each starting at a `[table]` or `[[array]]` header line."""
    out, cur = [], []
    for line in text.splitlines(keepends=True):
        if line.startswith("[") and cur:
            out.append("".join(cur))
            cur = []
        cur.append(line)
    if cur:
        out.append("".join(cur))
    return out


def _norm(b: str) -> str:
    return b.strip()


def _toml_additions(repo, wt: Path, f: str) -> bool:
    """Both sides only added whole blocks: keep ours and append theirs' new blocks."""
    base, ours, theirs = (_stage(repo, wt, f, i) for i in (1, 2, 3))
    if None in (base, ours, theirs):
        return False
    b = {_norm(x) for x in blocks(base)}
    o = {_norm(x) for x in blocks(ours)}
    t_blocks = blocks(theirs)
    if any(x not in {_norm(y) for y in t_blocks} for x in b):
        return False  # theirs changed or removed an existing block
    new = [x for x in t_blocks if _norm(x) not in b and _norm(x) not in o]
    merged = ours.rstrip("\n") + "\n" + "".join("\n" + x.strip("\n") + "\n" for x in new)
    try:
        tomllib.loads(merged)
    except tomllib.TOMLDecodeError:
        return False
    (wt / f).write_text(merged)
    return True


def _union(repo, wt: Path, f: str) -> bool:
    stages = {}
    for i, name in ((1, "base"), (2, "ours"), (3, "theirs")):
        r = repo.git("show", f":{i}:{f}", cwd=wt, check=False)
        if r.returncode != 0:
            return False
        stages[name] = wt / f".hxlab-{name}"
        stages[name].write_text(r.stdout)
    repo.git("merge-file", "--union", str(stages["ours"]), str(stages["base"]), str(stages["theirs"]), cwd=wt, check=False)
    merged = stages["ours"].read_text()
    for p in stages.values():
        p.unlink()
    if f.endswith(".toml"):
        try:
            tomllib.loads(merged)
        except tomllib.TOMLDecodeError:
            return False
    (wt / f).write_text(merged)
    return True
