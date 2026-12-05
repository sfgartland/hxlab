from hxlab import locks, resolve

LOCK_MASTER = '''version = 4

[[package]]
name = "anyhow"
version = "1.0.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
'''


def test_git_sources_are_read_from_a_lockfile():
    text = LOCK_MASTER + '''
[[package]]
name = "steel-core"
version = "0.7.0"
source = "git+https://github.com/mattwparas/steel.git#b4c8eb61d75926527ef56a15d61ef09cc7a1bbc2"
'''
    assert locks.git_sources(text) == {"git+https://github.com/mattwparas/steel.git#b4c8eb61d75926527ef56a15d61ef09cc7a1bbc2"}


def test_unapproved_git_commit_is_reported(tmp_path):
    (tmp_path / "Cargo.lock").write_text(LOCK_MASTER + '''
[[package]]
name = "steel-core"
version = "0.7.0"
source = "git+https://github.com/mattwparas/steel.git#ffffffffffffffffffffffffffffffffffffffff"
''')
    allowed = {"git+https://github.com/mattwparas/steel.git#b4c8eb61d75926527ef56a15d61ef09cc7a1bbc2"}
    assert locks.unexpected(tmp_path, allowed) == ["git+https://github.com/mattwparas/steel.git#ffffffffffffffffffffffffffffffffffffffff"]


def test_cargo_lock_packages_are_identified_by_name_and_version():
    blocks = resolve.blocks('[[package]]\nname = "a"\nversion = "1.0.0"\n\n[[package]]\nname = "a"\nversion = "2.0.0"\n')
    assert [resolve._identity(b) for b in blocks] == ['[[package]] name = "a" version = "1.0.0"',
                                                       '[[package]] name = "a" version = "2.0.0"']


def test_check_treats_an_unapproved_git_commit_as_a_failed_build(tmp_path, monkeypatch):
    import subprocess

    from hxlab import pipeline, sandbox
    (tmp_path / "Cargo.lock").write_text('[[package]]\nname = "x"\nversion = "1.0.0"\nsource = "git+https://e.org/x#abc"\n')
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(sandbox, "ALLOWED_GIT", set())

    class FakeRepo:
        def checkout(self, name, commit):
            return tmp_path

    ok, err = pipeline.cargo_check(FakeRepo())("c1")
    assert not ok and "unapproved" in err
