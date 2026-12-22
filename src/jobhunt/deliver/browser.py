"""Chrome instalado, independiente del proceso del agente.

El Chromium de Playwright muere con la corrida. Para que un formulario que el agente no puede terminar
(CAPTCHA, campo sensible) quede esperando al candidato, se lanza el Chrome instalado como proceso aparte,
con un perfil propio y depuración remota en 127.0.0.1, y el agente se conecta por CDP.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Optional

from jobhunt.db import now_iso

log = logging.getLogger("jobhunt")

TAB_PREFIX_RE = re.compile(r"^\[JH \d+\]\s*")

def _candidates() -> list[Path]:
    """Ubicaciones estándar del Chrome instalado, según el sistema."""
    if sys.platform == "darwin":
        app = "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        return [Path("/") / app, Path.home() / app]
    if os.name == "nt":
        return [
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        ]
    return [Path(p) for p in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/opt/google/chrome/chrome")]

MARK_JS = r"""
([prefix, header, items, footer, idxs]) => {
  document.title = prefix + " " + document.title.replace(/^\[JH \d+\]\s*/, "");
  const old = document.getElementById("jh-banner"); if (old) old.remove();
  const box = document.createElement("div"); box.id = "jh-banner";
  box.setAttribute("style", "position:fixed;left:16px;bottom:16px;z-index:2147483647;max-width:440px;" +
    "background:#fffbeb;color:#1f2937;border:2px solid #f59e0b;border-radius:10px;padding:12px 30px 12px 14px;" +
    "font:14px/1.45 system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.25)");
  const h = document.createElement("div"); h.style.fontWeight = "600"; h.textContent = header; box.appendChild(h);
  const ul = document.createElement("ul"); ul.style.margin = "6px 0 6px 18px"; ul.style.padding = "0";
  for (const t of items) { const li = document.createElement("li"); li.textContent = t; ul.appendChild(li); }
  box.appendChild(ul);
  const f = document.createElement("div"); f.style.fontSize = "12px"; f.style.color = "#6b7280"; f.textContent = footer;
  box.appendChild(f);
  const x = document.createElement("button"); x.type = "button"; x.textContent = "×"; x.title = "Ocultar";
  x.setAttribute("style", "position:absolute;top:2px;right:8px;border:0;background:none;font-size:20px;cursor:pointer");
  x.onclick = () => box.remove(); box.appendChild(x);
  document.body.appendChild(box);
  let first = null;
  for (const i of idxs) {
    const el = document.querySelector(`[data-jh="${i}"]`); if (!el) continue;
    const t = ["radio", "checkbox", "file"].includes(el.type) ? (el.closest("fieldset") || el.parentElement) : el;
    t.style.outline = "3px solid #ef4444"; t.style.outlineOffset = "2px"; first = first || t;
  }
  if (first) first.scrollIntoView({block: "center"});
}
"""


def chrome_executable(cfg) -> Optional[Path]:
    custom = cfg.get("browser.chrome_path") or ""
    for p in ([Path(custom)] if custom else []) + _candidates():
        if p and p.is_file():
            return p
    return None


def cdp_url(cfg) -> str:
    return f"http://127.0.0.1:{int(cfg.get('browser.cdp_port', 9223))}"


def chrome_alive(cfg) -> bool:
    try:
        with urllib.request.urlopen(cdp_url(cfg) + "/json/version", timeout=2) as r:
            return "Browser" in json.load(r)
    except Exception:
        return False


def ensure_chrome(cfg) -> Optional[str]:
    """Devuelve la URL de CDP de un Chrome independiente, lanzándolo si hace falta. None si no se puede."""
    if cfg.get("browser.engine", "chrome") != "chrome":
        return None
    if chrome_alive(cfg):
        return cdp_url(cfg)
    exe = chrome_executable(cfg)
    if exe is None:
        log.warning("no encontré Chrome instalado; uso el navegador de Playwright y no quedan pestañas abiertas")
        return None
    profile = cfg.path("browser.chrome_profile_dir")
    profile.mkdir(parents=True, exist_ok=True)
    args = [str(exe), f"--remote-debugging-port={int(cfg.get('browser.cdp_port', 9223))}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check", *(cfg.get("browser.chrome_args") or []), "about:blank"]
    # Proceso aparte: tiene que seguir abierto cuando termina la corrida.
    if os.name == "nt":
        detach = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        detach = {"start_new_session": True}
    try:
        subprocess.Popen(args, close_fds=True, **detach,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        log.warning("no pude abrir Chrome (%s); uso el navegador de Playwright", e)
        return None
    for _ in range(40):
        if chrome_alive(cfg):
            return cdp_url(cfg)
        time.sleep(0.5)
    log.warning("Chrome no respondió en %s; uso el navegador de Playwright", cdp_url(cfg))
    return None


def target_id(page) -> str:
    s = page.context.new_cdp_session(page)
    try:
        return s.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    finally:
        s.detach()


def mark_tab(page, job: dict, items: list[str], missing_idx: list[int]) -> None:
    header = f"Jobhunt · {job.get('company', '')} — {job.get('title', '')}".strip()
    footer = ("El agente no envió este formulario. Cuando lo envíes, la próxima corrida "
              "detecta la confirmación y cierra esta pestaña.")
    page.evaluate(MARK_JS, [f"[JH {job.get('id', '?')}]", header, items, footer, missing_idx])


_SENSITIVE_ES = {"salary": "salario", "work_authorization": "autorización de trabajo", "legal": "declaración legal",
                 "demographics": "dato demográfico"}


def _friendly(reason: str) -> str:
    m = re.match(r"campo sensible \(([\w]+)[^)]*\): (.*)", reason)
    if m:
        return f"Respondé vos ({_SENSITIVE_ES.get(m.group(1), m.group(1))}): {m.group(2)}"
    m = re.match(r"no puedo responder: (.*)", reason)
    if m:
        return f"Tu perfil no tiene esta respuesta: {m.group(1)}"
    return f"Completá a mano: {reason}"


def banner_items(reasons: list[str], captcha_on_submit: bool, uncertain: bool) -> list[str]:
    items: list[str] = []
    if captcha_on_submit:
        items.append("Resolvé el CAPTCHA. Si ya venció, tocá de nuevo el botón de enviar.")
    if uncertain:
        items.append("Toqué enviar y no apareció la confirmación. Revisá si falta algo y enviá vos.")
    for r in reasons:
        if r == "CAPTCHA":
            if not captcha_on_submit:
                items.append("Resolvé el CAPTCHA. El formulario no se llenó porque el desafío apareció al cargar.")
            continue
        items.append(_friendly(r))
    if not captcha_on_submit and not uncertain:
        items.append("Revisá lo precargado (marqué en rojo lo que falta) y enviá.")
    return items


# ------------------------------------------------------------ conciliación

def record_open_tab(conn, job_id: int, tab: str, url: str) -> None:
    conn.execute("INSERT OR REPLACE INTO open_tabs(job_id, target_id, url, opened_at) VALUES (?, ?, ?, ?)",
                 (job_id, tab, url, now_iso()))
    conn.commit()


def has_open_tab(conn, job_id: int) -> bool:
    return conn.execute("SELECT 1 FROM open_tabs WHERE job_id = ?", (job_id,)).fetchone() is not None


def page_confirmed(page) -> bool:
    from jobhunt.deliver.ats_forms import CONFIRM_RE

    url = (page.url or "").lower()
    if any(k in url for k in ("confirmation", "thank", "success", "submitted")):
        return True
    try:
        return bool(CONFIRM_RE.search(page.inner_text("body")))
    except Exception:
        return False


CONFIRM_URL_RE = re.compile(r"confirmation|thank|success|submitted", re.I)


def _chrome_time(iso: str) -> int:
    """ISO -> microsegundos desde 1601 (formato del historial de Chrome)."""
    from datetime import datetime

    try:
        ts = datetime.fromisoformat(iso).timestamp()
    except Exception:
        return 0
    return int((ts + 11644473600) * 1_000_000)


def history_confirmation(cfg, url: str, since_iso: str = "") -> Optional[str]:
    """Busca en el historial del Chrome del agente la página de confirmación de esta postulación (sirve aunque el
    candidato haya cerrado la pestaña o la ventana). Devuelve esa URL o None."""
    import shutil
    import sqlite3
    import tempfile
    from urllib.parse import parse_qsl, urlsplit

    hist = Path(cfg.path("browser.chrome_profile_dir")) / "Default" / "History"
    if not url or not hist.exists():
        return None
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}{parts.path}".rstrip("/")
    needles = [v for _, v in parse_qsl(parts.query) if len(v) >= 4]  # p.ej. el token del embed de Greenhouse
    try:
        tmp = Path(tempfile.mkdtemp()) / "History"
        shutil.copy(hist, tmp)
        db = sqlite3.connect(tmp)
        rows = db.execute("SELECT url FROM urls WHERE url LIKE ? AND last_visit_time >= ? ORDER BY last_visit_time DESC",
                          (base + "%", _chrome_time(since_iso) if since_iso else 0)).fetchall()
        db.close()
    except Exception as e:  # historial bloqueado o ilegible: no se puede saber
        log.debug("no pude leer el historial de Chrome (%s)", e)
        return None
    for (u,) in rows:
        if CONFIRM_URL_RE.search(u[len(base):]) and all(n in u for n in needles):
            return u
    return None


def _record_sent(conn, job_id: int, url: str, screenshot: str, via: str) -> None:
    from jobhunt.deliver.email_send import record_delivery
    from jobhunt.state import transition

    job = dict(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())
    record_delivery(conn, job, "ats", "sent", payload={"url": url, "via": via}, screenshot=screenshot)
    conn.execute("UPDATE manual_queue SET resolved = 1 WHERE job_id = ? AND channel = 'ats' AND resolved = 0", (job_id,))
    if job["state"] in ("prepared", "manual"):
        transition(conn, job_id, "sent", "enviado por el candidato desde la pestaña preparada")
    conn.execute("DELETE FROM open_tabs WHERE job_id = ?", (job_id,))
    conn.commit()


def snapshot_key(job_id) -> str:
    return f"jh_snapshot:{job_id}"


def read_stored_snapshot(cfg, url: str, key: str) -> Optional[dict]:
    """La foto del formulario que quedó en localStorage al tocar Enviar (sobrevive a cerrar la pestaña o Chrome)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        if chrome_alive(cfg):
            ctx = pw.chromium.connect_over_cdp(cdp_url(cfg)).contexts[0]
            page = ctx.new_page()
            close = page.close
        else:
            exe = chrome_executable(cfg)
            if exe is None:
                return None
            ctx = pw.chromium.launch_persistent_context(str(cfg.path("browser.chrome_profile_dir")),
                                                        executable_path=str(exe), headless=True, args=["--headless=new"])
            page = ctx.new_page()
            close = ctx.close
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            raw = page.evaluate("k => { const v = localStorage.getItem(k); localStorage.removeItem(k); return v; }", key)
        finally:
            close()
    return json.loads(raw) if raw else None


