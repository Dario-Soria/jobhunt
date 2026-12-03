"""Importación del Connections.csv del export oficial de LinkedIn (sin scraping)."""
from __future__ import annotations

import csv
import io
import sqlite3
from pathlib import Path

from jobhunt.text import norm_company

HEADER_START = "First Name"


def parse_connections_csv(text: str) -> list[dict]:
    lines = text.splitlines()
    # El export trae líneas de "Notes:" antes del encabezado real.
    start = next((i for i, l in enumerate(lines) if l.lstrip("﻿").startswith(HEADER_START)), None)
    if start is None:
        raise ValueError("no encontré el encabezado 'First Name,...' en Connections.csv")
    reader = csv.DictReader(io.StringIO("\n".join(lines[start:])))
    out = []
    for r in reader:
        r = {(k or "").lstrip("﻿").strip(): (v or "").strip() for k, v in r.items()}
        if not (r.get("First Name") or r.get("Last Name")):
            continue
        out.append(
            {
                "first_name": r.get("First Name", ""),
                "last_name": r.get("Last Name", ""),
                "profile_url": r.get("URL", ""),
                "email": r.get("Email Address", ""),
                "company": r.get("Company", ""),
                "company_norm": norm_company(r.get("Company", "")),
                "position": r.get("Position", ""),
                "connected_on": r.get("Connected On", ""),
            }
        )
    return out


def import_connections(conn: sqlite3.Connection, csv_path: Path) -> int:
    csv_path = Path(csv_path)
    if not csv_path.exists():
        return 0
    rows = parse_connections_csv(csv_path.read_text(encoding="utf-8-sig", errors="replace"))
    conn.execute("DELETE FROM connections")
    for r in rows:
        conn.execute(
            """INSERT OR REPLACE INTO connections
               (first_name, last_name, profile_url, email, company, company_norm, position, connected_on)
               VALUES (:first_name, :last_name, NULLIF(:profile_url, ''), :email, :company, :company_norm, :position, :connected_on)""",
            r,
        )
    conn.commit()
    return len(rows)


def connections_at(conn: sqlite3.Connection, company_norm: str) -> list[dict]:
    if not company_norm:
        return []
    return [dict(r) for r in conn.execute("SELECT * FROM connections WHERE company_norm = ?", (company_norm,))]
