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
    try:
        probe.apply(wt)
        probed = True
    except probe.ProbeError as e:
        log(f"{channel}: building without the probe ({e})")
        probed = False
    log(f"{channel}: cargo build --release ({len(res.merged)} PRs)")
    r = sandbox.cargo(["cargo", "build", "--release", "-p", "helix-term"], wt,
                      env={"HXLAB_CHANNEL": channel, "HXLAB_BUILD": build_id})
    if r.returncode != 0:
        raise BuildError(f"{channel}: release build failed:\n" + "\n".join(r.stderr.splitlines()[-30:]))
    manifest = {
        "channel": channel, "build": build_id, "head": res.head, "base": res.base, "parent": parent,
        "probe": probed, "created": int(time.time()),
        "prs": [{"n": n, "sha": sha, "title": titles.get(n, ""), "agent_lines": res.agent_lines.get(n, 0)}
                for n, sha in res.merged],
        "dropped": {str(k): v for k, v in res.dropped.items()},
        "stack": dataclasses.asdict(res)["chain"],
    }
    d = install(channel, build_id, wt, paths.target_dir() / "release" / "hx", manifest)
    repo.git("update-ref", f"refs/hxlab/build/{channel}/{build_id}", res.head)
    prune(channel)
    return d


def install(channel: str, build_id: str, wt: Path, binary: Path, manifest: dict) -> Path:
    final = paths.channels_dir() / channel / build_id
    tmp = paths.channels_dir() / channel / f".tmp-{build_id}"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        (tmp / "bin").mkdir(parents=True)
        if not binary.is_file():
            raise BuildError(f"no binary at {binary}")
        shutil.copy2(binary, tmp / "bin" / "hx")
        shutil.copytree(wt / "runtime", tmp / "runtime", ignore=shutil.ignore_patterns("grammars"), symlinks=True)
        (tmp / "runtime" / "grammars").symlink_to(paths.grammar_dir())
        (tmp / "manifest.json").write_text(json.dumps(manifest, indent=1))
        tmp.replace(final)
        archive = paths.data_dir() / "manifests" / channel
        archive.mkdir(parents=True, exist_ok=True)
        (archive / f"{build_id}.json").write_text(json.dumps(manifest, indent=1))
    except (OSError, BuildError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise e if isinstance(e, BuildError) else BuildError(f"install failed: {e}") from e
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
