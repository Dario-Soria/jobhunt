"""Llenado de formularios de Greenhouse, Lever y Ashby con Playwright (design D8).

Reglas duras:
- Nunca resuelve ni evade CAPTCHAs: si aparece un desafío visible, se detiene y deriva a la cola manual.
- Campos sensibles (salario, autorización/visa, declaraciones legales, demografía) nunca se responden.
- Campos que no se pueden responder con el perfil -> cola manual.
- En modo sombra completa todo y saca captura, pero NO hace clic en enviar.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from jobhunt.deliver.browser import banner_items, ensure_chrome, mark_tab, snapshot_key, target_id
from jobhunt.forms import decide_field
from jobhunt.learned import find_learned, snapshot_install_js
from jobhunt.profile import Profile

log = logging.getLogger("jobhunt")

SUPPORTED_ATS = ("greenhouse", "lever", "ashby")

SCAN_JS = r"""
() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const labelFor = (el) => {
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l && clean(l.innerText)) return clean(l.innerText);
    }
    const lb = el.getAttribute('aria-labelledby');
    if (lb) {
      const t = clean(lb.split(/\s+/).map(id => (document.getElementById(id) || {}).innerText || '').join(' '));
      if (t) return t;
    }
    if (el.getAttribute('aria-label')) return clean(el.getAttribute('aria-label'));
    const fs = el.closest('fieldset');
    if (fs && (el.type === 'radio' || el.type === 'checkbox')) {
      const lg = fs.querySelector('legend');
      if (lg && clean(lg.innerText)) return clean(lg.innerText);
    }
    const wrap = el.closest('label');
    if (wrap && clean(wrap.innerText) && el.type !== 'radio' && el.type !== 'checkbox') return clean(wrap.innerText);
    let p = el.parentElement;
    for (let d = 0; d < 6 && p; d++, p = p.parentElement) {
      const l = p.querySelector(':scope > label, :scope > .application-label, :scope > div > label, :scope > legend, [class*="question-title"], [class*="application-label"], [class*="_label"]');
      if (l && clean(l.innerText)) return clean(l.innerText);
    }
    return clean(el.placeholder || el.name || '');
  };
  // Contenedor de la pregunta y su título (Ashby: .question-title; Lever: .application-label; genérico: legend).
  const entryOf = (el) => el.closest('.ashby-application-form-field-entry, fieldset, .application-question, [class*="fieldEntry"]');
  const titleOf = (el) => {
    const e = entryOf(el);
    if (!e) return null;
    const t = e.querySelector('.ashby-application-form-question-title, legend, [class*="question-title"], .application-label');
    return (t && !t.contains(el) && !t.querySelector('input')) ? t : null;
  };
  const groupOf = (el) => el.closest('[role=group][aria-labelledby], [role=radiogroup][aria-labelledby]');
  const groupLabel = (el) => {
    const g = groupOf(el);
    if (!g) return '';
    return clean(g.getAttribute('aria-labelledby').split(/\s+/).map(id => (document.getElementById(id) || {}).innerText || '').join(' '));
  };
  const choiceLabel = (el) => {
    // Pregunta de un grupo de radios/casillas: no la etiqueta de la opción.
    const gl = groupLabel(el); if (gl) return gl;
    const tt = titleOf(el); if (tt && clean(tt.innerText)) return clean(tt.innerText);
    const fs = el.closest('fieldset'); if (fs) { const lg = fs.querySelector('legend'); if (lg && clean(lg.innerText)) return clean(lg.innerText); }
    let p = (el.closest('label') || el).parentElement;
    for (let d = 0; d < 7 && p; d++, p = p.parentElement) {
      for (const l of p.querySelectorAll('label, legend, .application-label, [class*="question-title"], [class*="_label"], .text')) {
        if (l.querySelector('input') || l.contains(el)) continue;
        if (clean(l.innerText)) return clean(l.innerText);
      }
    }
    return '';
  };
  const optLabel = (el) => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return clean(l.innerText); }
    const w = el.closest('label'); if (w) return clean(w.innerText);
    return clean(el.value);
  };
  const out = []; const groups = {}; let i = 0;
  for (const el of document.querySelectorAll('input, textarea, select')) {
    const tag = el.tagName.toLowerCase();
    let type = tag === 'input' ? (el.type || 'text').toLowerCase() : tag;
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search'].includes(type)) continue;
    if (el.getAttribute('role') === 'combobox') type = 'combobox';
    // Ashby: preguntas Sí/No con dos botones y una casilla oculta.
    const yesno = el.closest('.ashby-application-form-input-yesno, [class*="yesno"]');
    if (yesno && yesno.querySelector('button[data-option]')) type = 'yesno';
    const visible = !!(el.offsetParent || el.getClientRects().length);
    if (!visible && type !== 'file' && type !== 'yesno') continue;
    if (el.closest('[class*="captcha"], iframe')) continue;
    el.setAttribute('data-jh', String(i));
    let label = '';
    if (type === 'radio' || type === 'checkbox') label = choiceLabel(el) || labelFor(el);
    else if (type === 'file') label = groupLabel(el) || labelFor(el);
    else label = labelFor(el);
    const g = groupOf(el);
    const lab = (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)) ||
                (el.name && document.querySelector(`label[for="${CSS.escape(el.name)}"]`)) || null;
    const title = titleOf(el);
    const required = el.required || el.getAttribute('aria-required') === 'true' || (g && g.getAttribute('aria-required') === 'true') ||
                     /[\*✱]\s*$/.test(label) || /\(required\)/i.test(label) || !!(lab && /required/i.test(lab.className || '')) ||
                     !!(title && (/required/i.test(title.className || '') || /[\*✱]\s*$/.test(clean(title.innerText))));
    if (type === 'radio' || type === 'checkbox') {
      const key = type + ':' + (el.name || label);
      if (type === 'radio' || (el.name && document.querySelectorAll(`input[type=checkbox][name="${CSS.escape(el.name)}"]`).length > 1)) {
        if (!groups[key]) { groups[key] = {idx: [], type: type + '_group', label, name: el.name, required, options: []}; out.push(groups[key]); }
        groups[key].idx.push(i); groups[key].options.push(optLabel(el)); groups[key].required = groups[key].required || required;
        i++; continue;
      }
    }
    const f = {idx: [i], type, label, name: el.name || '', id: el.id || '', required, options: []};
    if (type === 'yesno') f.options = Array.from(yesno.querySelectorAll('button[data-option]')).map(b => clean(b.innerText));
    if (tag === 'select') f.options = Array.from(el.options).map(o => clean(o.text)).filter(t => t && !/^select/i.test(t));
    out.push(f); i++;
  }
  return out;
}
"""

CONFIRM_RE = re.compile(
    r"thank(s| you)( so much)? for (applying|your (application|interest))|application (was |has been )?(submitted|received)|"
    r"we('ve| have) received your application|successfully submitted|your application has been sent",
    re.I,
)
SUBMIT_SELECTORS = [
    ".ashby-application-form-submit-button", "button[type=submit]", "input[type=submit]",
    "button:has-text('Submit application')", "button:has-text('Submit')", "button:has-text('Apply')",
]
RESUME_RE = re.compile(r"resume|résumé|\bcv\b|curriculum", re.I)
COVER_RE = re.compile(r"cover\s*letter", re.I)


@dataclass
class FormField:
    idx: list[int]
    type: str
    label: str
    name: str = ""
    required: bool = False
    options: list[str] = field(default_factory=list)

    @property
    def clean_label(self) -> str:
        l = re.sub(r"(\s*[\*✱])+\s*$|\(required\)|\bATTACH RESUME/CV\b", "", self.label or "", flags=re.I).strip()
        l = re.sub(r"[\*✱]+\s*$", "", l).strip()
        return l.split("  ")[0][:300]


@dataclass
class FormOutcome:
    status: str                       # sent | shadow | manual | uncertain
    reasons: list[str] = field(default_factory=list)
    fields: dict[str, str] = field(default_factory=dict)
    screenshot: str = ""
    tab_target: str = ""   # id de la pestaña de Chrome que quedó abierta para el candidato


@dataclass
class Plan:
    fills: list[tuple[FormField, str]] = field(default_factory=list)
    uploads: list[tuple[FormField, Path]] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    missing: list[FormField] = field(default_factory=list)   # campos que quedan para el candidato


def best_option(options: list[str], answer: str) -> Optional[str]:
    """Elige la opción del formulario. `answer` puede traer alternativas separadas por ' | ' (en orden)."""
    if not options or not answer:
        return None
    alternatives = [a.strip() for a in answer.split("|") if a.strip()]
    if len(alternatives) > 1:
        for alt in alternatives:
            hit = best_option(options, alt)
            if hit:
                return hit
        return None
    low = {o.lower(): o for o in options}
    if answer.lower() in low:
        return low[answer.lower()]
    for o in options:
        if answer.lower() in o.lower() or o.lower() in answer.lower():
            return o
    m = difflib.get_close_matches(answer.lower(), list(low), n=1, cutoff=0.6)
    return low[m[0]] if m else None


def plan_fields(
    fields: list[FormField], profile: Profile, cv_path: Path, answers: dict[str, str],
    answer_open: Optional[Callable[[str], Optional[str]]] = None, leave_optional_sensitive_blank: bool = False,
    role_in_ar_scope: bool = False,
) -> Plan:
    plan = Plan()
    resume_done = False
    for f in fields:
        label = f.clean_label
        if f.type == "file":
            if RESUME_RE.search(label + " " + f.name) and not resume_done:
                plan.uploads.append((f, cv_path))
                resume_done = True
            elif f.required and not COVER_RE.search(label + " " + f.name):
                plan.reasons.append(f"archivo requerido que no tengo: {label}")
                plan.missing.append(f)
            elif f.required:
                plan.reasons.append(f"carta de presentación requerida como archivo: {label}")
                plan.missing.append(f)
            continue
        d = decide_field(profile, label, is_open_text=f.type == "textarea", role_in_ar_scope=role_in_ar_scope)
        if d.kind == "sensitive":
            if f.required or not leave_optional_sensitive_blank:
                plan.reasons.append(f"campo sensible ({d.category}): {label}")
                plan.missing.append(f)
            continue
        value: Optional[str] = None
        learned = find_learned(profile.learned_answers, label)
        if d.kind == "standard" and learned and f.type in ("select", "combobox", "radio_group"):
            value = learned["answer"]  # en este desplegable el candidato ya eligió otra opción que la del perfil
        elif d.kind == "standard":
            value = d.answer
        elif learned:
            value = learned["answer"]  # lo que el candidato respondió a mano en una pregunta igual
        elif d.kind == "open":
            value = answers.get(label) or _fuzzy_answer(answers, label)
            if value is None and answer_open is not None:
                value = answer_open(label)
        if f.type == "checkbox_group" and learned:
            picked = [o for o in (best_option(f.options, a.strip()) for a in value.split("|")) if o]
            if picked:
                plan.fills.append((f, " | ".join(dict.fromkeys(picked))))
                continue
            value = None
        elif f.type in ("select", "radio_group", "yesno") and value is not None:
            value = best_option(f.options, value)
        elif f.type == "combobox" and d.kind == "standard" and d.category == "location":
            # Autocompletado: primero la ciudad, si no hay opciones, el país.
            value = " | ".join(dict.fromkeys([profile.location, profile.country]))
        elif value is not None and "|" in value and d.kind == "standard" and f.type != "combobox":
            value = value.split("|")[0].strip()  # campo de texto: la primera alternativa
        if f.type in ("checkbox", "checkbox_group"):
            value = None  # casillas: suelen ser consentimientos -> solo se marcan con una respuesta aprendida
        if f.type == "number" and value is not None and not re.fullmatch(r"\s*-?\d+([.,]\d+)?\s*", value):
            # P. ej. "Start date year" (educación) toma la respuesta de disponibilidad "Immediately": no es un número.
            value = None
        if value is None:
            if f.required:
                plan.reasons.append(f"no puedo responder: {label}")
                plan.missing.append(f)
            continue
        plan.fills.append((f, value))
    if not resume_done:
        plan.reasons.append("no encontré dónde subir el CV")
    return plan


def _fuzzy_answer(answers: dict[str, str], label: str) -> Optional[str]:
    if not answers:
        return None
    m = difflib.get_close_matches(label.lower(), [k.lower() for k in answers], n=1, cutoff=0.75)
    if not m:
        return None
    return next(v for k, v in answers.items() if k.lower() == m[0])


# ---------------------------------------------------------------- navegador

def scan(page) -> list[FormField]:
    return fields_from_raw(page.evaluate(SCAN_JS))


def fields_from_raw(raw: list[dict]) -> list[FormField]:
    fields = [FormField(idx=r["idx"], type=r["type"], label=r["label"], name=(r.get("name") or r.get("id") or ""),
                        required=bool(r["required"]), options=r.get("options") or []) for r in raw]
    # react-select (Greenhouse) agrega un input de texto "requerido" detrás de cada combobox con la misma etiqueta.
    out: list[FormField] = []
    for f in fields:
        if out and f.type == "text" and out[-1].type == "combobox" and out[-1].clean_label == f.clean_label:
            out[-1].required = out[-1].required or f.required
            continue
        out.append(f)
    return out


def challenge_visible(page) -> bool:
    """True si hay un desafío CAPTCHA VISIBLE (los invisibles no cuentan)."""
    for fr in page.frames:
        u = fr.url or ""
        is_challenge = ("recaptcha" in u and "bframe" in u) or ("hcaptcha" in u and "frame=challenge" in u) or \
                       "challenges.cloudflare.com" in u or ("recaptcha" in u and "anchor" in u and "size=invisible" not in u) or \
                       ("hcaptcha" in u and "frame=checkbox" in u and "checkbox-invisible" not in u)
        if not is_challenge:
            continue
        try:
            el = fr.frame_element()
            box = el.bounding_box()
            if box and box["width"] > 60 and box["height"] > 60 and el.is_visible():
                return True
        except Exception:
            continue
    return False


_COMBO_VALUE_JS = """el => {
  let c = el;
  for (let i = 0; i < 6 && c; i++, c = c.parentElement) {
    if (/control/.test(c.className || '')) return (c.innerText || '').trim();
  }
  if (el.tagName === 'INPUT' && /autocomplete/.test(el.className || '')) return (el.value || '').trim();  // Ashby
  return null;
}"""


def _typed_variants(alt: str) -> list[str]:
    """Qué escribir en un autocompletado: la respuesta y, si trae una aclaración entre paréntesis, también esa
    aclaración ("Citizen (Argentina)" -> "Argentina"), porque estos buscadores filtran por el texto escrito."""
    out = [alt]
    m = re.fullmatch(r"\s*(.*?)\s*\((.+?)\)\s*", alt)
    if m:
        out.append(m.group(2).strip())
    return [v for v in dict.fromkeys(out) if v]


def _combobox_value(loc) -> Optional[str]:
    """Texto visible del control (react-select); None si no se puede leer."""
    try:
        return loc.evaluate(_COMBO_VALUE_JS)
    except Exception:
        return None


def _fill_combobox(page, loc, value: str) -> Optional[str]:
    """Elige la opción que mejor coincide con `value` (alternativas con ' | '). Devuelve la elegida o None."""
    alternatives = [a.strip() for a in value.split("|") if a.strip()]
    options = page.locator("[role=option]:visible")
    # 1) Lista desplegada sin filtrar: se elige por coincidencia contra todas las opciones.
    loc.click()
    page.wait_for_timeout(800)
    texts = [t.strip() for t in options.all_inner_texts()]
    hit = best_option(texts, value) if texts else None
    if hit is None:
        # 2) Autocompletado: se escribe cada alternativa y se toma la primera opción sugerida que coincida.
        for typed in (v for alt in alternatives for v in _typed_variants(alt)):
            loc.fill(typed)
            page.wait_for_timeout(1200)
            texts = [t.strip() for t in options.all_inner_texts()]
            hit = best_option(texts, typed) or (texts[0] if len(texts) == 1 else None)
            if hit:
                break
    if hit is None:
        loc.press("Escape")
        return None
    options.filter(has_text=hit).first.click()
    page.wait_for_timeout(300)
    shown = _combobox_value(loc)
    if shown is not None and (not shown or re.fullmatch(r"(?i)select\.*", shown)):
        return None
    return hit


def apply_plan(page, plan: Plan) -> dict[str, str]:
    filled: dict[str, str] = {}
    for f, path in plan.uploads:
        page.locator(f'[data-jh="{f.idx[0]}"]').set_input_files(str(path))
        filled[f.clean_label or "resume"] = Path(path).name
    for f, value in plan.fills:
        loc = page.locator(f'[data-jh="{f.idx[0]}"]')
        if f.type == "select":
            loc.select_option(label=value)
        elif f.type == "radio_group":
            i = f.options.index(value)
            page.locator(f'[data-jh="{f.idx[i]}"]').check()
        elif f.type == "checkbox_group":
            for opt in value.split(" | "):
                page.locator(f'[data-jh="{f.idx[f.options.index(opt)]}"]').check()
        elif f.type == "yesno":
            loc.locator("xpath=..").locator(f'button[data-option="{value.lower()}"]').click()
        elif f.type == "combobox":
            chosen = _fill_combobox(page, loc, value)
            if chosen is None:
                # Ninguna opción coincide: el campo queda para el candidato, marcado, en vez de fallar en silencio.
                if f.required:
                    plan.reasons.append(f"no encontré la opción '{value.split('|')[0].strip()}' en: {f.clean_label}")
                    plan.missing.append(f)
                continue
            value = chosen
        else:
            try:
                loc.fill(value)
            except Exception as e:  # un campo que no acepta el valor no frena el formulario: queda para el candidato
                if f.required:
                    plan.reasons.append(f"no pude completar '{f.clean_label}': {str(e).splitlines()[0][:120]}")
                    plan.missing.append(f)
                continue
        filled[f.clean_label] = value
    return filled


def submit_and_confirm(page, timeout_ms: int = 25000) -> str:
    """Devuelve sent | uncertain | captcha."""
    # En orden de especificidad: el botón propio de cada ATS antes que coincidencias genéricas de texto.
    btn = next((page.locator(s).first for s in SUBMIT_SELECTORS if page.locator(s).count()), None)
    if btn is None:
        return "uncertain"
    btn.click()
    waited = 0
    while waited < timeout_ms:
        page.wait_for_timeout(1000)
        waited += 1000
        if challenge_visible(page):
            return "captcha"
        url = page.url.lower()
        if any(k in url for k in ("confirmation", "thank", "success", "submitted")):
            return "sent"
        try:
            if CONFIRM_RE.search(page.inner_text("body")):
                return "sent"
        except Exception:
            pass
    return "uncertain"


class FormFiller:
    def __init__(self, cfg, profile: Profile):
        self.cfg = cfg
        self.profile = profile

    def _open(self, pw):
        """Devuelve (page, cerrar, es_chrome). Con Chrome, la pestaña puede sobrevivir a la corrida."""
        slow_mo = int(self.cfg.get("browser.slow_mo_ms", 150))
        url = ensure_chrome(self.cfg)
        if url:
            try:
                browser = pw.chromium.connect_over_cdp(url, slow_mo=slow_mo)
                ctx = browser.contexts[0] if browser.contexts else browser.new_context()
                page = ctx.new_page()
                return page, page.close, True
            except Exception as e:
                log.warning("no pude conectarme a Chrome (%s); uso el navegador de Playwright", str(e).splitlines()[0])
        launch = dict(user_data_dir=str(self.cfg.path("browser.profile_dir")), slow_mo=slow_mo)
        headless = bool(self.cfg.get("browser.headless", False))
        try:
            ctx = pw.chromium.launch_persistent_context(headless=headless, **launch)
        except Exception as e:
            if headless:
                raise
            # Sin escritorio disponible (p.ej. sesión no interactiva): se sigue sin ventana.
            log.warning("no se pudo abrir el navegador con ventana (%s); sigo sin ventana", str(e).splitlines()[0])
            ctx = pw.chromium.launch_persistent_context(headless=True, **launch)
        return ctx.new_page(), ctx.close, False

    def run(self, apply_url: str, cv_path: Path, answers: dict[str, str], shot_path: Path, *, submit: bool,
            answer_open: Optional[Callable[[str], Optional[str]]] = None, role_in_ar_scope: bool = False,
            job: Optional[dict] = None, keep_open: bool = False) -> FormOutcome:
        from playwright.sync_api import sync_playwright

        shot_path.parent.mkdir(parents=True, exist_ok=True)
        after = shot_path.with_name(shot_path.stem + "_after.png")
        with sync_playwright() as pw:
            page, close, is_chrome = self._open(pw)
            keep = False

            def handoff(out: FormOutcome, missing: list[FormField], captcha_on_submit=False, uncertain=False) -> FormOutcome:
                """Deja la pestaña abierta y marcada para que el candidato la termine (solo con Chrome)."""
                nonlocal keep
                if not is_chrome:
                    return out
                try:
                    mark_tab(page, job or {}, banner_items(out.reasons, captcha_on_submit, uncertain),
                             [f.idx[0] for f in missing])
                    # Para aprender lo que el candidato complete: qué puso el agente y una foto al tocar Enviar.
                    page.evaluate("p => sessionStorage.setItem('jh_prefilled', p)", json.dumps(out.fields))
                    page.evaluate(snapshot_install_js(snapshot_key((job or {}).get('id', '?'))))
                    out.tab_target = target_id(page)
                    keep = True
                except Exception as e:
                    log.warning("no pude dejar la pestaña preparada (%s)", str(e).splitlines()[0])
                return out

            try:
                page.goto(apply_url, wait_until="domcontentloaded", timeout=60000)
                try:
                    page.wait_for_selector("input[type=email], input[name*=email], input[type=file], textarea", timeout=30000)
                except Exception:
                    if challenge_visible(page):
                        page.screenshot(path=str(shot_path), full_page=True)
                        return handoff(FormOutcome("manual", ["CAPTCHA"], screenshot=str(shot_path)), [])
                    raise
                page.wait_for_timeout(2000)
                if challenge_visible(page):
                    page.screenshot(path=str(shot_path), full_page=True)
                    return handoff(FormOutcome("manual", ["CAPTCHA"], screenshot=str(shot_path)), [])
                fields = scan(page)
                plan = plan_fields(fields, self.profile, cv_path, answers, answer_open,
                                   bool(self.cfg.get("forms.leave_optional_sensitive_blank", False)), role_in_ar_scope)
                filled = apply_plan(page, plan)
                page.screenshot(path=str(shot_path), full_page=True)
                if plan.reasons:
                    return handoff(FormOutcome("manual", plan.reasons, filled, str(shot_path)), plan.missing)
                if not submit:
                    out = FormOutcome("shadow", [], filled, str(shot_path))
                    # keep_open: el candidato pidió el formulario cargado para enviarlo él (jobhunt queue fill).
                    return handoff(out, []) if keep_open else out
                result = submit_and_confirm(page)
                page.screenshot(path=str(after), full_page=True)
                if result == "captcha":
                    return handoff(FormOutcome("manual", ["CAPTCHA"], filled, str(after)), [], captcha_on_submit=True)
                if result == "uncertain":
                    return handoff(FormOutcome("uncertain", [], filled, str(after)), [], uncertain=True)
                return FormOutcome(result, [], filled, str(after))
            finally:
                if not keep:
                    try:
                        close()
                    except Exception:
                        pass
