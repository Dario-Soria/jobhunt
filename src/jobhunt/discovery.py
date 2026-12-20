"""Recolección, normalización, deduplicación y cierre de avisos (spec job-discovery)."""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from jobhunt.db import dumps, loads, now_iso
from jobhunt.models import ATS_SOURCES, RawJob
from jobhunt.sources import Source, SourceContext
from jobhunt.state import OPEN_STATES, transition
from jobhunt.text import norm_company

STALE_DAYS = 30          # sin verse en ninguna fuente por N días => cerrado
MISSING_RUNS_TO_CLOSE = 2


# ---------------------------------------------------------------- registro de empresas

def load_registry_file(path: Path) -> list[dict]:
    if not Path(path).exists():
        return []
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return list(data.get("companies") or [])


def sync_registry(conn: sqlite3.Connection, registry_path: Path) -> int:
    """Las empresas del archivo curado quedan 'active'; el archivo es la fuente de verdad."""
    companies = load_registry_file(registry_path)
    for c in companies:
        conn.execute(
            """INSERT INTO companies(name, norm_name, segment, ats, slug, domain, status, origin, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'active', 'registry', ?)
               ON CONFLICT(norm_name) DO UPDATE SET
                 name=excluded.name, segment=excluded.segment, ats=excluded.ats, slug=excluded.slug,
                 domain=excluded.domain, status='active',
                 -- una empresa que recién ahora pasa a activa (estaba propuesta) cuenta como recién incorporada
                 created_at=CASE WHEN companies.status = 'active' THEN companies.created_at ELSE excluded.created_at END""",
            (c["name"], norm_company(c["name"]), c.get("segment"), c.get("ats"), c.get("slug"), c.get("domain"), now_iso()),
        )
    conn.commit()
    return len(companies)


