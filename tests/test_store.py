import shutil
import subprocess
import types

from conftest import sh

from hxlab import sandbox, stack, store
from hxlab.gitops import Repo

LONG = "".join(f"line{i}\n" for i in range(1, 13))


def setup(upstream, tmp_path, prs, name="clone.git"):
    for n, files in prs.items():
        upstream.pr(n, files)
    r = Repo(tmp_path / name)
    r.ensure_clone(url=str(upstream.path))
    r.fetch_master()
    r.fetch_prs(list(prs))
    return r


def base_long(upstream):
    (upstream.path / "a.txt").write_text(LONG)
    sh(upstream.path, "add", "a.txt"); sh(upstream.path, "commit", "-qm", "long a")


def fake_resolver(text="line1\nA+B\n", calls=None):
    """Resolves a.txt's conflict by writing both sides' line 2 together, like an agent would."""
    def run(wt, n, kind, detail, cap):
        if calls is not None:
            calls.append((n, kind))
        body = (wt / "a.txt").read_text()  # keep everything after the conflict block (upstream's edits)
        (wt / "a.txt").write_text(text + body.split(">>>>>>> ", 1)[1].split("\n", 1)[1])
        run.state["last"] = types.SimpleNamespace(rationale=f"kept both line-2 edits of #{n}", cost_usd=0.25)
        return True
    run.state = {"errors": 0, "channel": "next"}
    return run


def two_conflicting(upstream, tmp_path):
    base_long(upstream)
    return setup(upstream, tmp_path, {1: {"a.txt": LONG.replace("line2", "A")},
                                      2: {"a.txt": LONG.replace("line2", "B")}})


def test_accepted_agent_resolution_is_recorded_with_its_rationale(upstream, tmp_path):
    r = two_conflicting(upstream, tmp_path)
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", fake_resolver())
    assert [n for n, _ in res.merged] == [1, 2]
    [rec] = store.load()["2"]
    assert rec["kind"] == "conflict" and rec["source"] == "agent" and rec["channel"] == "next"
    assert rec["rationale"] == "kept both line-2 edits of #2" and rec["cost_usd"] == 0.25
    assert rec["pr_sha"] == r.rev("refs/hxlab/pr/2") and rec["files"] == ["a.txt"]
    assert r.rev(f"refs/resolutions/2/{rec['id']}") == res.head


def test_resolution_is_carried_onto_moved_upstream_without_the_agent(upstream, tmp_path):
    r = two_conflicting(upstream, tmp_path)
    stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", fake_resolver())
    # upstream moves (line 11 changes) and rerere is gone: only the store can avoid a new agent call
    sh(upstream.path, "checkout", "-q", "master")
    (upstream.path / "a.txt").write_text(LONG.replace("line11", "upstream11"))
    sh(upstream.path, "commit", "-qam", "upstream moves")
    r.fetch_master()
    shutil.rmtree(r.path / "rr-cache", ignore_errors=True)
    calls = []
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", fake_resolver(calls=calls))
    assert calls == [] or calls == [(1, "conflict")]  # PR 1 itself may conflict with upstream; PR 2 must not
    assert (2, "conflict") not in calls
    text = r.git("show", f"{res.head}:a.txt").stdout
    assert "A+B" in text and "upstream11" in text
    assert [n for n, _ in res.merged] == [1, 2]


def test_resolution_of_an_older_pr_head_is_only_a_hint(upstream, tmp_path):
    r = two_conflicting(upstream, tmp_path)
    stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", fake_resolver())
    up = upstream.path  # PR 2 gets a new head
    sh(up, "checkout", "-q", "pr2")
    (up / "a.txt").write_text(LONG.replace("line2", "B2"))
    sh(up, "commit", "-qam", "pr 2 v2")
    sh(up, "update-ref", "refs/pull/2/head", "HEAD")
    sh(up, "checkout", "-q", "master")
    r.fetch_prs([2])
    shutil.rmtree(r.path / "rr-cache", ignore_errors=True)
    calls = []
    stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", fake_resolver(calls=calls))
    assert (2, "conflict") in calls
    h = store.hint(r, 2, "conflict")
    assert "older base" in h and "A+B" in h and "kept both line-2 edits" in h


def test_replay_obeys_the_policy_cap(upstream, tmp_path):
    r = two_conflicting(upstream, tmp_path)
    stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", fake_resolver())
    shutil.rmtree(r.path / "rr-cache", ignore_errors=True)
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "strict")
    assert 2 in res.dropped


def test_compile_fix_is_recorded_and_replayed(upstream, tmp_path):
    r = setup(upstream, tmp_path, {1: {"b.txt": "b\n"}, 2: {"c.txt": "needs fix\n"}})

    def check(commit):
        t = r.git("show", f"{commit}:c.txt", check=False)
        return (t.returncode != 0 or "fixed" in t.stdout), "c.txt needs fix"

    def fixer(wt, n, kind, detail, cap):
        (wt / "c.txt").write_text("fixed\n")
        fixer.state["last"] = types.SimpleNamespace(rationale="adapted c.txt", cost_usd=0.1)
        return True
    fixer.state = {"errors": 0}
    head = r.rev("refs/hxlab/master")
    res = stack.verify(r, stack.build_stack(r, head, [1, 2], "adaptive"), "adaptive", check, fixer)
    assert [n for n, _ in res.merged] == [1, 2]
    [rec] = store.load()["2"]
    assert rec["kind"] == "compile" and rec["rationale"] == "adapted c.txt"

    def no_agent(*a):
        raise AssertionError("agent called although a recorded fix applies")
    no_agent.state = {}
    res2 = stack.verify(r, stack.build_stack(r, head, [1, 2], "adaptive"), "adaptive", check, no_agent)
    assert [n for n, _ in res2.merged] == [1, 2]
    assert "fixed" in r.git("show", f"{res2.head}:c.txt").stdout


