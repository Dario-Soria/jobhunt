"""Cliente de Claude con salida estructurada, registro de costo y tope diario (design D6)."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from jobhunt.config import Config
from jobhunt.db import now_iso


class LLMUnavailable(Exception):
    pass


class BudgetExceeded(Exception):
    pass


class LLMRefusal(Exception):
    pass


KEYRING_SERVICE = "jobhunt-anthropic"
KEYRING_USER = "api_key"


def keyring_key() -> Optional[str]:
    """Clave guardada con `jobhunt set-key` en el Administrador de credenciales de Windows."""
    try:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
    except Exception:
        return None


def credentials_present() -> bool:
    """El SDK resuelve credenciales por env o por perfil de `ant auth login`; además, el keyring local."""
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    if keyring_key():
        return True
    cfg_dir = Path(os.environ.get("ANTHROPIC_CONFIG_DIR") or Path.home() / ".config" / "anthropic")
    return cfg_dir.exists() and any(cfg_dir.rglob("*"))


def spent_today(conn: sqlite3.Connection) -> float:
    day = datetime.now(timezone.utc).date().isoformat()
    row = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) AS s FROM llm_costs WHERE substr(at, 1, 10) = ?", (day,)).fetchone()
    return float(row["s"])


class LLM:
    def __init__(self, cfg: Config, conn: sqlite3.Connection, client: Any = None):
        self.cfg = cfg
        self.conn = conn
        self._client = client
        self.small = cfg.get("llm.small_model", "claude-haiku-5-5")
        self.large = cfg.get("llm.large_model", "claude-opus-5-5")
        self.medium = cfg.get("llm.review_model", "claude-sonnet-5-5")   # segunda opinión de puntajes en el borde
        self.budget = float(cfg.get("llm.daily_budget_usd", 3.0))
        self.prices: dict[str, list[float]] = cfg.get("llm.prices", {}) or {}
        self.use_fallbacks = bool(cfg.get("llm.server_side_fallbacks", True))

    # ------------------------------------------------------------------ estado
    @property
    def client(self):
        if self._client is None:
            if not credentials_present():
                raise LLMUnavailable("sin credenciales de Claude (ANTHROPIC_API_KEY o `ant auth login`)")
            import anthropic

            stored = None if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") else keyring_key()
            self._client = anthropic.Anthropic(api_key=stored) if stored else anthropic.Anthropic()
        return self._client

    def available(self) -> bool:
        try:
            self.client
            return True
        except LLMUnavailable:
            return False

    def budget_left(self) -> float:
        return self.budget - spent_today(self.conn)

    def _record(self, model: str, purpose: str, usage: Any) -> float:
        inp = int(getattr(usage, "input_tokens", 0) or 0)
        cw = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        cr = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        out = int(getattr(usage, "output_tokens", 0) or 0)
        p_in, p_out = (self.prices.get(model) or [0.0, 0.0])[:2]
        cost = ((inp + cw * 1.25 + cr * 0.1) * p_in + out * p_out) / 1_000_000
        self.conn.execute(
            "INSERT INTO llm_costs(at, model, purpose, input_tokens, output_tokens, cost_usd) VALUES (?, ?, ?, ?, ?, ?)",
            (now_iso(), model, purpose, inp + cw + cr, out, cost),
        )
        self.conn.commit()
        return cost

    # ------------------------------------------------------------------ llamada
    def json(
        self,
        tier: str,
        system: str,
        prompt: str,
        schema: dict,
        purpose: str,
        max_tokens: int = 4000,
        effort: Optional[str] = None,
    ) -> dict:
        if self.budget_left() <= 0:
            raise BudgetExceeded(f"tope diario de LLM alcanzado (USD {self.budget:.2f})")
        model = {"small": self.small, "medium": self.medium}.get(tier, self.large)
        output_config: dict[str, Any] = {"format": {"type": "json_schema", "schema": schema}}
        if effort:
            output_config["effort"] = effort
        kwargs: dict[str, Any] = dict(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config=output_config,
        )
        if tier == "large" and self.use_fallbacks:
            # Fallback del lado del servidor ante rechazos por política (recomendado para Opus 5.5).
            response = self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
        else:
            response = self.client.messages.create(**kwargs)
        self._record(getattr(response, "model", model) or model, purpose, response.usage)
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            raise LLMRefusal(getattr(details, "explanation", "") or "rechazo del modelo")
        if response.stop_reason == "max_tokens":
            raise ValueError(f"respuesta truncada por max_tokens en {purpose}")
        text = next((b.text for b in response.content if getattr(b, "type", "") == "text"), "")
        return json.loads(text)


def obj(properties: dict, required: Optional[list[str]] = None) -> dict:
    """Atajo para esquemas JSON estrictos."""
    return {"type": "object", "properties": properties, "required": required or list(properties), "additionalProperties": False}
