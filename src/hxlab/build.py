"""Build a stacked channel with the probe, and install it next to earlier builds."""
import dataclasses
import json
import os
import shutil
import time
from pathlib import Path

from hxlab import paths, probe, sandbox, state, switch
from hxlab.stack import StackResult

KEEP = 3


class BuildError(Exception):
    pass


def build(channel: str, res: StackResult, parent: str | None, titles: dict[int, str], log=print) -> Path:
    repo = state.repo()
    build_id = time.strftime("%Y%m%d-%H%M") + "-" + res.head[:8]
    wt = repo.checkout("build", res.head)
    log(f"{channel}: cargo build --release ({len(res.merged)} PRs)")

    def compile_(wt):
        r = sandbox.cargo(["cargo", "build", "--release", "-p", "helix-term"], wt,
                          env={"HXLAB_CHANNEL": channel, "HXLAB_BUILD": build_id})
        return r.returncode == 0, r.stderr

    ok, probed, err = compile_with_fallback(repo, wt, res.head, compile_, log)
    if not ok:
        raise BuildError(f"{channel}: release build failed:\n" + "\n".join(err.splitlines()[-30:]))
    build_head = commit_build(repo, wt, channel, build_id)
    manifest = {
        "channel": channel, "build": build_id, "head": res.head, "build_head": build_head, "base": res.base,
        "parent": parent,
        "probe": probed, "created": int(time.time()),
        "prs": [{"n": n, "sha": sha, "title": titles.get(n, ""), "agent_lines": res.agent_lines.get(n, 0)}
                for n, sha in res.merged],
        "dropped": {str(k): v for k, v in res.dropped.items()},
        "stack": dataclasses.asdict(res)["chain"],
    }
    d = install(channel, build_id, wt, paths.target_dir() / "release" / "hx", manifest)
    repo.git("update-ref", f"refs/hxlab/build/{channel}/{build_id}", build_head)
    prune(channel)
    return d


def compile_with_fallback(repo, wt: Path, head: str, compile_, log=print) -> tuple[bool, bool, str]:
    """Build with the probe; if the probe can't be applied or breaks the build, build without it.
    Returns (ok, probed, error output)."""
    try:
        probe.apply(wt)
    except probe.ProbeError as e:
        log(f"building without the probe ({e})")
        ok, err = compile_(wt)
        return ok, False, err
    ok, err = compile_(wt)
    if ok:
        return True, True, err
    log("the build fails with the probe; retrying without it")
    repo.checkout(wt.name, head)
    ok2, err2 = compile_(wt)
    return ok2, False, err2 if not ok2 else err2


def commit_build(repo, wt: Path, channel: str, build_id: str) -> str:
    """Commit what the build added on top of the stack (probe, regenerated Cargo.lock) so the
    manifest pins exactly what was compiled."""
    repo.git("add", "-A", cwd=wt)
    if repo.git("diff", "--cached", "--quiet", cwd=wt, check=False).returncode != 0:
        repo.git("commit", "-q", "-m", f"hxlab: build {channel}@{build_id} (probe, lockfile)", cwd=wt)
    return repo.git("rev-parse", "HEAD", cwd=wt).stdout.strip()


def install(channel: str, build_id: str, wt: Path, binary: Path, manifest: dict) -> Path:
    final = paths.channels_dir() / channel / build_id
    tmp = paths.channels_dir() / channel / f".tmp-{build_id}"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        (tmp / "bin").mkdir(parents=True)
        if not binary.is_file():
            raise BuildError(f"{channel}: no binary at {binary}")
        shutil.copy2(binary, tmp / "bin" / "hx")
        shutil.copytree(wt / "runtime", tmp / "runtime", ignore=shutil.ignore_patterns("grammars"), symlinks=True)
        (tmp / "runtime" / "grammars").symlink_to(paths.grammar_dir())
        (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1))
        tmp.replace(final)
    except (OSError, BuildError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise e if isinstance(e, BuildError) else BuildError(f"{channel}: install failed: {e}") from e
    try:  # best effort: the build is installed even if this copy fails
        archive = paths.data_dir() / "manifests" / channel
        archive.mkdir(parents=True, exist_ok=True)
        (archive / f"{build_id}.json").write_text(json.dumps(manifest, indent=1))
    except OSError:
        pass
    return final


def prune(channel: str, keep: int = KEEP) -> None:
    active = switch.current()
    found = switch.builds(channel)
    for b in found[: max(0, len(found) - keep)]:
        if b.resolve() != active:
            shutil.rmtree(b)  # its manifest stays in data/manifests and its ref keeps the source


def seed_grammars(source: Path) -> int:
    """Hard-link compiled grammars (.so) from an existing Helix runtime into the shared grammar dir."""
    n = 0
    for so in source.glob("*.so"):
        dest = paths.grammar_dir() / so.name
        if dest.exists():
            continue
        try:
            os.link(so, dest)
        except OSError:
            shutil.copy2(so, dest)
        n += 1
    return n
