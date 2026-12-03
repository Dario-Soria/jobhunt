"""Grupo 1: base del proyecto (spec pipeline-tracking: estados, idempotencia, lock)."""
import subprocess
import sys

import pytest

from jobhunt.config import PROJECT_ROOT
from jobhunt.db import connect, table_names
from jobhunt.lock import RunLock, RunLocked
from jobhunt.state import history, transition


def test_cli_help_runs():
    r = subprocess.run([sys.executable, "-m", "jobhunt", "--help"], capture_output=True, text=True, cwd=PROJECT_ROOT)
    assert r.returncode == 0 and "run" in r.stdout


def test_schema_creates_all_tables(tmp_path):
    conn = connect(tmp_path / "x.db")
    expected = {"companies", "jobs", "job_sightings", "job_events", "scores", "contacts", "materials", "deliveries",
                "manual_queue", "connections", "llm_costs", "runs", "source_runs", "meta"}
    assert expected <= set(table_names(conn))


def test_shadow_mode_is_default(cfg):
    assert cfg.shadow("email") and cfg.shadow("ats")


def test_overlapping_run_is_rejected(tmp_path):
    a = RunLock(tmp_path / "run.lock")
    a.acquire()
    with pytest.raises(RunLocked):
        RunLock(tmp_path / "run.lock").acquire()
    a.release()
    RunLock(tmp_path / "run.lock").acquire()  # liberado: se puede volver a tomar


def test_stale_lock_is_recovered(tmp_path):
    (tmp_path / "run.lock").write_text("999999")  # pid que no existe
    lock = RunLock(tmp_path / "run.lock")
    lock.acquire()
    assert lock.acquired


def test_overlapping_run_does_nothing(cfg):
    from jobhunt.run import run

    lock = RunLock(cfg.data_dir / "run.lock")
    lock.acquire()
    try:
        assert "skipped" in run(cfg, stages={"collect"})
    finally:
        lock.release()


def test_state_transitions_are_recorded(conn):
    conn.execute("INSERT INTO jobs(dedup_key, company, company_norm, title, first_seen, last_seen) VALUES ('k', 'A', 'a', 'T', 'x', 'x')")
    transition(conn, 1, "qualified", "puntaje 90")
    transition(conn, 1, "prepared", "materiales listos")
    transition(conn, 1, "sent", "enviado")
    h = history(conn, 1)
    assert [e["to_state"] for e in h] == ["qualified", "prepared", "sent"]
    assert h[-1]["from_state"] == "prepared" and h[-1]["reason"] == "enviado" and h[-1]["at"]


def test_private_files_are_not_versioned():
    gi = (PROJECT_ROOT / ".gitignore").read_text()
    for pat in ("data/", ".env", "config.yaml", "token.json"):
        assert pat in gi
    r = subprocess.run(["git", "check-ignore", "data/profile.yaml", "data/jobhunt.db", "data/Connections.csv", ".env"],
                       cwd=PROJECT_ROOT, capture_output=True, text=True)
    assert len(r.stdout.strip().splitlines()) == 4
