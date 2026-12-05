"""Where hxlab keeps its state (XDG base directories)."""
import os
from pathlib import Path


def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / default)


def _dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


def data_dir() -> Path:
    return _dir(_xdg("XDG_DATA_HOME", ".local/share") / "hxlab")


def state_dir() -> Path:
    return _dir(_xdg("XDG_STATE_HOME", ".local/state") / "hxlab")


def config_dir() -> Path:
    return _dir(_xdg("XDG_CONFIG_HOME", ".config") / "hxlab")


def repo_dir() -> Path:
    return data_dir() / "helix.git"


def channels_dir() -> Path:
    return _dir(data_dir() / "channels")


def log_dir() -> Path:
    return _dir(state_dir() / "log")


def grammar_dir() -> Path:
    return _dir(data_dir() / "grammars")


def target_dir() -> Path:
    return _dir(data_dir() / "target")


def cargo_home() -> Path:
    """hxlab's own CARGO_HOME, so sandboxed builds never write to ~/.cargo."""
    return _dir(data_dir() / "cargo")
