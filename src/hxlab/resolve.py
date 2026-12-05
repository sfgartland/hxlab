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
            if not _toml_additions(repo, wt, f, check_languages=False):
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
    out, cur, array_key = [], [], None
    for line in text.splitlines(keepends=True):
        if line.startswith("["):
            key = line.strip().strip("[]").strip()
            sub = array_key is not None and key.startswith(array_key + ".")
            if not sub:
                if cur:
                    out.append("".join(cur))
                    cur = []
                array_key = key if line.startswith("[[") else None
        cur.append(line)
    if cur:
        out.append("".join(cur))
    return out


def _norm(b: str) -> str:
    return b.strip()


def _identity(block: str) -> str:
    lines = block.splitlines()
    head = lines[0].strip() if lines else ""
    if head.startswith("[["):
        keys = [l.strip() for l in lines[1:] if l.strip().startswith(("name ", "name=", "version ", "version="))]
        name = [k for k in keys if k.startswith("name")][:1]
        if head == "[[package]]":  # Cargo.lock: one block per name and version
            name += [k for k in keys if k.startswith("version")][:1]
        if name:
            return head + " " + " ".join(name)
    return head


def _merge_text(repo, wt: Path, base: str, ours: str, theirs: str) -> str:
    files = {}
    for name, text in (("base", base), ("ours", ours), ("theirs", theirs)):
        files[name] = wt / f".hxlab-{name}"
        files[name].write_text(text)
    repo.git("merge-file", "--union", str(files["ours"]), str(files["base"]), str(files["theirs"]), cwd=wt, check=False)
    out = files["ours"].read_text()
    for p in files.values():
        p.unlink()
    return out


def _toml_additions(repo, wt: Path, f: str, check_languages: bool = True) -> bool:
    """Three-way merge block by block (blocks matched by header and name), union inside each block."""
    base, ours, theirs = (_stage(repo, wt, f, i) for i in (1, 2, 3))
    if None in (base, ours, theirs):
        return False
    B = {_identity(b): b for b in blocks(base)}
    O = [(_identity(b), b) for b in blocks(ours)]
    T = {_identity(b): b for b in blocks(theirs)}
    if len(B) != len(blocks(base)) or len(T) != len(blocks(theirs)) or len(dict(O)) != len(O):
        return False  # ambiguous block identities
    out = []
    for ident, ob in O:
        if ident in T and ident in B:
            if _norm(T[ident]) == _norm(B[ident]):
                out.append(ob)
            elif _norm(ob) == _norm(B[ident]):
                out.append(T[ident])
            else:
                out.append(_merge_text(repo, wt, B[ident], ob, T[ident]))
        elif ident in B:  # theirs removed it
            if _norm(ob) != _norm(B[ident]):
                return False
        else:
            out.append(ob)  # new in ours (or ours-only)
    ours_ids = {i for i, _ in O}
    for ident, tb in T.items():
        if ident not in ours_ids and ident not in B:
            out.append(tb)
    merged = "".join(x if x.endswith("\n") else x + "\n" for x in out)
    try:
        data = tomllib.loads(merged)
    except tomllib.TOMLDecodeError:
        return False
    names = [l.get("name") for l in data.get("language", [])] if check_languages else []
    if len(names) != len(set(names)):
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
