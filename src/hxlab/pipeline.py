"""Stack a channel and its ancestors, with caching per level."""
import dataclasses
import tomllib

from hxlab import channels, paths, sandbox, state, stack
from hxlab.stack import StackResult

ROOT = state.ROOT


def load_forks():
    from hxlab import forks

    return forks.load_forks(ROOT / "forks.toml", paths.config_dir() / "forks.toml")


def load_channels() -> dict[str, channels.Channel]:
    chans = channels.load_channels(ROOT / "channels.toml", paths.config_dir() / "channels.toml")
    for name, f in load_forks().items():
        if "channel" in f.mode and f"fork-{name}" not in chans:
            chans[f"fork-{name}"] = channels.Channel(name=f"fork-{name}", parent=None, base=f"fork:{name}")
    return chans


def _approved_table(table: str) -> dict:
    p = paths.config_dir() / "approved.toml"
    return tomllib.loads(p.read_text()).get(table, {}) if p.exists() else {}


def approved() -> dict[int, str]:
    return {int(k): v for k, v in _approved_table("pr").items()}


def approved_forks() -> dict[str, str]:
    return dict(_approved_table("fork"))


def fork_root(name: str, synced: dict[str, str], approved: dict[str, str]) -> str:
    """The commit a fork channel builds: the approved head, only while it is still the fork's head."""
    from hxlab.cli import UserError

    head = synced.get(name)
    if not head:
        raise UserError(f"fork {name!r} is not synced (check forks.toml and run `hxlab sync`)")
    if name not in approved:
        raise UserError(f"fork {name!r} is unreviewed code: run `hxlab approve fork:{name}` first")
    if approved[name] != head:
        raise UserError(f"fork {name!r} has new commits since you approved it: run `hxlab approve fork:{name}` again")
    return head


def cargo_check(repo) -> stack.Check:
    def check(commit: str) -> tuple[bool, str]:
        wt = repo.checkout("check", commit)
        try:
            r = sandbox.cargo(["cargo", "check", "--workspace", "--all-targets", "--message-format", "short"], wt)
        except sandbox.UnapprovedSource as e:
            return False, f"error: {e}"  # bisect finds the PR that brought it in
        return r.returncode == 0, r.stderr

    return check


def latest_release(repo) -> str:
    tags = repo.git("tag", "--list", "[0-9]*", "--sort=-creatordate").stdout.split()
    return repo.rev(tags[0])


def keep(repo, name: str, sha: str) -> None:
    """Point refs/hxlab/<name> at a commit so git gc never prunes stacks or builds."""
    repo.git("update-ref", f"refs/hxlab/{name}", sha)


def _save(name: str, res: StackResult, prs: list[int], pins: dict[int, str], repo=None) -> None:
    d = dataclasses.asdict(res)
    d["selection"] = prs
    d["pins"] = {str(n): pins.get(n) for n in prs}
    if repo is not None:
        keep(repo, f"stack/{name}", res.head)
    stacks = paths.data_dir() / "stacks"
    stacks.mkdir(exist_ok=True)
    state.save(f"stacks/{name}.json", d)


def _cached(name: str, base: str, prs: list[int], pins: dict[int, str]) -> StackResult | None:
    d = state.load(f"stacks/{name}.json")
    if not d or d["base"] != base or d.pop("selection") != prs:
        return None
    if d.pop("pins", None) != {str(n): pins.get(n) for n in prs}:
        return None  # a selected PR (merged or dropped) has a new head: retry it
    res = StackResult(**{**d, "merged": [tuple(x) for x in d["merged"]],
                         "dropped": {int(k): v for k, v in d["dropped"].items()},
                         "agent_lines": {int(k): v for k, v in d["agent_lines"].items()}})
    if any(pins.get(n) != sha for n, sha in res.merged):
        return None
    return res


RETRYABLE = ("conflict", "breaks build", "agent wrote")


def retry_candidates(ancestors: list[tuple[str, StackResult]], policy: str) -> list[int]:
    """PRs an ancestor with a stricter policy dropped that this channel's policy might still merge."""
    out = []
    for anc_policy, res in ancestors:
        if stack.CAPS[policy] <= stack.CAPS[anc_policy]:
            continue
        out += [n for n, why in res.dropped.items() if why.startswith(RETRYABLE) and n not in out]
    return sorted(out)


def channel_overview(chans: dict, triaged: dict, approved: dict, clean: set, builds: dict[str, int],
                     active: str | None, stacked: dict[str, dict]) -> list[dict]:
    """One row per channel: parent, policy, PRs it selects, last stack result, builds, pending approvals."""
    rows = []
    for name, ch in chans.items():
        taken: set[int] = set()
        for anc in channels.lineage(name, chans)[:-1]:
            if anc.parent is not None:
                taken |= set(channels.select(anc, triaged, approved, clean, taken))
        sel = [] if ch.parent is None else channels.select(ch, triaged, approved, clean, taken)
        everyone = {n for n in triaged} if ch.parent is None else None
        wants_unapproved = [] if everyone is not None else sorted(
            n for n in channels.select(ch, triaged, {n: t.get("sha") for n, t in triaged.items()}, clean, taken)
            if triaged[n]["sensitive"] and approved.get(n) != triaged[n].get("sha"))
        st = stacked.get(name)
        rows.append({
            "name": name, "parent": ch.parent, "policy": ch.policy if ch.parent else "-",
            "base": ch.base, "selected": len(sel),
            "merged": len(st["merged"]) if st else None, "dropped": len(st["dropped"]) if st else None,
            "builds": builds.get(name, 0), "active": name == active, "needs_approval": wants_unapproved,
        })
    return rows


