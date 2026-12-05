"""Forks hxlab follows (forks.toml)."""
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Fork:
    name: str
    url: str
    branch: str
    mode: list[str] = field(default_factory=lambda: ["channel"])
    about: str = ""


def load_forks(default: Path, override: Path | None) -> dict[str, Fork]:
    data = tomllib.loads(default.read_text()).get("fork", {}) if default.exists() else {}
    if override and override.exists():
        for name, spec in tomllib.loads(override.read_text()).get("fork", {}).items():
            data[name] = {**data.get(name, {}), **spec}
    return {name: Fork(name=name, **spec) for name, spec in data.items()}
