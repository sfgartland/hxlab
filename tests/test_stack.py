from conftest import sh

from hxlab import sandbox, stack
from hxlab.gitops import Repo


def setup(upstream, tmp_path, prs):
    for n, files in prs.items():
        upstream.pr(n, files)
    r = Repo(tmp_path / "clone.git")
    r.ensure_clone(url=str(upstream.path))
    r.fetch_master()
    r.fetch_prs(list(prs))
    return r


def test_missing_ref_is_dropped_and_stack_continues(upstream, tmp_path):
    r = setup(upstream, tmp_path, {1: {"b.txt": "b\n"}})
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [999, 1], "strict")
    assert res.dropped == {999: "ref missing"}
    assert [n for n, _ in res.merged] == [1]


def test_conflict_under_strict_is_dropped(upstream, tmp_path):
    r = setup(upstream, tmp_path, {1: {"a.txt": "one\nA\nthree\n"}, 2: {"a.txt": "one\nB\nthree\n"}})
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "strict")
    assert res.dropped == {2: "conflict: a.txt"}


def test_languages_toml_append_conflict_is_resolved_mechanically(upstream, tmp_path):
    base = '[[language]]\nname = "a"\n'
    sh(upstream.path, "checkout", "-q", "master")
    (upstream.path / "languages.toml").write_text(base)
    sh(upstream.path, "add", "languages.toml"); sh(upstream.path, "commit", "-qm", "langs")
    r = setup(upstream, tmp_path, {
        1: {"languages.toml": base + '\n[[language]]\nname = "b"\n'},
        2: {"languages.toml": base + '\n[[language]]\nname = "c"\n'},
    })
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "strict")
    assert res.dropped == {}
    text = r.git("show", f"{res.head}:languages.toml").stdout
    assert 'name = "b"' in text and 'name = "c"' in text


def test_bisect_finds_first_failing_merge_in_three_checks():
    chain = [f"c{i}" for i in range(8)]
    calls = []

    def check(c):
        calls.append(c)
        return int(c[1:]) < 5, "boom"

    assert stack.bisect(chain, check) == 5
    assert len(calls) <= 3


def test_verify_drops_the_breaking_pr_and_keeps_the_rest(upstream, tmp_path):
    prs = {n: {f"f{n}.txt": "x\n"} for n in range(1, 9)}
    prs[5] = {"broken.txt": "x\n"}
    r = setup(upstream, tmp_path, prs)
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), list(range(1, 9)), "strict")

    def check(commit):
        has = r.git("cat-file", "-e", f"{commit}:broken.txt", check=False).returncode == 0
        return (not has), "broken.txt present"

    res = stack.verify(r, res, "strict", check)
    assert [n for n, _ in res.merged] == [1, 2, 3, 4, 6, 7, 8]
    assert res.dropped[5].startswith("breaks build")


def test_sandbox_without_network_unshares_everything(tmp_path):
    cmd = sandbox.command(["cargo", "check"], tmp_path, network=False)
    assert "--unshare-all" in cmd and "--share-net" not in cmd and cmd[-2:] == ["cargo", "check"]


def test_languages_toml_edits_inside_shared_tables_are_merged(upstream, tmp_path):
    base = ('[language-server]\na-ls = { command = "a" }\nz-ls = { command = "z" }\n\n'
            '[[language]]\nname = "kdl"\nscope = "source.kdl"\n')
    sh(upstream.path, "checkout", "-q", "master")
    (upstream.path / "languages.toml").write_text(base)
    sh(upstream.path, "add", "languages.toml"); sh(upstream.path, "commit", "-qm", "langs")
    ours = base.replace('a-ls = { command = "a" }\n', 'a-ls = { command = "a" }\nk-ls = { command = "k" }\n')
    theirs = base.replace('a-ls = { command = "a" }\n', 'a-ls = { command = "a" }\nm-ls = { command = "m" }\n')
    theirs = theirs.replace('scope = "source.kdl"\n', 'scope = "source.kdl"\nlanguage-servers = ["m-ls"]\n')
    r = setup(upstream, tmp_path, {1: {"languages.toml": ours}, 2: {"languages.toml": theirs}})
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "strict")
    assert res.dropped == {}
    text = r.git("show", f"{res.head}:languages.toml").stdout
    assert "k-ls" in text and "m-ls = " in text and 'language-servers = ["m-ls"]' in text


def test_sub_tables_stay_with_their_language_block():
    from hxlab import resolve
    text = ('[[language]]\nname = "a"\n[language.auto-pairs]\n"(" = ")"\n'
            '[[language]]\nname = "b"\n[language.auto-pairs]\n"[" = "]"\n')
    assert [resolve._identity(b) for b in resolve.blocks(text)] == [
        '[[language]] name = "a"', '[[language]] name = "b"']


