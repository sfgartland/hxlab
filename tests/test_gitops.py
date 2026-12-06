from conftest import sh

from hxlab.gitops import Repo


def clone(upstream, tmp_path):
    r = Repo(tmp_path / "clone.git")
    r.ensure_clone(url=str(upstream.path), reference=None)
    r.fetch_master()
    return r


def test_clean_merge(upstream, tmp_path):
    upstream.pr(1, {"b.txt": "new\n"})
    r = clone(upstream, tmp_path)
    assert r.fetch_prs([1]) == {1}
    res = r.merge_tree(r.rev("refs/hxlab/master"), "refs/hxlab/pr/1")
    assert res.clean and res.conflicts == []


def test_overlapping_edit_conflicts(upstream, tmp_path):
    upstream.pr(1, {"a.txt": "one\nTWO-A\nthree\n"})
    upstream.pr(2, {"a.txt": "one\nTWO-B\nthree\n"})
    r = clone(upstream, tmp_path)
    r.fetch_prs([1, 2])
    first = r.merge_tree(r.rev("refs/hxlab/master"), "refs/hxlab/pr/1")
    head = r.commit(first.tree, [r.rev("refs/hxlab/master"), r.rev("refs/hxlab/pr/1")], "merge 1")
    second = r.merge_tree(head, "refs/hxlab/pr/2")
    assert not second.clean and second.conflicts == ["a.txt"]


def test_missing_pr_ref_is_none(upstream, tmp_path):
    r = clone(upstream, tmp_path)
    assert r.fetch_prs([999]) == set()
    assert r.rev("refs/hxlab/pr/999") is None


def test_agent_lines_counts_lines_in_neither_parent(upstream, tmp_path):
    upstream.pr(1, {"a.txt": "one\nTWO-A\nthree\n"})
    r = clone(upstream, tmp_path)
    r.fetch_prs([1])
    base, pr = r.rev("refs/hxlab/master"), r.rev("refs/hxlab/pr/1")
    with r.worktree(base) as wt:
        sh(wt, "merge", "-q", "--no-commit", "--no-ff", pr)
        (wt / "a.txt").write_text("one\nTWO-A\nthree\nagent wrote this\n")
        sh(wt, "add", "a.txt")
        sh(wt, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "evil merge")
        merge = sh(wt, "rev-parse", "HEAD")
    assert r.agent_lines(merge) == 1


def test_git_output_with_invalid_utf8_does_not_crash(upstream, tmp_path):
    from conftest import sh
    from hxlab.gitops import Repo
    (upstream.path / "latin1.txt").write_bytes(b"caf\xe9 \xe2\x28\xa1\n")
    sh(upstream.path, "add", "latin1.txt"); sh(upstream.path, "commit", "-qm", "non-utf8 file")
    r = Repo(tmp_path / "c.git")
    r.ensure_clone(url=str(upstream.path))
    head = r.fetch_master()
    assert "caf" in r.git("show", head).stdout
