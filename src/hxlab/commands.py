"""Subcommand registrations."""
import json
from pathlib import Path

from hxlab import lock, state
from hxlab.cli import UserError, register


def _locked(fn, args):
    with lock.locked():
        return fn(args)


def _sync(args):
    info = state.sync(Path(args.reference).expanduser() if args.reference else None)
    print(f"master {info['master'][:9]}: {info['prs']} open PRs, {info['fetched']} fetched, "
          f"{info['clean']} merge cleanly into master")
    if info.get("stale"):
        print(f"warning: {info['stale']} PRs could not be re-fetched; their local copies may be out of date")


p = register("sync", "Fetch upstream master and all open pull requests, then triage them.")
p.add_argument("--reference", help="an existing local Helix checkout to borrow git objects from")
p.set_defaults(func=lambda a: _locked(_sync, a))


def _triage(args):
    print(f"triaged {state.retriage()} PRs")


p = register("triage", "Re-triage the synced PRs (after editing tiers.toml); no network.")
p.set_defaults(func=lambda a: _locked(_triage, a))


def _stack(args):
    from hxlab import pipeline

    res, _ = pipeline.stack_channel(args.channel, use_agent=not args.no_agent, fresh=args.fresh,
                                    agent_limit=args.agent_limit)
    for n, why in sorted(res.dropped.items()):
        print(f"  dropped #{n}: {why}")


p = register("stack", "Stack a channel's PRs (and its parents') and check that the result builds.")
p.add_argument("channel")
p.add_argument("--no-agent", action="store_true", help="never call the resolver agent (drop instead)")
p.add_argument("--fresh", action="store_true", help="restack this channel even if nothing changed")
p.add_argument("--agent-limit", type=int, default=150, help="max resolver-agent calls per channel (default 150)")
p.set_defaults(func=lambda a: _locked(_stack, a))


def _sandbox_check(args):
    import os

    from hxlab import sandbox

    r = sandbox.cargo(["cargo", "check", "--workspace", "--all-targets", "--message-format", "short"], Path(os.getcwd()))
    errors = [l for l in r.stderr.splitlines() if "error" in l or "warning: unused" in l]
    print("\n".join(errors[-80:]) if r.returncode else "cargo check passed")
    return r.returncode


p = register("sandbox-check", "Run cargo check on the current directory inside the sandbox.")
p.set_defaults(func=_sandbox_check)


def _build_channel(name: str, use_agent: bool, fresh: bool = False, agent_limit: int = 150):
    from hxlab import build, pipeline

    res, lin = pipeline.stack_channel(name, use_agent=use_agent, fresh=fresh, agent_limit=agent_limit)
    titles = {p["number"]: p["title"] for p in state.load("prs.json", [])}
    d = build.build(name, res, lin[-1].parent, titles)
    print(f"{name}: installed {d.name} ({len(res.merged)} PRs, {len(res.dropped)} dropped)")


def _build(args):
    from hxlab import build

    try:
        _build_channel(args.channel, not args.no_agent, args.fresh, args.agent_limit)
    except build.BuildError as e:
        raise UserError(str(e))


p = register("build", "Stack (if needed) and build a channel; keeps the last 3 builds.")
p.add_argument("channel")
p.add_argument("--no-agent", action="store_true")
p.add_argument("--fresh", action="store_true")
p.add_argument("--agent-limit", type=int, default=150, help="max resolver-agent calls per channel (default 150)")
p.set_defaults(func=lambda a: _locked(_build, a))


def _up(args):
    from hxlab import build

    if not args.no_sync:
        _sync(args)
    failed = []
    for ch in args.channels:
        try:
            _build_channel(ch, not args.no_agent, agent_limit=args.agent_limit)
        except (build.BuildError, Exception) as e:  # one channel failing must not stop the others
            print(f"{ch}: failed: {e}")
            failed.append(ch)
    return 1 if failed else 0


p = register("up", "Sync, then stack and build the given channels (default: fixes next).")
p.add_argument("channels", nargs="*", default=["fixes", "next"])
p.add_argument("--no-sync", action="store_true")
p.add_argument("--no-agent", action="store_true")
p.add_argument("--agent-limit", type=int, default=150, help="max resolver-agent calls per channel (default 150)")
p.add_argument("--reference", help="local Helix checkout to borrow git objects from on first sync")
p.set_defaults(func=lambda a: _locked(_up, a))