def test_sandbox_clears_env_and_hides_user_sockets(tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "secret")
    cmd = sandbox.command(["cargo", "check"], tmp_path, network=False)
    assert "--clearenv" in cmd and "--new-session" in cmd and "--unshare-all" in cmd
    assert any(cmd[i] == "--tmpfs" and cmd[i + 1] == "/run" for i in range(len(cmd) - 1))
    assert "secret" not in " ".join(cmd)
    writable = {cmd[i + 1] for i, a in enumerate(cmd) if a == "--bind"}
    from hxlab import paths
    assert writable == {str(tmp_path), str(paths.target_dir()), str(paths.cargo_home())}


def test_sandbox_with_network_shares_net_and_dns(tmp_path):
    cmd = sandbox.command(["cargo", "fetch"], tmp_path, network=True)
    assert "--share-net" in cmd


def test_agent_fix_that_does_not_compile_drops_the_pr(upstream, tmp_path):
    prs = {1: {"f1.txt": "x\n"}, 2: {"broken.txt": "x\n"}}
    r = setup(upstream, tmp_path, prs)
    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive")
    calls = []

    def useless_fix(wt, n, kind, detail, cap):
        calls.append(n)
        (wt / "attempt.txt").write_text("tried\n")
        return True

    def check(commit):
        return r.git("cat-file", "-e", f"{commit}:broken.txt", check=False).returncode != 0, "broken"

    res = stack.verify(r, res, "adaptive", check, useless_fix)
    assert [n for n, _ in res.merged] == [1] and calls == [2]
    assert res.dropped[2].startswith("breaks build")


def test_agent_change_to_a_sensitive_path_is_rejected(upstream, tmp_path):
    r = setup(upstream, tmp_path, {1: {"a.txt": "one\nA\nthree\n"}, 2: {"a.txt": "one\nB\nthree\n"}})

    def sneaky(wt, n, kind, detail, cap):
        (wt / "a.txt").write_text("one\nA\nB\nthree\n")
        (wt / "build.rs").write_text("fn main() {}\n")
        return True

    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", sneaky)
    assert 2 in res.dropped and "sensitive" in res.dropped[2]


def test_agent_lines_outside_conflicted_files_count_against_the_cap(upstream, tmp_path):
    r = setup(upstream, tmp_path, {1: {"a.txt": "one\nA\nthree\n"}, 2: {"a.txt": "one\nB\nthree\n"}})

    def wide(wt, n, kind, detail, cap):
        (wt / "a.txt").write_text("one\nA\nB\nthree\n")
        (wt / "other.txt").write_text("".join(f"line {i}\n" for i in range(100)))
        return True

    res = stack.build_stack(r, r.rev("refs/hxlab/master"), [1, 2], "adaptive", wide)
    assert 2 in res.dropped and "cap" in res.dropped[2]


def test_rejected_agent_resolution_is_not_replayed_later(upstream, tmp_path):
    r = setup(upstream, tmp_path, {1: {"a.txt": "one\nA\nthree\n"}, 2: {"a.txt": "one\nB\nthree\n"}})
    r.git("config", "rerere.enabled", "true")

    def big(wt, n, kind, detail, cap):
        (wt / "a.txt").write_text("one\n" + "".join(f"agent {i}\n" for i in range(100)) + "three\n")
        return True

    base = r.rev("refs/hxlab/master")
    first = stack.build_stack(r, base, [1, 2], "adaptive", big)
    assert "cap" in first.dropped[2]
    second = stack.build_stack(r, base, [1, 2], "strict")
    assert second.dropped.get(2, "").startswith("conflict")


def test_accepted_agent_resolution_replayed_under_strict_is_dropped(upstream, tmp_path):
    r = setup(upstream, tmp_path, {1: {"a.txt": "one\nA\nthree\n"}, 2: {"a.txt": "one\nB\nthree\n"}})
    r.git("config", "rerere.enabled", "true")

    def ok(wt, n, kind, detail, cap):
        (wt / "a.txt").write_text("one\nA and B\nthree\n")
        return True

    base = r.rev("refs/hxlab/master")
    assert stack.build_stack(r, base, [1, 2], "adaptive", ok).agent_lines == {2: 1}
    replay = stack.build_stack(r, base, [1, 2], "adaptive")  # no resolver: rerere replays, still counted
    assert replay.agent_lines == {2: 1}
    assert 2 in stack.build_stack(r, base, [1, 2], "strict").dropped
