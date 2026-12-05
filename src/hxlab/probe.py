"""Insert the hxlab probe into a Helix worktree: one new module and four one-line hooks."""
from pathlib import Path

PROBE_RS = Path(__file__).resolve().parents[2] / "probe" / "hxlab_probe.rs"


class ProbeError(Exception):
    """An anchor the probe hooks into was not found (upstream or a PR changed that code)."""


HOOKS = [
    ("helix-term/src/lib.rs", "pub mod logging;\n", "pub mod logging;\npub mod hxlab_probe;\n"),
    ("helix-term/src/main.rs", "    let exit_code = main_impl()?;\n",
     "    helix_term::hxlab_probe::init();\n    let exit_code = main_impl()?;\n"
     "    helix_term::hxlab_probe::finish(exit_code);\n"),
    ("helix-term/src/commands.rs", "            Self::Static { fun, .. } => (fun)(cx),\n",
     "            Self::Static { name, fun, .. } => {\n"
     "                crate::hxlab_probe::record_command(name);\n"
     "                (fun)(cx)\n            }\n"),
    ("helix-term/src/commands/typed.rs",
     "    cmd: &TypableCommand,\n    args: &str,\n    event: PromptEvent,\n) -> anyhow::Result<()> {\n",
     "    cmd: &TypableCommand,\n    args: &str,\n    event: PromptEvent,\n) -> anyhow::Result<()> {\n"
     "    if event == PromptEvent::Validate {\n        crate::hxlab_probe::record_command(cmd.name);\n    }\n"),
]


def apply(wt: Path) -> None:
    edits = []
    for rel, anchor, replacement in HOOKS:
        path = wt / rel
        text = path.read_text() if path.exists() else ""
        if text.count(anchor) < 1:
            raise ProbeError(f"{rel}: anchor not found: {anchor.strip()!r}")
        edits.append((path, text.replace(anchor, replacement, 1)))
    for path, text in edits:
        path.write_text(text)
    (wt / "helix-term/src/hxlab_probe.rs").write_text(PROBE_RS.read_text())