def _list(args):
    import json

    from hxlab import switch

    cur = switch.current()
    for ch in switch.channels_with_builds():
        for b in switch.builds(ch):
            m = json.loads((b / "manifest.json").read_text())
            mark = "*" if b == cur else " "
            print(f"{mark} {ch:10} {b.name}  {len(m['prs']):4} PRs  {len(m['dropped']):4} dropped")
    if cur is None:
        print("(no active build; `hxlab use <channel>`)")


p = register("list", "List installed builds; * marks the active one.")
p.set_defaults(func=_list)


def _use(args):
    from hxlab import switch

    b = switch.use(args.spec, force=args.force)
    print(f"now using {b.parent.name}@{b.name}; run it with {switch.write_shim()}")


p = register("use", "Make a channel build the active `hx` (channel or channel@build).")
p.add_argument("spec")
p.add_argument("--force", action="store_true", help="switch even if the build rejects your config")
p.set_defaults(func=_use)


def _run(args):
    from hxlab import switch

    return switch.run(args.spec, args.args)


p = register("run", "Run a channel build once without switching: hxlab run next -- file.md")
p.add_argument("spec")
p.add_argument("args", nargs="*")
p.set_defaults(func=_run)


def _grammars(args):
    from hxlab import build

    print(f"linked {build.seed_grammars(Path(args.source).expanduser())} grammars")


p = register("grammars", "Share compiled grammars from an existing Helix runtime (hard links).")
p.add_argument("source", help="e.g. ~/programing_linux/helix/runtime/grammars")
p.set_defaults(func=_grammars)


def _log(args):
    import datetime
    import time

    from hxlab import logs

    since = int(time.time()) - args.days * 86400 if args.days else None
    for e in logs.events(since):
        if args.channel and e.get("ch") != args.channel:
            continue
        when = datetime.datetime.fromtimestamp(e.get("t", 0)).strftime("%Y-%m-%d %H:%M")
        detail = {k: v for k, v in e.items() if k not in ("t", "ev", "ch", "b", "pid", "bt")}
        print(f"{when} {e.get('ch', ''):8} {e.get('ev', ''):8} {json.dumps(detail)[:160]}")
    if logs.skipped_lines():
        print(f"({logs.skipped_lines()} damaged lines skipped)")


p = register("log", "Show everything the probe and hxlab recorded locally.")
p.add_argument("--channel")
p.add_argument("--days", type=int, default=0, help="only the last N days")
p.set_defaults(func=_log)


def _feedback(args):
    from hxlab import logs

    e = logs.feedback(" ".join(args.text))
    print(f"noted for {e['ch'] or 'no active build'}{'@' + e['b'] if e['b'] else ''}")


p = register("feedback", "Record a note about the active build (from Helix: :sh hxlab feedback ...).")
p.add_argument("text", nargs="+")
p.set_defaults(func=_feedback)


def _report(args):
    from hxlab import logs, report

    triaged = state.triaged()
    s = report.summary(list(logs.events()), report.load_manifests(),
                       {n: t.get("commands", []) for n, t in triaged.items()})
    print("Channels:")
    for ch, c in sorted(s["channels"].items()):
        print(f"  {ch or '?':10} sessions {c['sessions']:4}  crashes {c['crashes']:3}  abnormal exits {c['abnormal_exits']:3}")
        for note in c["feedback"][-5:]:
            print(f"      feedback: {note}")
    used = {n: p for n, p in s["prs"].items() if p["commands"] or p["crash_sessions"]}
    print(f"PRs with recorded use or crashes ({len(used)} of {len(s['prs'])} in builds):")
    for n, p in sorted(used.items(), key=lambda kv: -sum(kv[1]["commands"].values())):
        title = triaged.get(n, {}).get("title", "")[:50]
        print(f"  #{n:<6} {title:50} uses {sum(p['commands'].values()):4}  crash sessions {p['crash_sessions']}/{p['sessions']}")


