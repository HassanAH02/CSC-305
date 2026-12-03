"""Configuration loading.

The configuration lives in ``config.yaml`` (falls back to ``config.example.yaml``).
Paths in the file are resolved relative to the project root so the app works
from any working directory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class ConfigError(Exception):
    """Raised when the configuration file is missing or malformed."""


@dataclass
class Config:
    raw: Dict[str, Any]
    root: Path = field(default=PROJECT_ROOT)

    def get(self, dotted_key: str, default: Any = None) -> Any:
        """Read a nested value such as ``"model.cv_folds"``."""
        node: Any = self.raw
        for part in dotted_key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def path(self, dotted_key: str) -> Path:
        """Resolve a path setting relative to the project root."""
        value = self.get(dotted_key)
        if value is None:
            raise ConfigError(f"Missing path setting: {dotted_key}")
        p = Path(value)
        return p if p.is_absolute() else self.root / p

    @property
    def seed(self) -> int:
        return int(self.get("project.random_seed", 42))

    @property
    def base_features(self) -> list:
        return list(self.get("features.base", []))

    @property
    def target(self) -> str:
        return str(self.get("data.target_column", "Occupancy"))

    @property
    def valid_ranges(self) -> Dict[str, tuple]:
        return {k: tuple(v) for k, v in (self.get("data.valid_ranges", {}) or {}).items()}


REQUIRED_SECTIONS = ("data", "features", "model", "campus", "paths")


def load_config(path: Optional[str | Path] = None) -> Config:
    """Load and minimally validate the YAML configuration."""
    candidates = [Path(path)] if path else [PROJECT_ROOT / "config.yaml", PROJECT_ROOT / "config.example.yaml"]
    for candidate in candidates:
        if candidate.exists():
            try:
                with open(candidate, "r", encoding="utf-8") as fh:
                    raw = yaml.safe_load(fh) or {}
            except yaml.YAMLError as exc:
                raise ConfigError(f"Invalid YAML in {candidate}: {exc}") from exc
            missing = [s for s in REQUIRED_SECTIONS if s not in raw]
            if missing:
                raise ConfigError(f"Config {candidate} is missing sections: {missing}")
            return Config(raw=raw)
    raise ConfigError(f"No configuration file found in {candidates}")