def active_companies(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM companies WHERE status = 'active'")]


def propose_company(conn: sqlite3.Connection, name: str, segment: int | None, origin: str, note: str = "",
                    ats: str | None = None, slug: str | None = None) -> bool:
    """Registra una empresa propuesta. Nunca la activa (requiere aprobación). `ats`/`slug`: el portal encontrado,
    como dato para decidir."""
    norm = norm_company(name)
    if not norm:
        return False
    exists = conn.execute("SELECT status FROM companies WHERE norm_name = ?", (norm,)).fetchone()
    if exists and exists["status"] != "unlisted":
        return False
    if exists:      # solo sabíamos que no tenía portal: ahora hay un motivo para proponerla
        conn.execute("UPDATE companies SET name = ?, segment = ?, ats = ?, slug = ?, status = 'proposed', origin = ?, note = ?, "
                     "created_at = ? WHERE norm_name = ?", (name, segment, ats, slug, origin, note, now_iso(), norm))
    else:
        conn.execute(
            "INSERT INTO companies(name, norm_name, segment, ats, slug, status, origin, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'proposed', ?, ?, ?)",
            (name, norm, segment, ats, slug, origin, note, now_iso()),
        )
    conn.commit()
    return True


def register_company(conn: sqlite3.Connection, name: str, ats: str, slug: str, segment: int | None, note: str = "") -> bool:
    """Alta automática (spec job-discovery): la empresa queda activa sin aprobación, porque un aviso suyo elegible
    se encontró en ese portal. Vive solo en la base (no toca companies.yaml). No revive una empresa rechazada ni
    toca una que ya está activa. La fecha de alta se renueva: de ella depende la ventana de primera lectura."""
    norm = norm_company(name)
    if not norm or not ats or not slug:
        return False
    row = conn.execute("SELECT status FROM companies WHERE norm_name = ?", (norm,)).fetchone()
    if row and row["status"] in ("active", "rejected"):
        return False
    if row:
        conn.execute("UPDATE companies SET name = ?, segment = COALESCE(?, segment), ats = ?, slug = ?, status = 'active', "
                     "origin = 'auto', note = ?, created_at = ? WHERE norm_name = ?",
                     (name, segment, ats, slug, note, now_iso(), norm))
    else:
        conn.execute(
            "INSERT INTO companies(name, norm_name, segment, ats, slug, status, origin, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'active', 'auto', ?, ?)",
            (name, norm, segment, ats, slug, note, now_iso()),
        )
    conn.commit()
    return True


def remember_no_board(conn: sqlite3.Connection, name: str) -> bool:
    """La empresa no tiene portal Greenhouse/Lever/Ashby: se anota ('unlisted') para no volver a probar en cada
    aviso suyo. No es una propuesta: no aparece en el resumen."""
    norm = norm_company(name)
    if not norm:
        return False
    row = conn.execute("SELECT status FROM companies WHERE norm_name = ?", (norm,)).fetchone()
    if row and row["status"] != "unlisted":
        return False
    if row:
        conn.execute("UPDATE companies SET created_at = ? WHERE norm_name = ?", (now_iso(), norm))
    else:
        conn.execute("INSERT INTO companies(name, norm_name, status, origin, note, created_at) "
                     "VALUES (?, ?, 'unlisted', 'auto', 'sin portal Greenhouse, Lever o Ashby', ?)", (name, norm, now_iso()))
    conn.commit()
    return True


def recent_auto_companies(conn: sqlite3.Connection, since_iso: str) -> list[dict]:
    """Empresas que entraron solas al registro desde `since_iso`, para mostrarlas en los resúmenes."""
    return [dict(r) for r in conn.execute(
        "SELECT name, segment, ats, slug, note, created_at FROM companies WHERE status = 'active' AND origin = 'auto' "
        "AND created_at >= ? ORDER BY created_at", (since_iso,))]


def approve_company(conn: sqlite3.Connection, registry_path: Path, name: str, ats: str, slug: str, segment: int | None) -> None:
    """Aprobación explícita del candidato: entra al archivo curado y queda activa."""
    path = Path(registry_path)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    data = data or {}
    companies = list(data.get("companies") or [])
    norm = norm_company(name)
    if not any(norm_company(c["name"]) == norm for c in companies):
        companies.append({"name": name, "segment": segment, "ats": ats, "slug": slug})
        with path.open("a", encoding="utf-8") as f:
            f.write(f"  - {{name: {name}, segment: {segment if segment is not None else 0}, ats: {ats}, slug: {slug}}}  # aprobada {now_iso()[:10]}\n")
    sync_registry(conn, path)


def reject_company(conn: sqlite3.Connection, name: str) -> None:
    conn.execute("UPDATE companies SET status = 'rejected' WHERE norm_name = ?", (norm_company(name),))
    conn.commit()


# ---------------------------------------------------------------- corrida de recolección

def start_run(conn: sqlite3.Connection) -> int:
    cur = conn.execute("INSERT INTO runs(started_at) VALUES (?)", (now_iso(),))
    conn.commit()
    return cur.lastrowid


def finish_run(conn: sqlite3.Connection, run_id: int, stats: dict) -> None:
    conn.execute("UPDATE runs SET finished_at = ?, stats = ? WHERE id = ?", (now_iso(), dumps(stats), run_id))
    conn.commit()


LOCATION_EXTRA_KEYS = ("location_restrictions", "timezone_restrictions", "countries", "remote_modality")


def _ar_rank(location: str, extra: dict, source: str) -> int:
    """2 = nombra Argentina; 1 = región o remoto que la incluye; 0 = otro país."""
    from jobhunt.qualify.rules import role_in_argentina_scope

    if re.search(r"argentina|buenos\s+aires", location or "", re.I):
        return 2
    return 1 if role_in_argentina_scope(location, extra or {}, source) else 0


def upsert_job(conn: sqlite3.Connection, j: RawJob, run_id: int) -> tuple[int, bool]:
    """Devuelve (job_id, es_nuevo). Un aviso visto en varias fuentes es una sola oportunidad."""
    now = now_iso()
    scope = str(j.extra.get("scope") or "")
    row = conn.execute("SELECT job_id FROM job_sightings WHERE source = ? AND source_id = ?", (j.source, j.source_id)).fetchone()
    job = None
    if row:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (row["job_id"],)).fetchone()
    if job is None:
        job = conn.execute("SELECT * FROM jobs WHERE dedup_key = ?", (j.dedup_key,)).fetchone()

    if job is None:
        cur = conn.execute(
            """INSERT INTO jobs(dedup_key, company, company_norm, title, location, remote, url, apply_url, ats,
                                description, posted_at, sources, primary_source, first_seen, last_seen, extra)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                j.dedup_key, j.company, j.company_norm, j.title, j.location,
                None if j.remote is None else int(j.remote), j.url, j.apply_url, j.ats, j.description,
                j.posted_at, dumps([j.source]), j.source, now, now, dumps(j.extra),
            ),
        )
        job_id, is_new = cur.lastrowid, True
        conn.execute(
            "INSERT INTO job_events(job_id, from_state, to_state, reason, at) VALUES (?, NULL, 'new', ?, ?)",
            (job_id, f"visto en {j.source}", now),
        )
    else:
        job_id, is_new = job["id"], False
        sources = loads(job["sources"], [])
        if j.source not in sources:
            sources.append(j.source)
        updates = {"last_seen": now, "missing_runs": 0, "sources": dumps(sources)}
        # Se prefiere la URL del ATS original (spec: "prefiere la URL del ATS original").
        extra = loads(job["extra"], {})
        old_rank = _ar_rank(job["location"], extra, job["primary_source"])
        new_rank = _ar_rank(j.location, j.extra, j.source) if j.location else old_rank
        current_is_ats = job["primary_source"] in ATS_SOURCES
        # El mismo puesto publicado una vez por país: se queda con la variante más cercana a Argentina.
        better_variant = new_rank > old_rank
        switch = better_variant or (j.is_ats_source and not current_is_ats and new_rank >= old_rank)
        reopen = False
        if switch:
            updates.update(
                location=j.location or job["location"], url=j.url or job["url"], apply_url=j.apply_url or job["apply_url"],
                ats=j.ats or job["ats"], description=j.description or job["description"],
            )
            if j.is_ats_source or better_variant:
                updates["primary_source"] = j.source
            if better_variant:
                updates["remote"] = None if j.remote is None else int(j.remote)
                reopen = job["state"] == "discarded" and (job["state_reason"] or "").startswith("no elegible: ubicación")
                for k in LOCATION_EXTRA_KEYS:  # los datos de ubicación de la variante vieja ya no aplican
                    extra.pop(k, None)
        elif not job["description"] and j.description:
            updates["description"] = j.description
        elif (j.description and j.source == job["primary_source"] and j.description != job["description"]
              and not extra.get("full_description")):
            # El aviso cambió en su fuente: si estaba descartado por puntaje, se vuelve a puntuar (hash en scores).
            updates["description"] = j.description
        for k, v in j.extra.items():
            if k == "emails":
                extra["emails"] = sorted(set(extra.get("emails", [])) | set(v or []))
            elif switch:
                extra[k] = v
            else:
                extra.setdefault(k, v)
        updates["extra"] = dumps(extra)
        sets = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*updates.values(), job_id))
        if reopen:
            where = j.location if len(j.location) <= 80 else j.location[:77] + "..."
            transition(conn, job_id, "new", f"variante del aviso en {where} ({j.source}); se vuelve a calificar")
    conn.execute(
        """INSERT INTO job_sightings(job_id, source, source_id, scope, last_run_id) VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(source, source_id) DO UPDATE SET last_run_id = excluded.last_run_id, scope = excluded.scope, job_id = excluded.job_id""",
        (job_id, j.source, j.source_id, scope, run_id),
    )
    return job_id, is_new


def close_job(conn: sqlite3.Connection, job_id: int, reason: str) -> None:
    transition(conn, job_id, "closed", reason)
    # Cancela lo pendiente: cola manual sin resolver.
    conn.execute(
        "UPDATE manual_queue SET resolved = 1, details = COALESCE(details, '') || ' [cancelado: aviso cerrado]' WHERE job_id = ? AND resolved = 0",
        (job_id,),
    )
    conn.commit()


def detect_closed(conn: sqlite3.Connection, run_id: int, ctx: SourceContext, complete_sources: set[str]) -> int:
    closed = 0
    open_states = ",".join(f"'{s}'" for s in OPEN_STATES)
    # 1) Fuentes de listado completo: ausente en un scope que sí se obtuvo bien.
    for src, scope in ctx.fetched_scopes:
        if src not in complete_sources:
            continue
        missing = conn.execute(
            f"""SELECT DISTINCT s.job_id FROM job_sightings s JOIN jobs j ON j.id = s.job_id
                WHERE s.source = ? AND s.scope = ? AND COALESCE(s.last_run_id, -1) != ?
                  AND j.state IN ({open_states})""",
            (src, scope, run_id),
        ).fetchall()
        for r in missing:
            jid = r["job_id"]
            # Si el mismo aviso sigue visible en otra fuente en esta corrida, no está cerrado.
            still = conn.execute("SELECT 1 FROM job_sightings WHERE job_id = ? AND last_run_id = ?", (jid, run_id)).fetchone()
            if still:
                continue
            conn.execute("UPDATE jobs SET missing_runs = missing_runs + 1 WHERE id = ?", (jid,))
            n = conn.execute("SELECT missing_runs FROM jobs WHERE id = ?", (jid,)).fetchone()["missing_runs"]
            if n >= MISSING_RUNS_TO_CLOSE:
                close_job(conn, jid, f"ausente {n} corridas seguidas en {src}")
                closed += 1
    # 2) Fuentes de búsqueda o sin listado completo: vencido por antigüedad o fecha de expiración.
    cutoff = (datetime.now(timezone.utc) - timedelta(days=STALE_DAYS)).isoformat()
    for r in conn.execute(f"SELECT id, last_seen, extra FROM jobs WHERE state IN ({open_states})").fetchall():
        exp = loads(r["extra"], {}).get("expires_at")
        if r["last_seen"] < cutoff:
            close_job(conn, r["id"], f"sin verse hace más de {STALE_DAYS} días")
            closed += 1
        elif exp and exp < now_iso():
            close_job(conn, r["id"], "aviso vencido según la fuente")
            closed += 1
    conn.commit()
    return closed


def run_discovery(conn: sqlite3.Connection, ctx: SourceContext, sources: list[Source], run_id: int) -> dict:
    stats = {"sources": {}, "new": 0, "seen": 0, "closed": 0, "errors": []}
    complete = {s.name for s in sources if s.complete_listing}
    # Sólo cuentan los scopes obtenidos en ESTA corrida: un board caído no puede cerrar avisos.
    ctx.fetched_scopes.clear()
    for src in sources:
        before = len(ctx.errors)
        try:
            jobs = src.fetch(ctx)
            err = None
        except Exception as e:  # una fuente caída no frena la corrida
            jobs, err = [], f"{type(e).__name__}: {e}"
        partial = ctx.errors[before:]
        conn.execute(
            "INSERT INTO source_runs(run_id, source, fetched, error) VALUES (?, ?, ?, ?)",
            (run_id, src.name, len(jobs), err or ("; ".join(partial)[:2000] if partial else None)),
        )
        new = 0
        for j in jobs:
            if not j.company or not j.title:
                continue
            _, is_new = upsert_job(conn, j, run_id)
            new += int(is_new)
        conn.commit()
        stats["sources"][src.name] = {"fetched": len(jobs), "new": new, "error": err, "partial_errors": len(partial)}
        stats["new"] += new
        stats["seen"] += len(jobs)
        if err:
            stats["errors"].append(f"{src.name}: {err}")
        stats["errors"].extend(partial)
    stats["closed"] = detect_closed(conn, run_id, ctx, complete)
    return stats
