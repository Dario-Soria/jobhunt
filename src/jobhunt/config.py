"""Carga de configuración: config.yaml (local) sobre los valores de config.example.yaml."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Config:
    raw: dict[str, Any]
    root: Path = field(default=PROJECT_ROOT)

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def path(self, dotted: str) -> Path:
        p = Path(self.get(dotted))
        return p if p.is_absolute() else self.root / p

    @property
    def data_dir(self) -> Path:
        d = self.path("data_dir")
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jobhunt.db"

    def shadow(self, channel: str) -> bool:
        # Por seguridad, cualquier valor que no sea explícitamente False es modo sombra.
        return self.get(f"shadow_mode.{channel}", True) is not False

    def source_enabled(self, name: str) -> bool:
        return bool(self.get(f"sources.{name}", False))


def load_config(path: str | Path | None = None, root: Path | None = None, overrides: dict | None = None) -> Config:
    root = root or PROJECT_ROOT
    example = root / "config.example.yaml"
    if not example.exists():
        example = PROJECT_ROOT / "config.example.yaml"
    base = yaml.safe_load(example.read_text(encoding="utf-8")) or {}
    local_path = Path(path) if path else root / "config.yaml"
    local = yaml.safe_load(local_path.read_text(encoding="utf-8")) if local_path.exists() else {}
    merged = _deep_merge(base, local or {})
    if overrides:
        merged = _deep_merge(merged, overrides)
    return Config(raw=merged, root=root)