p = register("report", "Per channel: sessions, crashes, feedback. Per PR: its commands' use and crashes.")
p.set_defaults(func=_report)


def _whatsnew(args):
    from hxlab import report, switch

    found = switch.builds(args.channel)
    if len(found) < 2:
        raise UserError(f"{args.channel} needs two builds to compare (has {len(found)})")
    old, new = (json.loads((b / "manifest.json").read_text()) for b in found[-2:])
    w = report.whatsnew(old, new)
    print(f"{args.channel}: {found[-2].name} -> {found[-1].name}")
    for label in ("added", "updated", "removed"):
        for p in w[label]:
            print(f"  {label:8} #{p['n']:<6} {p.get('title', '')[:70]}")


p = register("whatsnew", "What changed between a channel's two newest builds.")
p.add_argument("channel")
p.set_defaults(func=_whatsnew)


def _approve(args):
    import re

    from hxlab import locks, paths, pipeline

    triaged = state.triaged()
    master = (state.load("sync.json") or {}).get("master")
    approved = pipeline.approved()
    master_git = locks.git_sources(state.repo().git("show", f"{master}:Cargo.lock", check=False).stdout) if master else set()
    forks_ok = pipeline.approved_forks()
    fork_heads = (state.load("sync.json") or {}).get("forks", {})
    numbers = []
    for item in args.pr:
        if item.startswith("fork:"):
            name = item[5:]
            head = fork_heads.get(name)
            if not head:
                raise UserError(f"fork {name!r} is not synced (see forks.toml, then `hxlab sync`)")
            repo = state.repo()
            base = repo.git("merge-base", master, head, check=False).stdout.strip()
            ahead = repo.git("rev-list", "--count", f"{base}..{head}", check=False).stdout.strip()
            files = repo.git("diff", "--name-only", f"{base}...{head}", check=False).stdout.split()
            from hxlab import triage as _tr
            sens = [f for f in files if _tr.is_sensitive_path(f)]
            lock = repo.git("show", f"{head}:Cargo.lock", check=False).stdout
            print(f"\nfork {name} at {head[:9]}: {ahead} commits ahead of its base, {len(files)} files changed")
            if sens:
                print("  build/dependency files changed: " + ", ".join(sens[:20]))
            new_git = sorted(locks.git_sources(lock) - master_git)
            if new_git:
                print("  git dependencies: " + ", ".join(new_git))
            if not args.yes and input(f"Approve fork {name} at {head[:9]}? [y/N] ").strip().lower() != "y":
                print("not approved")
                continue
            forks_ok[name] = head
            print(f"approved fork {name} at {head[:9]}")
        elif item.isdigit():
            numbers.append(int(item))
        else:
            raise UserError(f"{item!r}: give a PR number or fork:<name>")
    for n in numbers:
        t = triaged.get(n)
        if not t:
            raise UserError(f"#{n} is not a synced open PR")
        diff = (paths.data_dir() / "diffs" / f"{n}.diff").read_text()
        print(f"\n#{n} {t['title']}\nhead {t['sha']}")
        if not args.yes:
            for b in re.split(r"(?=^diff --git )", diff, flags=re.M):
                m = re.match(r"diff --git a/(\S+) ", b)
                if m and (m.group(1).endswith(("Cargo.toml", "build.rs", "rust-toolchain.toml"))
                          or m.group(1).startswith((".cargo/", ".claude/"))):
                    print(b)
            risky = [l for l in diff.splitlines() if re.match(r"^\+.*(std::process|Command::new|TcpStream|UnixListener|sudo)", l)]
            if risky:
                print("Lines that run processes, open sockets or use sudo:\n" + "\n".join(risky[:60]))
        lock = state.repo().git("show", f"{t['sha']}:Cargo.lock", check=False).stdout
        new_git = sorted(locks.git_sources(lock) - master_git)
        if new_git:
            print("Git dependencies pinned by this PR's Cargo.lock (only these commits will be allowed):")
            print("\n".join(f"  {g}" for g in new_git))
        if not args.yes and input(f"Approve #{n} at {t['sha'][:9]}? [y/N] ").strip().lower() != "y":
            print("not approved")
            continue
        approved[n] = t["sha"]
        print(f"approved #{n} at {t['sha'][:9]}")
    body = "# PRs and forks approved for channels, pinned to the reviewed head commit.\n[pr]\n" + "".join(
        f'{n} = "{sha}"\n' for n, sha in sorted(approved.items()))
    body += "\n[fork]\n" + "".join(f'{k} = "{v}"\n' for k, v in sorted(forks_ok.items()))
    (paths.config_dir() / "approved.toml").write_text(body)