def order_with_retries(selected: list[int], retry: list[int], triaged: dict) -> list[int]:
    """The channel's own PRs first (they get the agent budget), then retries of ancestors' drops."""
    return channels.merge_order(selected, triaged) + channels.merge_order(retry, triaged)


def resolve_channel(name: str, chans: dict) -> None:
    """Add an on-demand pr-N channel; reject unknown names with a message."""
    from hxlab.cli import UserError

    if name in chans:
        return
    if name.startswith("pr-"):
        if not name[3:].isdigit():
            raise UserError(f"{name!r} is not a PR channel; use pr-<number>, e.g. pr-13133")
        chans[name] = channels.pr_channel(int(name[3:]))
        return
    raise UserError(f"unknown channel {name!r}; channels: {', '.join(sorted(chans))}, or pr-<number>")


def stack_channel(name: str, use_agent: bool = True, check=None, log=print, fresh: bool = False,
                  agent_limit: int = 150) -> tuple[StackResult, list[channels.Channel]]:
    chans = load_channels()
    resolve_channel(name, chans)
    lin = channels.lineage(name, chans)
    repo = state.repo()
    sync = state.load("sync.json")
    if not sync:
        raise RuntimeError("run `hxlab sync` first")
    triaged = state.triaged()
    pins = {n: t["sha"] for n, t in triaged.items()}
    clean, ok = set(sync["clean"]), approved()
    from hxlab import locks

    fork_ok = approved_forks()
    sandbox.ALLOWED_GIT = locks.allowed(repo, sync["master"], {**{str(k): v for k, v in ok.items()},
                                                               **{f"fork:{k}": v for k, v in fork_ok.items()}})
    check = check or cargo_check(repo)
    from hxlab import store

    store.keep_rerere(repo)
    resolver = None
    if use_agent:
        from hxlab import agent

        prs_meta = {p["number"]: p for p in state.load("prs.json", [])}
        resolver = None  # created per channel below, so resolutions are filed under the channel
    head = sync["master"]
    res = StackResult(base=head, head=head)
    taken: set[int] = set()
    ancestors: list[tuple[str, StackResult]] = []
    for ch in lin:
        if ch.parent is None:
            if ch.base.startswith("fork:"):
                head = fork_root(ch.base[5:], sync.get("forks", {}), fork_ok)
            else:
                head = latest_release(repo) if ch.base == "release" else sync["master"]
            res = StackResult(base=head, head=head)
            continue
        prs = channels.select(ch, triaged, ok, clean, taken)
        retry = [n for n in retry_candidates(ancestors, ch.policy) if n not in prs and n in triaged]
        prs = order_with_retries(prs, retry, triaged)
        cached = None if (fresh and ch.name == name) else _cached(ch.name, head, prs, pins)
        if cached:
            log(f"{ch.name}: up to date ({len(cached.merged)} PRs)")
            res = cached
        else:
            log(f"{ch.name}: stacking {len(prs)} PRs onto {head[:9]} (policy {ch.policy})")
            if use_agent:
                resolver = agent.limited(agent.resolver_for(prs_meta, ch.name), agent_limit)
            res = stack.build_stack(repo, head, prs, ch.policy, resolver, pins=pins)
            keep(repo, f"last/{ch.name}", res.head)  # a failed check later must not let gc take the stack
            log(f"{ch.name}: {len(res.merged)} merged, {len(res.dropped)} dropped; checking the build")
            res = stack.verify(repo, res, ch.policy, check, resolver)
            last = dataclasses.asdict(res)
            last["selection"] = prs
            state.save(f"stacks/{ch.name}.last.json", last)  # always: what the channel holds now
            st = getattr(resolver, "state", {}) if resolver else {}
            if st.get("exhausted") or st.get("errors"):
                log(f"{ch.name}: not caching this result (agent limit reached or agent errors); next run retries")
                keep(repo, f"stack/{ch.name}", res.head)
            else:
                _save(ch.name, res, prs, pins, repo)
            log(f"{ch.name}: builds with {len(res.merged)} PRs ({len(res.dropped)} dropped)")
        taken |= {n for n, _ in res.merged}
        ancestors.append((ch.policy, res))
        head = res.head
    try:
        store.write_index(repo)
    except Exception as e:  # the readable index is regenerated next time; never fail a build over it
        log(f"warning: could not update the resolution store index: {e}")
    return res, lin
