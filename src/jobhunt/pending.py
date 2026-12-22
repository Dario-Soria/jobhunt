"""Página de pendientes: todo lo que está en la cola manual, con lo necesario para terminarlo a mano
(link, CV, respuestas y borradores con botón de copiar). Se regenera en cada corrida y con `jobhunt pendientes`."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from jinja2 import Environment, FileSystemLoader, select_autoescape

from jobhunt.config import Config
from jobhunt.db import loads
from jobhunt.deliver.ats_forms import SUPPORTED_ATS
from jobhunt.prepare import cv as cvmod
from jobhunt.profile import Profile

TEMPLATES = Path(__file__).parent / "templates"
SHORTCUT_NAME = "Postulaciones pendientes.lnk"


def page_path(cfg: Config) -> Path:
    return cfg.data_dir / "pendientes.html"


def _latest(conn, job_id: int, kind: str) -> Optional[dict]:
    r = conn.execute("SELECT * FROM materials WHERE job_id = ? AND kind = ? AND judge_ok = 1 ORDER BY id DESC LIMIT 1",
                     (job_id, kind)).fetchone()
    return dict(r) if r else None


def _answers(conn, job_id: int) -> list[dict]:
    """Respuestas a copiar: primero lo que el agente cargó en el formulario real, después las preparadas."""
    out: list[dict] = []
    seen: set[str] = set()
    d = conn.execute("SELECT payload FROM deliveries WHERE job_id = ? AND channel = 'ats' ORDER BY id DESC LIMIT 1",
                     (job_id,)).fetchone()
    if d:
        for q, a in (loads(d["payload"], {}).get("fields") or {}).items():
            if a and len(str(a)) > 120:          # las respuestas abiertas; los datos cortos van arriba, en "Tus datos"
                out.append({"question": q, "answer": str(a)})
                seen.add(q.strip().lower())
    m = _latest(conn, job_id, "answers")
    if m:
        for a in loads(m["content"], []) or []:
            if a.get("question", "").strip().lower() not in seen and a.get("answer"):
                out.append({"question": a["question"], "answer": a["answer"]})
    return out


def collect(conn: sqlite3.Connection, cfg: Config, profile: Profile) -> dict:
    items = []
    rows = conn.execute(
        """SELECT m.*, j.company, j.title, j.url AS job_url, j.ats, j.segment, s.score
           FROM manual_queue m JOIN jobs j ON j.id = m.job_id LEFT JOIN scores s ON s.job_id = j.id
           WHERE m.resolved = 0 ORDER BY COALESCE(s.score, 0) DESC, m.id""").fetchall()
    for r in rows:
        r = dict(r)
        cv = _latest(conn, r["job_id"], "cv")
        cv_stale = bool(cv) and not cvmod.is_current(cv)  # formato anterior: no se ofrece, se regenera al preparar
        cv_path = cv["path"] if cv and not cv_stale and cv.get("path") and Path(cv["path"]).exists() else ""
        drafts = []
        for kind, label in (("email", "Email"), ("linkedin_referral", "Pedido de referido (LinkedIn)"),
                            ("linkedin_note", "Nota de conexión (LinkedIn)")):
            m = _latest(conn, r["job_id"], kind)
            if m and m.get("content"):
                drafts.append({"label": label + (f" para {m['target']}" if m.get("target") else ""), "content": m["content"]})
        tab = conn.execute("SELECT 1 FROM open_tabs WHERE job_id = ?", (r["job_id"],)).fetchone()
        items.append({
            **r,
            "cv_path": cv_path,
            "cv_stale": cv_stale,
            "cv_uri": Path(cv_path).as_uri() if cv_path else "",
            "answers": _answers(conn, r["job_id"]),
            "drafts": drafts,
            "tab_open": bool(tab),
            "can_fill": r["channel"] == "ats" and (r.get("ats") in SUPPORTED_ATS) and not tab,
        })
    links = profile.links
    me = [("Nombre", profile.name), ("Email", profile.email), ("Teléfono", profile.phone or ""),
          ("Ubicación", profile.location), ("LinkedIn", links.linkedin or ""), ("GitHub", links.github or "")]
    me += [("Portfolio", p) for p in (links.portfolio or [])]
    return {
        "items": items,
        "me": [(k, v) for k, v in me if v],
        "generated": datetime.now().strftime("%d/%m %H:%M"),
        "root": str(cfg.root),
        "cvs_dir_uri": (cfg.data_dir / "cvs").as_uri(),
    }


def render(data: dict) -> str:
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)), autoescape=select_autoescape(["html", "j2"]))
    return env.get_template("pendientes.html.j2").render(**data)


def write_page(conn: sqlite3.Connection, cfg: Config, profile: Profile) -> Path:
    p = page_path(cfg)
    p.write_text(render(collect(conn, cfg, profile)), encoding="utf-8")
    return p


def open_page(path: Path) -> None:
    """Abre la página en el navegador predeterminado."""
    if os.name == "nt":
        os.startfile(str(path))
    else:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(path)], check=False, timeout=30)


def desktop_dir() -> Path:
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        if out:
            return Path(out)
    except Exception:
        pass
    return Path.home() / "Desktop"


def create_shortcut(cfg: Config, remove: bool = False) -> Path:
    """Acceso directo en el escritorio que regenera la página y la abre (sin ventana de consola)."""
    lnk = desktop_dir() / SHORTCUT_NAME
    if remove:
        lnk.unlink(missing_ok=True)
        return lnk
    pyw = cfg.root / ".venv" / "Scripts" / "pythonw.exe"
    ps = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:JH_LNK); "
        "$s.TargetPath = $env:JH_PYW; $s.Arguments = '-m jobhunt pendientes'; "
        "$s.WorkingDirectory = $env:JH_ROOT; $s.Description = 'Postulaciones que necesitan tu mano (jobhunt)'; "
        "$s.IconLocation = 'shell32.dll,208'; $s.Save()"
    )
    env = {**os.environ, "JH_LNK": str(lnk), "JH_PYW": str(pyw), "JH_ROOT": str(cfg.root)}
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, env=env, timeout=60)
    return lnk