p = register("approve", "Review sensitive PRs' build/dependency changes and pin them for channels.")
p.add_argument("pr", nargs="+", help="PR numbers and/or fork:<name>")
p.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
p.set_defaults(func=_approve)


def _channels(args):
    from hxlab import pipeline, switch

    chans = pipeline.load_channels()
    sync = state.load("sync.json") or {}
    cur = switch.current()
    builds = {ch: len(switch.builds(ch)) for ch in chans}
    stacked = {ch: state.load(f"stacks/{ch}.json") for ch in chans}
    rows = pipeline.channel_overview(chans, state.triaged(), pipeline.approved(), set(sync.get("clean", [])),
                                     builds, cur.parent.name if cur else None,
                                     {k: v for k, v in stacked.items() if v})
    print(f"{'':2}{'channel':9} {'parent':8} {'policy':9} {'selects':>7} {'last stack':>18} {'builds':>6}  waiting for approval")
    for r in rows:
        last = f"{r['merged']} in, {r['dropped']} out" if r["merged"] is not None else "not stacked"
        parent = r["parent"] or ("release" if r["base"] == "release" else "upstream")
        appr = " ".join(f"#{n}" for n in r["needs_approval"][:6]) + (" …" if len(r["needs_approval"]) > 6 else "")
        print(f"{'*' if r['active'] else ' ':2}{r['name']:9} {parent:8} {r['policy']:9} {r['selected']:7} {last:>18} {r['builds']:6}  {appr}")
    print("  pr-<N>   master   strict   one PR, built on request (hxlab build pr-13133)")
    if not sync:
        print("(run `hxlab sync` to see PR counts)")


p = register("channels", "List every channel: parent, policy, PRs, last stack, builds, pending approvals.")
p.set_defaults(func=_channels)


def _split(args):
    from hxlab import split

    units = split.split_fork(args.fork, use_agent=not args.no_agent)
    state.retriage()
    for u in units.values():
        dep = f" (needs #{u['depends_on']})" if u["depends_on"] else ""
        comp = f" competes with {' '.join('#' + str(n) for n in u['competes_with'])}" if u["competes_with"] else ""
        print(f"  #{u['id']} {u['status']:11} {u['title'][:60]}{dep}{comp}")


p = register("split", "Split an approved fork into features that behave like PRs (one agent session).")
p.add_argument("fork")
p.add_argument("--no-agent", action="store_true", help="one feature per commit instead of asking the agent")
p.set_defaults(func=lambda a: _locked(_split, a))


def _forks(args):
    from hxlab import pipeline

    heads = (state.load("sync.json") or {}).get("forks", {})
    ok = pipeline.approved_forks()
    units = state.load("units.json", {})
    for name, f in pipeline.load_forks().items():
        head = heads.get(name)
        status = "not synced" if not head else ("approved" if ok.get(name) == head else
                                                "new commits; re-approve" if name in ok else "needs approval")
        n_units = sum(1 for u in units.values() if u["fork"] == name and u["status"] == "built")
        print(f"  {name:9} {status:24} units {n_units:3}  {','.join(f.mode):14} {f.about[:60]}")


p = register("forks", "List followed forks, their approval state and feature units.")
p.set_defaults(func=_forks)


