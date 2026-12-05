from pathlib import Path

from hxlab import triage

ROOT = Path(__file__).resolve().parents[1]


def pr(title="Add thing", files=(), **kw):
    base = {
        "number": 1, "title": title, "isDraft": False, "mergeable": "MERGEABLE",
        "additions": 10, "deletions": 0, "author": {"login": "someone"},
        "labels": {"nodes": []}, "reviews": {"nodes": []},
        "files": {"nodes": [{"path": f} for f in files]},
        "reactions": {"totalCount": 0}, "heart": {"totalCount": 0},
        "closingIssuesReferences": {"nodes": []},
    }
    base.update(kw)
    return base


def test_query_only_pr_is_language():
    assert triage.classify(pr(files=["runtime/queries/x/highlights.scm"])) == "language"


def test_fix_title_with_rust_file_is_code_fix():
    assert triage.classify(pr("fix: crash on empty buffer", ["helix-term/src/commands.rs"])) == "code-fix"


def test_feature_with_rust_file_is_code_feature():
    assert triage.classify(pr("Add zoom", ["helix-term/src/commands.rs"])) == "code-feature"


STATIC_DIFF = """\
diff --git a/helix-term/src/commands.rs b/helix-term/src/commands.rs
@@ -300,6 +300,7 @@ impl MappableCommand {
     static_commands!(
         no_op, "Do nothing",
+        goto_hover, "Show hover",
         move_char_left, "Move left",
"""

TYPED_DIFF = """\
diff --git a/helix-term/src/commands/typed.rs b/helix-term/src/commands/typed.rs
+    TypableCommand {
+        name: "sudo-write",
+        aliases: &[],
"""


def test_added_static_command_is_found():
    assert triage.added_commands(STATIC_DIFF) == ["goto_hover"]


def test_added_typed_command_is_found():
    assert "sudo-write" in triage.added_commands(TYPED_DIFF)


def test_cargo_toml_change_is_sensitive():
    assert triage.is_sensitive(pr(files=["helix-term/Cargo.toml", "helix-term/src/a.rs"]), "")


def test_process_spawn_in_diff_is_sensitive():
    assert triage.is_sensitive(pr(files=["helix-term/src/a.rs"]), "+    let c = std::process::Command::new(\"sudo\");\n")


def test_plain_rust_change_is_not_sensitive():
    assert not triage.is_sensitive(pr(files=["helix-term/src/a.rs"]), "+    let x = 1;\n")


def test_default_keymap_change_is_behaviour_change():
    assert triage.changes_behaviour(pr(files=["helix-term/src/keymap/default.rs"]))


def test_tiers_file_maps_steel_to_core():
    tiers = triage.load_tiers(ROOT / "tiers.toml")
    assert tiers[8675]["tier"] == "core"


def test_command_like_lines_outside_command_files_are_ignored():
    diff = 'diff --git a/helix-view/src/theme.rs b/helix-view/src/theme.rs\n+    accent, "#ff0000",\n'
    assert triage.added_commands(diff) == []


def test_toolchain_change_is_sensitive():
    assert triage.is_sensitive(pr(files=["rust-toolchain.toml"]), "")


def test_cargo_config_and_claude_dirs_are_sensitive():
    assert triage.is_sensitive(pr(files=[".cargo/config.toml"]), "")
    assert triage.is_sensitive(pr(files=[".claude/settings.json"]), "")
    assert triage.is_sensitive(pr(files=["CLAUDE.md"]), "")
