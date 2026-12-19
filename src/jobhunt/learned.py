"""Respuestas que el candidato cargó a mano en los formularios: se aprenden para reusarlas la próxima vez.

Se guardan en data/learned_answers.yaml (fuera del perfil, que tiene comentarios escritos a mano). Nunca se aprenden
campos sensibles (salario, autorización de trabajo, declaraciones legales, datos demográficos) ni lo que el perfil
ya responde (nombre, email, país, etc.).
"""
from __future__ import annotations

import difflib
import json
import logging
import re
from pathlib import Path
from typing import Optional

import yaml

from jobhunt.db import now_iso
from jobhunt.text import strip_accents

log = logging.getLogger("jobhunt")

LEARNED_FILE = "learned_answers.yaml"
MATCH_RATIO = 0.9
CHOICE_TYPES = ("select", "combobox", "radio_group")

# Valor actual de cada campo detectado por SCAN_JS, indexado por data-jh.
VALUES_JS = r"""
(fields) => {
  const out = {};
  const el = i => document.querySelector(`[data-jh="${i}"]`);
  for (const f of fields) {
    const e = el(f.idx[0]); if (!e) continue;
    let v = '';
    if (f.type === 'radio_group') {
      f.idx.forEach((i, k) => { const x = el(i); if (x && x.checked) v = f.options[k]; });
    } else if (f.type === 'checkbox_group') {
      v = f.idx.map((i, k) => { const x = el(i); return x && x.checked ? f.options[k] : null; }).filter(Boolean).join(' | ');
    } else if (f.type === 'combobox') {
      let c = e, found = false;
      for (let d = 0; d < 6 && c; d++, c = c.parentElement) if (/control/.test(c.className || '')) { v = (c.innerText || '').trim(); found = true; break; }
      if (!found && e.tagName === 'INPUT') v = (e.value || '').trim();  // Ashby: el valor elegido queda en el input
      if (/^select\.*$/i.test(v)) v = '';
      v = v.split('\n').map(s => s.trim()).filter(Boolean).join(' | ');
    } else if (f.type === 'select') {
      const o = e.selectedOptions && e.selectedOptions[0]; v = o && !/^select/i.test(o.text) ? o.text.trim() : '';
    } else if (f.type === 'yesno') {
      const box = e.closest('.ashby-application-form-input-yesno, [class*="yesno"]');
      const b = box && box.querySelector('button[aria-pressed="true"], button[class*="active"], button[class*="selected"]');
      v = b ? b.innerText.trim() : '';
    } else if (f.type !== 'file' && f.type !== 'checkbox') {
      v = e.value || '';
    }
    out[String(f.idx[0])] = v;
  }
  return out;
}
"""


def snapshot_install_js(key: str = "jh_snapshot") -> str:
    """Al tocar Enviar, guarda lo que hay en el formulario: en sessionStorage (para la página de confirmación) y en
    localStorage bajo `key` (sobrevive a cerrar la pestaña o Chrome)."""
    from jobhunt.deliver.ats_forms import SCAN_JS

    return (
        "() => { if (window.__jhSnap) return; window.__jhSnap = true;\n"
        f"const KEY = {json.dumps(key)};\n"
        f"const scan = {SCAN_JS.strip()};\nconst values = {VALUES_JS.strip()};\n"
        "const snap = () => { try { const f = scan(); const s = JSON.stringify({fields: f, values: values(f), at: Date.now(),"
        " prefilled: sessionStorage.getItem('jh_prefilled') || '{}'});"
        " sessionStorage.setItem('jh_snapshot', s); localStorage.setItem(KEY, s); } catch (e) {} };\n"
        "document.addEventListener('pointerdown', e => { const b = e.target.closest('button, input[type=submit]');"
        " if (b && /submit|apply|send|enviar|postul/i.test((b.innerText || b.value || '') + ' ' + (b.type || ''))) snap(); }, true);\n"
        "document.addEventListener('submit', snap, true);\n}"
    )


