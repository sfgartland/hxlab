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


def test_sandbox_without_network_unshares_net(tmp_path):
    cmd = sandbox.command(["cargo", "check"], tmp_path, network=False)
    assert "--unshare-net" in cmd and cmd[-2:] == ["cargo", "check"]
    assert "--unshare-net" not in sandbox.command(["cargo", "fetch"], tmp_path, network=True)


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
