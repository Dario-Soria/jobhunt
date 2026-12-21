"""CLI: `python -m jobhunt <comando>` (o `jobhunt <comando>`)."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

from jobhunt.config import load_config


def _conn(cfg):
    from jobhunt.db import connect

    return connect(cfg.db_path)


def cmd_run(cfg, args) -> int:
    from jobhunt.run import run

    stages = set(args.stages.split(",")) if args.stages else None
    stats = run(cfg, stages=stages, send_digest=not args.no_digest_email, scheduled=args.scheduled)
    print(json.dumps({k: v for k, v in stats.items()}, ensure_ascii=False, indent=1, default=str)[:6000])
    return 0


def cmd_status(cfg, args) -> int:
    conn = _conn(cfg)
    by_state = {r["state"]: r["n"] for r in conn.execute("SELECT state, COUNT(*) n FROM jobs GROUP BY state")}
    print("Oportunidades por estado:", json.dumps(by_state, ensure_ascii=False))
    print("Cola manual pendiente:", conn.execute("SELECT COUNT(*) n FROM manual_queue WHERE resolved = 0").fetchone()["n"])
    print("Modo sombra:", {c: cfg.shadow(c) for c in ("email", "ats")}, "· STOP:", cfg.path("stop_file").exists())
    from jobhunt.llm import credentials_present, spent_today

    print(f"LLM: credenciales={'sí' if credentials_present() else 'no'} · gastado hoy USD {spent_today(conn):.4f}")
    rows = conn.execute(
        """SELECT j.id, j.company, j.title, j.segment, s.score, j.state FROM jobs j JOIN scores s ON s.job_id = j.id
           WHERE j.state IN ('qualified', 'prepared', 'manual', 'sent', 'followup_sent', 'replied') ORDER BY s.score DESC LIMIT 25"""
    ).fetchall()
    for r in rows:
        print(f"  #{r['id']:<5} [{r['score']}] seg{r['segment']} {r['state']:<13} {r['company']} — {r['title']}")
    return 0


def _refresh_pending(cfg, conn) -> None:
    from jobhunt import pending
    from jobhunt.profile import load_profile

    try:
        pending.write_page(conn, cfg, load_profile(cfg.data_dir / "profile.yaml"))
    except Exception as e:  # la página es una comodidad: nunca frena el comando
        print(f"(no pude actualizar la página de pendientes: {e})")


def cmd_queue(cfg, args) -> int:
    conn = _conn(cfg)
    if args.action in ("done", "fill") and args.id is None:
        print("Falta el número de la cola (ver `jobhunt queue`)")
        return 2
    if args.action == "done":
        conn.execute("UPDATE manual_queue SET resolved = 1 WHERE id = ?", (args.id,))
        conn.commit()
        _refresh_pending(cfg, conn)
        print(f"#{args.id} marcado como resuelto")
        return 0
    if args.action == "fill":
        return _queue_fill(cfg, conn, args.id)
    for r in conn.execute(
        """SELECT m.id, m.channel, m.reason, m.link, j.company, j.title FROM manual_queue m JOIN jobs j ON j.id = m.job_id
           WHERE m.resolved = 0 ORDER BY m.id"""
    ):
        print(f"#{r['id']:<5} {r['channel']:<6} {r['company']} — {r['title']}\n        {r['reason']}\n        {r['link']}")
    return 0


def _queue_fill(cfg, conn, qid: int) -> int:
    """Deja el formulario de un pendiente cargado en una pestaña de Chrome, sin enviarlo."""
    import re
    from pathlib import Path

    from jobhunt import pending
    from jobhunt.db import loads
    from jobhunt.deliver.ats_forms import SUPPORTED_ATS, FormFiller
    from jobhunt.deliver.browser import has_open_tab, record_open_tab
    from jobhunt.profile import load_profile
    from jobhunt.qualify.rules import role_in_argentina_scope

    r = conn.execute("SELECT m.*, j.* , m.id AS qid FROM manual_queue m JOIN jobs j ON j.id = m.job_id WHERE m.id = ?",
                     (qid,)).fetchone()
    if r is None:
        print(f"No existe el pendiente #{qid}")
        return 2
    job = dict(r)
    job["id"] = job["job_id"]
    if job.get("ats") not in SUPPORTED_ATS:
        print(f"#{qid}: el agente no sabe llenar formularios de '{job.get('ats')}'. Usá el link: {job['link']}")
        return 1
    if has_open_tab(conn, job["id"]):
        print(f"#{qid}: ya está abierta en Chrome (pestaña [JH {job['id']}])")
        return 0
    cv = pending._latest(conn, job["id"], "cv")
    if not cv or not cv.get("path"):
        print(f"#{qid}: no hay un CV aprobado para esta postulación")
        return 1
    from jobhunt.prepare import cv as cvmod

    if not cvmod.is_current(cv):
        print(f"#{qid}: el CV guardado es del formato anterior y no se usa. Se genera de nuevo en la próxima corrida "
              "(o ahora: jobhunt run --stages prepare)")
        return 1
    answers = {a["question"]: a["answer"] for a in pending._answers(conn, job["id"])}
    profile = load_profile(cfg.data_dir / "profile.yaml")
    shot = cfg.data_dir / "screenshots" / f"{job['id']}_{re.sub(r'[^A-Za-z0-9]+', '_', job['company'])[:30]}_manual.png"
    in_scope = role_in_argentina_scope(job.get("location") or "", loads(job.get("extra"), {}), job.get("primary_source") or "")
    out = FormFiller(cfg, profile).run(job.get("apply_url") or job["link"], Path(cv["path"]), answers, shot, submit=False,
                                       role_in_ar_scope=in_scope, job=job, keep_open=True)
    if out.tab_target:
        record_open_tab(conn, job["id"], out.tab_target, job.get("apply_url") or job["link"])
        _refresh_pending(cfg, conn)
        print(f"#{qid}: listo, quedó cargado en Chrome (pestaña [JH {job['id']}]). Revisalo y envialo vos.")
        if out.reasons:
            print("  Falta completar: " + "; ".join(out.reasons))
        return 0
    print(f"#{qid}: no pude dejar la pestaña abierta (¿Chrome no arrancó?). Motivos: {out.reasons}")
    return 1


def cmd_pendientes(cfg, args) -> int:
    from jobhunt import pending
    from jobhunt.profile import load_profile

    conn = _conn(cfg)
    path = pending.write_page(conn, cfg, load_profile(cfg.data_dir / "profile.yaml"))
    if not args.no_open:
        pending.open_page(path)
    print(path)
    return 0


def cmd_learn(cfg, args) -> int:
    """Aprende ya lo que completaste a mano en las pestañas abiertas (la corrida programada también lo hace)."""
    from playwright.sync_api import sync_playwright

    from jobhunt.deliver.browser import cdp_url, chrome_alive, target_id
    from jobhunt.learned import learn_from_page, learned_path
    from jobhunt.profile import load_profile

    conn = _conn(cfg)
    tabs = {r["target_id"]: r["job_id"] for r in conn.execute("SELECT * FROM open_tabs")}
    if not tabs or not chrome_alive(cfg):
        print("No hay pestañas del agente abiertas en Chrome.")
        return 0
    profile = load_profile(cfg.data_dir / "profile.yaml")
    total = 0
    with sync_playwright() as pw:
        b = pw.chromium.connect_over_cdp(cdp_url(cfg))
        for ctx in b.contexts:
            for page in ctx.pages:
                jid = tabs.get(target_id(page))
                if jid is None:
                    continue
                job = dict(conn.execute("SELECT id, company FROM jobs WHERE id = ?", (jid,)).fetchone())
                got = learn_from_page(page, profile, learned_path(cfg.data_dir), job)
                total += len(got)
                print(f"[JH {jid}] {job['company']}: {len(got)} respuestas nuevas o cambiadas")
                for g in got:
                    print(f"   - {g['question'][:90]} => {g['answer'][:120]}")
    print(f"Total: {total}. Guardadas en {learned_path(cfg.data_dir)}")
    return 0


def cmd_shortcut(cfg, args) -> int:
    from jobhunt import pending

    lnk = pending.create_shortcut(cfg, remove=args.remove)
    print(("Eliminado: " if args.remove else "Acceso directo creado: ") + str(lnk))
    return 0


def cmd_companies(cfg, args) -> int:
    from jobhunt import discovery

    conn = _conn(cfg)
    registry = cfg.root / "companies.yaml"
    if args.action == "list":
        # 'unlisted' no se lista: es solo la memoria de que la empresa no tiene portal público.
        for r in conn.execute("SELECT name, segment, ats, slug, status, origin, note FROM companies "
                              "WHERE status != 'unlisted' ORDER BY status, segment, name"):
            status = "active*" if r["status"] == "active" and r["origin"] == "auto" else r["status"]
            print(f"{status:<9} seg{r['segment'] or 0} {r['name']:<28} {r['ats'] or '':<11} {r['slug'] or ''} {r['note'] or ''}")
        if conn.execute("SELECT 1 FROM companies WHERE status = 'active' AND origin = 'auto'").fetchone():
            print('\nactive* = entró sola al registro (un aviso elegible estaba en su portal). Sacarla: jobhunt companies reject "Nombre"')
        return 0
    if args.action == "reject":
        discovery.reject_company(conn, args.name)
        print(f"{args.name}: rechazada")
        return 0
    # approve: detecta el board público del ATS (o usa --ats/--slug).
    ats, slug = args.ats, args.slug
    if not (ats and slug):
        ats, slug = detect_board(args.name)
        if not ats:
            print("No encontré un board público de Greenhouse/Lever/Ashby. Pasá --ats y --slug.")
            return 1
    seg = conn.execute("SELECT segment FROM companies WHERE norm_name = ?", (discovery.norm_company(args.name),)).fetchone()
    discovery.approve_company(conn, registry, args.name, ats, slug, args.segment if args.segment is not None else (seg["segment"] if seg else 0))
    print(f"{args.name}: aprobada ({ats}/{slug}) y agregada a companies.yaml")
    return 0


def detect_board(name: str):
    from jobhunt.deliver.resolve import detect_board as _detect
    from jobhunt.http import Http

    return _detect(Http(), name)


def cmd_gmail_auth(cfg, args) -> int:
    from jobhunt.gmail import authorize

    authorize(cfg.get("gmail.sender"), cfg.path("gmail.client_secrets"))
    print("Gmail autorizado. Token guardado en el Administrador de credenciales de Windows.")
    return 0


def cmd_set_key(cfg, args) -> int:
    """Pide la clave de Claude con entrada oculta y la guarda en el keyring (nunca en archivos ni logs)."""
    import getpass

    import keyring

    from jobhunt.llm import KEYRING_SERVICE, KEYRING_USER

    if args.remove:
        try:
            keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
        except Exception:
            pass
        print("Clave de Claude eliminada del Administrador de credenciales.")
        return 0
    key = getpass.getpass("Pegá tu clave de API de Claude (no se muestra): ").strip()
    if not key.startswith("sk-ant-"):
        print("Eso no parece una clave de Anthropic (empiezan con 'sk-ant-'). No guardé nada.")
        return 1
    if not key.startswith("sk-ant-api"):
        print("Aviso: las claves de API suelen empezar con 'sk-ant-api'. La guardo igual; si falla, generá una en console.anthropic.com.")
    keyring.set_password(KEYRING_SERVICE, KEYRING_USER, key)
    print("Clave guardada en el Administrador de credenciales de Windows. Probala con: jobhunt check-llm")
    return 0


def cmd_check_llm(cfg, args) -> int:
    """Hace una llamada mínima al modelo chico para confirmar que la clave funciona."""
    from jobhunt.llm import LLM, LLMUnavailable, obj

    conn = _conn(cfg)
    llm = LLM(cfg, conn)
    try:
        out = llm.json("small", "Reply with ok=true.", "ping", obj({"ok": {"type": "boolean"}}), purpose="check", max_tokens=200)
    except LLMUnavailable as e:
        print(f"Sin credenciales: {e}")
        return 1
    except Exception as e:  # el mensaje del SDK no incluye la clave
        print(f"La clave no funcionó: {type(e).__name__}: {str(e)[:300]}")
        return 1
    print(f"Claude responde OK ({llm.small}): {out}")
    return 0


def cmd_profile(cfg, args) -> int:
    from jobhunt.profile import ProfileError, load_profile

    try:
        p = load_profile(cfg.data_dir / "profile.yaml")
    except ProfileError as e:
        print(f"ERROR: {e}")
        return 1
    print(f"Perfil OK: {p.name} · {len(p.experience)} experiencias · {len(p.projects)} proyectos · {len(p.facts())} hechos")
    blanks = [k for k, v in p.standard_answers.items() if not v]
    if blanks:
        print("Respuestas estándar vacías (esas preguntas irán a la cola manual):", ", ".join(blanks))
    return 0


def cmd_import_connections(cfg, args) -> int:
    from jobhunt.connections import import_connections

    n = import_connections(_conn(cfg), cfg.data_dir / "Connections.csv")
    print(f"{n} conexiones importadas" if n else "No encontré data/Connections.csv")
    return 0 if n else 1


def cmd_stop(cfg, args) -> int:
    p = cfg.path("stop_file")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("STOP\n", encoding="utf-8")
    print(f"STOP activo ({p}): no sale ningún envío hasta `jobhunt resume`.")
    return 0


def cmd_resume(cfg, args) -> int:
    cfg.path("stop_file").unlink(missing_ok=True)
    print("STOP desactivado.")
    return 0


def cmd_report(cfg, args) -> int:
    """Resumen diario por mail (lo dispara la tarea programada jobhunt-report a las 13:00)."""
    from jobhunt.db import connect
    from jobhunt.report import send_report
    from jobhunt.run import setup_logging

    setup_logging(cfg)
    conn = connect(cfg.db_path)
    try:
        res = send_report(conn, cfg, send=not args.no_send, sample=args.sample)
    finally:
        conn.close()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if (res["sent"] or args.no_send) else 1


def cmd_mail_setup(cfg, args) -> int:
    """Guarda la contraseña de aplicación de Gmail (entrada oculta) y manda un mail de prueba."""
    import getpass

    import keyring

    from jobhunt.report import SMTP_KEYRING_SERVICE, SmtpMailer, report_to

    sender = cfg.get("gmail.sender", "")
    if not sender:
        print("Falta gmail.sender en config.yaml (tu dirección de Gmail).")
        return 2
    print(f"Cuenta: {sender}")
    print("Creá la contraseña en https://myaccount.google.com/apppasswords (requiere verificación en 2 pasos).")
    pw = getpass.getpass("Pegá la contraseña de aplicación (no se ve al escribir): ").replace(" ", "").strip()
    if not pw:
        print("No se guardó nada.")
        return 2
    mailer = SmtpMailer(sender, pw)
    try:
        mailer.send(report_to(cfg), "[jobhunt] Prueba de mail",
                    "Si te llegó esto, el resumen diario y los avisos de falla ya pueden salir.")
    except Exception as e:
        print(f"No pude mandar el mail de prueba ({e}). No se guardó la contraseña.")
        return 1
    keyring.set_password(SMTP_KEYRING_SERVICE, sender, pw)
    print(f"Listo: mandé un mail de prueba a {report_to(cfg)} y guardé la contraseña en el Administrador de credenciales.")
    return 0


def cmd_schedule(cfg, args) -> int:
    script = cfg.root / "scripts" / "register_task.ps1"
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)] + (["-Remove"] if args.remove else [])
    return subprocess.call(cmd)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="jobhunt", description="Agente local de búsqueda de trabajo")
    p.add_argument("--config", help="ruta a config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="corrida completa (lo que dispara la tarea programada)")
    r.add_argument("--stages", help="subconjunto: collect,qualify,prepare,deliver,track,digest")
    r.add_argument("--no-digest-email", action="store_true", help="escribe el digest pero no lo manda por mail")
    r.add_argument("--scheduled", action="store_true", help="la lanza la tarea programada: no corre después de la hora del resumen")
    r.set_defaults(fn=cmd_run)

    sub.add_parser("status", help="resumen del estado").set_defaults(fn=cmd_status)

    q = sub.add_parser("queue", help="cola manual: list | done <n> | fill <n> (lo deja cargado en Chrome)")
    q.add_argument("action", choices=["list", "done", "fill"], nargs="?", default="list")
    q.add_argument("id", type=int, nargs="?")
    q.set_defaults(fn=cmd_queue)

    pe = sub.add_parser("pendientes", help="genera y abre la página de postulaciones pendientes")
    pe.add_argument("--no-open", action="store_true", help="solo la genera")
    pe.set_defaults(fn=cmd_pendientes)
    sub.add_parser("learn", help="aprende lo que completaste a mano en las pestañas abiertas").set_defaults(fn=cmd_learn)
    sc = sub.add_parser("shortcut", help="crea el acceso directo 'Postulaciones pendientes' en el escritorio")
    sc.add_argument("--remove", action="store_true")
    sc.set_defaults(fn=cmd_shortcut)

    c = sub.add_parser("companies", help="registro de empresas")
    c.add_argument("action", choices=["list", "approve", "reject"])
    c.add_argument("name", nargs="?")
    c.add_argument("--ats", choices=["greenhouse", "lever", "ashby"])
    c.add_argument("--slug")
    c.add_argument("--segment", type=int)
    c.set_defaults(fn=cmd_companies)

    sk = sub.add_parser("set-key", help="guarda la clave de Claude en el Administrador de credenciales (entrada oculta)")
    sk.add_argument("--remove", action="store_true")
    sk.set_defaults(fn=cmd_set_key)
    sub.add_parser("check-llm", help="prueba que la clave de Claude funcione (1 llamada mínima)").set_defaults(fn=cmd_check_llm)
    sub.add_parser("gmail-auth", help="autoriza Gmail (una vez)").set_defaults(fn=cmd_gmail_auth)
    rp = sub.add_parser("report", help="manda el resumen diario por mail (lo dispara la tarea de las 13:00)")
    rp.add_argument("--no-send", action="store_true", help="lo arma y lo guarda en data/reports sin mandarlo")
    rp.add_argument("--sample", action="store_true",
                    help="manda un ejemplo con [ejemplo] en el asunto, sin mover el período del próximo resumen")
    rp.set_defaults(fn=cmd_report)
    sub.add_parser("mail-setup", help="guarda la contraseña de aplicación de Gmail para el resumen y los avisos").set_defaults(fn=cmd_mail_setup)
    sub.add_parser("profile", help="valida data/profile.yaml").set_defaults(fn=cmd_profile)
    sub.add_parser("import-connections", help="importa data/Connections.csv").set_defaults(fn=cmd_import_connections)
    sub.add_parser("stop", help="interruptor de emergencia: frena todo envío").set_defaults(fn=cmd_stop)
    sub.add_parser("resume", help="desactiva el interruptor de emergencia").set_defaults(fn=cmd_resume)
    s = sub.add_parser("schedule", help="registra las tareas programadas de Windows (corrida 09:00; resumen 13:00)")
    s.add_argument("--remove", action="store_true")
    s.set_defaults(fn=cmd_schedule)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "cmd", None) == "companies" and args.action in ("approve", "reject") and not args.name:
        print("Falta el nombre de la empresa")
        return 2
    cfg = load_config(args.config)
    return int(args.fn(cfg, args) or 0)


if __name__ == "__main__":
    sys.exit(main())