def qkey(label: str) -> str:
    """Clave normalizada de una pregunta: sin acentos, asteriscos, aclaraciones de largo ni puntuación."""
    t = strip_accents(label or "").lower()
    t = re.sub(r"\((max|maximum|up to)[^)]*\)", " ", t)
    t = re.sub(r"[\*✱]", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def learned_path(data_dir: Path) -> Path:
    return Path(data_dir) / LEARNED_FILE


def load_learned(path: Path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    except yaml.YAMLError as e:
        log.warning("learned_answers.yaml inválido (%s); lo ignoro", e)
        return []
    return [d for d in data if isinstance(d, dict) and d.get("question") and d.get("answer")]


def find_learned(entries: list[dict], label: str) -> Optional[dict]:
    want = qkey(label)
    if not want:
        return None
    best, score = None, 0.0
    for e in entries:
        k = qkey(e["question"])
        if k == want:
            return e
        r = difflib.SequenceMatcher(None, want, k).ratio()
        if r > score:
            best, score = e, r
    return best if score >= MATCH_RATIO else None


def harvest(fields, values: dict, profile, prefilled: Optional[dict] = None) -> list[dict]:
    """Respuestas del candidato que vale la pena recordar (no sensibles, no cubiertas por el perfil, no del agente)."""
    from jobhunt.forms import decide_field

    prefilled = prefilled or {}
    out = []
    for f in fields:
        if f.type in ("file", "checkbox"):
            continue
        label = f.clean_label
        value = str(values.get(str(f.idx[0])) or "").strip()
        if not label or not value:
            continue
        d = decide_field(profile, label, is_open_text=f.type == "textarea", role_in_ar_scope=False)
        if d.kind == "sensitive":
            continue
        if d.kind == "standard":
            # Solo se aprende si en un desplegable el candidato eligió otra cosa que la respuesta del perfil
            # (p.ej. el título del perfil no estaba entre las opciones). País/teléfono quedan siempre del perfil.
            alts = [a.strip().lower() for a in (d.answer or "").split("|")]
            if f.type not in CHOICE_TYPES or qkey(label) in ("country", "phone") or value.lower() in alts:
                continue
        if prefilled.get(label) == value:
            continue  # lo puso el agente y el candidato no lo cambió
        out.append({"question": label, "answer": value, "type": f.type, "options": list(f.options or [])})
    return out


def save_learned(path: Path, items: list[dict], job: Optional[dict] = None) -> list[dict]:
    """Agrega o actualiza (por pregunta) y devuelve lo que cambió."""
    if not items:
        return []
    path = Path(path)
    entries = load_learned(path)
    by_key = {qkey(e["question"]): e for e in entries}
    changed = []
    src = f"{job.get('company', '')} #{job.get('id', '')}".strip() if job else ""
    for it in items:
        k = qkey(it["question"])
        cur = by_key.get(k)
        if cur and cur.get("answer") == it["answer"]:
            continue
        new = {"question": it["question"], "answer": it["answer"], "type": it.get("type", ""),
               "learned_from": src, "learned_at": now_iso()}
        if it.get("options"):
            new["options"] = it["options"]
        if cur:
            cur.clear()
            cur.update(new)
        else:
            entries.append(new)
            by_key[k] = new
        changed.append(new)
    if changed:
        path.parent.mkdir(parents=True, exist_ok=True)
        header = ("# Respuestas que cargaste a mano en formularios; el agente las reusa en preguntas iguales.\n"
                  "# Podés editarlas o borrarlas. Nunca se guardan salario ni datos sensibles.\n")
        path.write_text(header + yaml.safe_dump(entries, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8")
    return changed


def learn_from_snapshot(snap: dict, profile, path: Path, job: Optional[dict] = None) -> list[dict]:
    from jobhunt.deliver.ats_forms import fields_from_raw

    try:
        prefilled = json.loads(snap.get("prefilled") or "{}")
    except (TypeError, ValueError):
        prefilled = {}
    fields = fields_from_raw(snap.get("fields") or [])
    return save_learned(path, harvest(fields, snap.get("values") or {}, profile, prefilled), job)


def learn_from_page(page, profile, path: Path, job: Optional[dict] = None, use_snapshot: bool = False) -> list[dict]:
    """Lee el formulario (o la foto tomada al enviar) y guarda las respuestas del candidato."""
    from jobhunt.deliver.ats_forms import scan

    if use_snapshot:
        raw = page.evaluate("() => sessionStorage.getItem('jh_snapshot')")
        return learn_from_snapshot(json.loads(raw), profile, path, job) if raw else []
    prefilled = {}
    try:
        prefilled = json.loads(page.evaluate("() => sessionStorage.getItem('jh_prefilled') || '{}'"))
    except Exception:
        pass
    fields = scan(page)
    values = page.evaluate(VALUES_JS, [{"idx": f.idx, "type": f.type, "options": f.options} for f in fields])
    return save_learned(path, harvest(fields, values, profile, prefilled), job)


def learned_facts(entries: list[dict]) -> list[str]:
    return [f"Candidate's own form answer — {e['question']}: {e['answer']}" for e in entries]