def reconcile_tabs(conn, cfg) -> dict:
    """Revisa las pestañas que quedaron para el candidato. Las confirmadas se registran como enviadas y se cierran.
    También aprende lo que el candidato completó a mano."""
    from jobhunt.learned import learn_from_page, learn_from_snapshot, learned_path

    stats = {"confirmed": 0, "pending": 0, "gone": 0, "learned": 0}
    rows = [dict(r) for r in conn.execute("SELECT * FROM open_tabs")]
    if not rows:
        return stats
    try:
        from jobhunt.profile import load_profile

        profile = load_profile(cfg.data_dir / "profile.yaml")
    except Exception as e:  # sin perfil no se aprende, pero la conciliación sigue
        log.warning("no pude cargar el perfil para aprender respuestas (%s)", e)
        profile = None

    def job_of(job_id: int) -> Optional[dict]:
        r = conn.execute("SELECT id, company FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(r) if r else None

    def learn(page, job_id: int, snapshot: bool) -> None:
        if profile is None:
            return
        try:
            stats["learned"] += len(learn_from_page(page, profile, learned_path(cfg.data_dir), job_of(job_id),
                                                    use_snapshot=snapshot))
        except Exception as e:
            log.warning("no pude leer las respuestas de la pestaña [JH %s] (%s)", job_id, str(e).splitlines()[0])

    gone: list[dict] = []
    if not chrome_alive(cfg):
        gone = rows
    else:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(cdp_url(cfg))
            pages = {}
            for ctx in browser.contexts:
                for p in ctx.pages:
                    try:
                        pages[target_id(p)] = p
                    except Exception:
                        continue
            for row in rows:
                page = pages.get(row["target_id"])
                if page is None:
                    gone.append(row)
                    continue
                if not page_confirmed(page):
                    learn(page, row["job_id"], snapshot=False)
                    stats["pending"] += 1
                    continue
                learn(page, row["job_id"], snapshot=True)
                try:
                    page.evaluate("k => localStorage.removeItem(k)", snapshot_key(row["job_id"]))
                except Exception:
                    pass
                shot = cfg.data_dir / "screenshots" / f"{row['job_id']}_confirmacion.png"
                shot.parent.mkdir(parents=True, exist_ok=True)
                try:
                    page.screenshot(path=str(shot), full_page=True)
                    shot_s = str(shot)
                except Exception:
                    shot_s = ""
                _record_sent(conn, row["job_id"], page.url, shot_s, "pestaña terminada por el candidato")
                page.close()
                stats["confirmed"] += 1

    # Pestañas que ya no están (el candidato las cerró, o cerró Chrome): el historial dice si llegó a enviar.
    for row in gone:
        confirmed_url = history_confirmation(cfg, row.get("url") or "", row.get("opened_at") or "")
        if not confirmed_url:
            conn.execute("DELETE FROM open_tabs WHERE job_id = ?", (row["job_id"],))
            stats["gone"] += 1
            continue
        _record_sent(conn, row["job_id"], confirmed_url, "", "confirmación vista en el historial de Chrome")
        stats["confirmed"] += 1
        if profile is None:
            continue
        try:
            snap = read_stored_snapshot(cfg, row["url"], snapshot_key(row["job_id"]))
            if snap:
                stats["learned"] += len(learn_from_snapshot(snap, profile, learned_path(cfg.data_dir), job_of(row["job_id"])))
        except Exception as e:
            log.warning("no pude leer la foto del formulario [JH %s] (%s)", row["job_id"], str(e).splitlines()[0])
    conn.commit()
    return stats