def test_index_is_readable_and_push_pull_roundtrips(upstream, tmp_path):
    r = two_conflicting(upstream, tmp_path)
    stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", fake_resolver())
    store.write_index(r)
    [rec] = store.load()["2"]
    files = r.git("ls-tree", "-r", "--name-only", store.INDEX_REF).stdout.split()
    d = f"resolutions/2/{rec['id']}"
    assert {"README.md", f"{d}/meta.toml", f"{d}/resolution.diff", f"{d}/rationale.md"} <= set(files)
    assert any(f.startswith("rerere/") for f in files)
    assert not any(f.startswith(".") for f in files)
    assert "++A+B" in r.git("show", f"{store.INDEX_REF}:{d}/resolution.diff").stdout

    hub = tmp_path / "hub.git"
    subprocess.run(["git", "init", "-q", "--bare", str(hub)], check=True)
    store.push(r, str(hub))
    assert "README.md" in sh(hub, "ls-tree", "--name-only", "main")

    # someone else, with their own clone and empty store, pulls it and gets the replay
    shutil.move(str(tmp_path / "data"), str(tmp_path / "data-mine"))
    other = Repo(tmp_path / "other.git")
    other.ensure_clone(url=str(upstream.path))
    other.fetch_master(); other.fetch_prs([1, 2])
    assert store.pull(other, str(hub)) == 1
    [got] = store.load()["2"]
    assert got["source"] == "pulled" and got["rationale"] == "kept both line-2 edits of #2"
    assert (other.path / "rr-cache").is_dir()
    shutil.rmtree(other.path / "rr-cache")
    res = stack.build_stack(other, other.rev("refs/hxlab/master"), [1, 2], "adaptive", None)
    assert [n for n, _ in res.merged] == [1, 2]


def test_import_finds_resolved_merges_left_by_earlier_runs(upstream, tmp_path, monkeypatch):
    r = two_conflicting(upstream, tmp_path)
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", fake_resolver())
    # pretend this ran before the store existed: no records, the stack commit dangling, a note on disk
    (tmp_path / "data" / "hxlab" / "store.json").unlink()
    for ref in r.git("for-each-ref", "--format=%(refname)", "refs/resolutions").stdout.split():
        r.git("update-ref", "-d", ref)
    notes = tmp_path / "data" / "hxlab" / "resolutions" / "next"
    notes.mkdir(parents=True)
    (notes / "2-conflict-20261205-120000.md").write_text("# #2 conflict: accepted\n\ncost: 0.31\n\nold note\n")
    assert store.import_existing(r, log=lambda *a: None) == 1
    [rec] = store.load()["2"]
    assert rec["commit"] == res.head and rec["source"] == "ported"
    assert rec["rationale"] == "old note" and rec["cost_usd"] == 0.31 and rec["channel"] == "next"


def test_unresolvable_cargo_manifest_is_a_build_failure_not_a_fetch_error(monkeypatch, tmp_path):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 101, "", "error: failed to select a version for `regex-automata`")
    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    r = sandbox.cargo(["cargo", "check"], tmp_path)
    assert r.returncode != 0 and "failed to select a version" in r.stderr
    assert len(calls) == 1  # the check itself was not attempted


def test_files_an_earlier_resolution_still_resolves_are_carried_and_the_agent_gets_the_rest(upstream, tmp_path):
    (upstream.path / "a.txt").write_text(LONG); (upstream.path / "b.txt").write_text(LONG)
    sh(upstream.path, "add", "."); sh(upstream.path, "commit", "-qm", "two long files")
    r = setup(upstream, tmp_path, {
        1: {"a.txt": LONG.replace("line2", "A"), "b.txt": LONG.replace("line2", "A")},
        2: {"a.txt": LONG.replace("line2", "B"), "b.txt": LONG.replace("line2", "B")},
        3: {"b.txt": LONG.replace("line3", "C")},  # lands next to the earlier b.txt resolution
    })
    asked = []

    def resolver(wt, n, kind, detail, cap):
        asked.append((n, sorted(detail)))
        for f in detail:
            body = (wt / f).read_text()
            head, _, rest = body.partition("<<<<<<< ")
            (wt / f).write_text(head + "RESOLVED\n" + rest.split(">>>>>>> ", 1)[1].split("\n", 1)[1])
        return True
    resolver.state = {"errors": 0}
    master = r.rev("refs/hxlab/master")
    stack.build_stack(r, master, [1, 2], "adaptive", resolver)
    assert asked == [(2, ["a.txt", "b.txt"])]
    shutil.rmtree(r.path / "rr-cache", ignore_errors=True)
    asked.clear()
    res = stack.build_stack(r, master, [1, 3, 2], "adaptive", resolver)
    assert (2, ["b.txt"]) in asked and (2, ["a.txt", "b.txt"]) not in asked  # a.txt came from the store
    assert [n for n, _ in res.merged] == [1, 3, 2]
    assert "RESOLVED" in r.git("show", f"{res.head}:a.txt").stdout