def _mixes(args):
    from hxlab import mixes

    r = mixes.analyze(args.on, use_judge=args.judge)
    t = r["titles"]
    print(f"\nSuggested mix on top of {r['on']} ({len(r['overall'])} PRs/features with no competing "
          f"duplicates):")
    for n in r["overall"]:
        print(f"  #{n:<8} {t[str(n)][:70]}")
    print("\nBy area:")
    for g, ns in sorted(r["groups"].items()):
        print(f"  {g}: " + ", ".join(f"#{n}" for n in ns))
    if r["needs_agent"]:
        print(f"\n{len(r['needs_agent'])} pairs in the mix conflict textually; the agent resolves those when you build it:")
        print("  " + "  ".join(f"#{a}+#{b}" for a, b in r["needs_agent"][:20]))
    comp = r["competing"]
    if comp:
        print("\nDuplicates (the mix keeps one of each): " + "  ".join(f"#{a} vs #{b}" for a, b in comp[:20]))
    if r["maybe_overlap"]:
        print("\nIn the mix but touching the same area; worth a look: "
              + "  ".join(f"#{a}+#{b}" for a, b in r["maybe_overlap"][:20]))
    for pair, verdict in r.get("judged", {}).items():
        if not verdict.startswith("complementary"):
            print(f"  agent: #{pair.replace('+', ' vs #')}: {verdict}")
    if r["depends"]:
        print("\nBuilt on another PR: " + "  ".join(f"#{b} needs #{a}" for b, a in list(r["depends"].items())[:20]))
    print(f"\n{len(r['conflicts'])} conflicting pairs, {len(r['competing'])} competing pairs, "
          f"{len(r['skipped'])} skipped (approval, conflicts with {r['on']}, or broke its build). Details: "
          "~/.local/share/hxlab/mixes.json")
    if args.apply:
        mixes.apply_to_mine(r["overall"])
        print("Wrote the suggested mix into channel `mine` (~/.config/hxlab/channels.toml); "
              "build it with `hxlab build mine`.")


p = register("mixes", "Find which curated PRs and fork features work together on top of a channel.")
p.add_argument("--on", default="master", help="master (default: how candidates fit each other) or a channel")
p.add_argument("--apply", action="store_true", help="write the suggested mix into channel `mine`")
p.add_argument("--judge", action="store_true", help="ask the agent (one call, ~$0.30) which same-area pairs really clash")
p.set_defaults(func=lambda a: _locked(_mixes, a))


def _store(args):
    from hxlab import store

    repo = state.repo()
    if args.action == "import":
        n = store.import_existing(repo)
        print(f"recorded {n} resolutions from earlier runs")
    elif args.action == "index":
        store.write_index(repo)
    elif args.action == "push":
        if not args.remote:
            raise UserError("usage: hxlab store push <remote>")
        store.push(repo, args.remote)
        print(f"pushed refs/resolutions/* and the readable index (as `main`) to {args.remote}")
        return
    elif args.action == "pull":
        if not args.remote:
            raise UserError("usage: hxlab store pull <remote>")
        print(f"adopted {store.pull(repo, args.remote)} resolutions from {args.remote}")
        store.write_index(repo)
        return
    elif args.action == "show":
        recs = store.load().get(str(args.remote or ""), [])
        if not recs:
            raise UserError("usage: hxlab store show <pr> (a PR with recorded resolutions)")
        for r in sorted(recs, key=lambda r: r["created"]):
            print(f"== {r['id']} {r['kind']} {r['created']} {r['source']} {r['agent_lines']} lines "
                  f"cost {r['cost_usd']}\n{r['rationale']}\n")
            print(store.diff(repo, r))
        return
    recs = store.load()
    total = sum(len(v) for v in recs.values())
    cost = sum(r["cost_usd"] or 0 for v in recs.values() for r in v)
    by_src: dict[str, int] = {}
    for v in recs.values():
        for r in v:
            by_src[r["source"]] = by_src.get(r["source"], 0) + 1
    print(f"{total} resolutions for {len(recs)} PRs ({', '.join(f'{n} {s}' for s, n in sorted(by_src.items()))}); "
          f"they cost ${cost:.2f} to make")
    print("readable index: git -C ~/.local/share/hxlab/helix.git show refs/hxlab/store:README.md")


p = register("store", "Recorded agent resolutions: list, show <pr>, import (earlier runs), index, push/pull <remote>.")
p.add_argument("action", nargs="?", default="list", choices=["list", "show", "import", "index", "push", "pull"])
p.add_argument("remote", nargs="?", help="remote (push/pull) or PR number (show)")
p.set_defaults(func=lambda a: _locked(_store, a) if a.action in ("import", "pull", "index") else _store(a))
