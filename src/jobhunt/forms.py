"""Clasificación de preguntas de formulario: sensibles, estándar o abiertas."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from jobhunt.profile import Profile
from jobhunt.text import strip_accents

# Categorías sensibles: nunca se responden automáticamente (spec candidate-profile).
SENSITIVE_PATTERNS: dict[str, list[str]] = {
    "salary": [
        r"salary", r"compensation", r"pay (range|expectation)", r"desired pay", r"expected (pay|rate|ctc)",
        r"hourly rate", r"rate expectation", r"pretension", r"remuneraci", r"\bctc\b", r"how much .* (earn|paid)",
        r"commission", r"\bbonus(es)?\b(?! points?)", r"\bequity\b", r"\bote\b", r"on-target earnings", r"stock options?",
    ],
    "work_authorization": [
        r"authori[sz]ed to work", r"work authori[sz]ation", r"right to work", r"legally (eligible|able|permitted)",
        r"\bvisa\b", r"sponsor", r"citizen", r"green card", r"permanent resident", r"work permit",
        r"eligible to work", r"immigration",
    ],
    "legal": [
        r"\bcertify\b", r"\battest\b", r"i (hereby )?(acknowledge|agree|confirm|consent)", r"background check",
        r"criminal", r"convicted", r"felony", r"non-?compete", r"terms (and|&) conditions", r"privacy (policy|notice)",
        r"truthful|accurate and complete", r"drug (test|screen)", r"export control", r"itar", r"sanction",
    ],
    "demographics": [
        r"gender", r"\bsex\b", r"race", r"ethnic", r"hispanic", r"latin[oxa]", r"veteran", r"disabilit",
        r"pronoun", r"sexual orientation", r"transgender", r"\bage\b|date of birth|birthdate", r"marital",
        r"religio", r"voluntary self", r"eeo",
    ],
}

_COMPILED = {cat: [re.compile(p, re.I) for p in pats] for cat, pats in SENSITIVE_PATTERNS.items()}


def sensitive_category(label: str) -> Optional[str]:
    text = strip_accents(label or "")
    for cat, pats in _COMPILED.items():
        if any(p.search(text) for p in pats):
            return cat
    return None


# Preguntas estándar -> clave de respuesta.
STANDARD_RULES: list[tuple[str, str]] = [
    (r"^(preferred )?first name|^given name|^nombre$", "first_name"),
    (r"^last name|^family name|^surname|^apellido", "last_name"),
    (r"^(full |legal |your )?name$|^nombre completo", "name"),
    (r"^(your )?e-?mail( address)?$|^correo", "email"),
    (r"^(your )?(phone|mobile|tel[eé]fono)( number)?$", "phone"),
    (r"^linkedin( profile| url)?|linkedin profile url", "linkedin"),
    (r"^github", "github"),
    (r"^(portfolio|personal (web)?site|website|other website|portfolio url)\b", "portfolio"),
    (r"^(which |what )?time ?zone|huso horario", "timezone"),
    (r"^(country|country of (residence|employment)|pa[ií]s)$|^(in )?(which|what) country (do|will) you (currently )?(reside|live|be based)|^country (of|where you) (reside|live|residence)", "country"),
    (r"^(street |home |mailing |postal )?address( line 1)?$|^domicilio|^direcci[oó]n$", "address"),
    (r"^(city|ciudad|town)$", "city"),
    (r"^(state|province|provincia|state ?/ ?province|region)$", "province"),
    (r"^(zip|postal)( ?code)?$|^zip ?/ ?postal code$|^c[oó]digo postal$", "postal_code"),
    (r"^(current |your )?(work )?(location|city|ciudad)( \(city\))?$|^where are you (currently )?(based|located)|^where (will|do) you (be )?(based|located|live|work from)", "location"),
    (r"^how did you (first )?(hear|find|learn)|^where did you (hear|find)|^referral source$", "how_did_you_hear"),
    (r"(college|university|school).*(attend|study|studied)|^education$|^(highest )?degree", "education"),
    (r"^(current|most recent|current or most recent) (company|employer)", "current_company"),
    (r"^(current|most recent) (title|role|position)|^what (is|was) your (current |most recent )?(job )?title", "current_title"),
    (r"notice period|start date|when can you start|availability to start|earliest start", "availability"),
    (r"english", "english_level"),
    (r"spanish|espa[nñ]ol", "spanish_level"),
    # Solo la experiencia total: "years of experience with Python/LangChain" no se responde con el total.
    (r"^(how many )?(total )?years of (total |professional |relevant |work |industry )?(work )?experience"
     r"( do you have)?( in total| overall)?\s*\??$", "years_experience"),
    (r"(open to|comfortable with|able to work) (remote|us (business )?hours|est|pst|overlap)", "hours_overlap"),
    (r"willing to travel|travel requirement", "travel"),
    (r"relocat", "relocation"),
    (r"pronunciation", "name_pronunciation"),
]
_STD_COMPILED = [(re.compile(p, re.I), key) for p, key in STANDARD_RULES]


_LABEL_PREFIX = re.compile(
    r"^(please\s+)?((provide|enter|share|add|paste|include|list|select|choose|state|specify)\s+)?((a|the)\s+)?"
    r"((link|url)\s+(to|for|of)\s+)?((what|which)\s+is\s+)?(your\s+)?", re.I
)


def standard_key(label: str) -> Optional[str]:
    text = strip_accents(label or "").strip()
    text = _LABEL_PREFIX.sub("", text).strip() or text  # "Link to your Github profile" -> "Github profile"
    for pat, key in _STD_COMPILED:
        if pat.search(text):
            return key
    return None


# ---------------------------------------------------------------- autorización de trabajo

# Países que, nombrados en la pregunta, impiden usar la respuesta fija (cualquiera distinto de Argentina).
_COUNTRIES_CI = re.compile(
    r"\b(united\s+states|united\s+kingdom|canada|mexico|brazil|brasil|colombia|chile|peru|uruguay|paraguay|bolivia|"
    r"ecuador|venezuela|costa\s+rica|panama|spain|portugal|germany|france|italy|netherlands|ireland|poland|sweden|"
    r"switzerland|israel|india|singapore|australia|japan|korea|china|united\s+arab\s+emirates|uae|saudi\s+arabia|"
    r"england|scotland|europe(an\s+union)?|north\s+america|(?<!latin\s)(?<!south\s)america(?!s))\b",
    re.I,
)
_COUNTRIES_CS = re.compile(r"\b(US|USA|U\.S\.A?\.?|UK|U\.K\.|EU|EEA)\b")
_OTHER_FIELD_REF = re.compile(r"selected\s+above|indicated\s+above|chosen\s+above|you\s+selected", re.I)


def named_country(label: str) -> Optional[str]:
    """País (distinto de Argentina) nombrado en la pregunta, o referencia a otro campo que lo elige."""
    text = strip_accents(label or "")
    m = _COUNTRIES_CI.search(text) or _COUNTRIES_CS.search(text)
    if m:
        return m.group(0)
    if _OTHER_FIELD_REF.search(text):
        return "país elegido en otro campo"
    return None


def main_question(label: str) -> str:
    """La pregunta principal: sin aclaraciones entre paréntesis ni oraciones posteriores."""
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", strip_accents(label or ""))
    t = re.split(r"\?|\n|\.\s", t, maxsplit=1)[0]
    return re.sub(r"\s+", " ", t).strip()


def work_auth_kind(label: str) -> str:
    t = main_question(label).lower()
    if "sponsor" in t:
        return "requires_sponsorship"
    if re.search(r"status|describes|type of (work )?authori|citizenship|immigration", t):
        return "status"
    return "authorized_in_role_country"


@dataclass
class FieldDecision:
    kind: str                 # sensitive | standard | open | unknown
    category: Optional[str] = None
    answer: Optional[str] = None


def standard_answer(profile: Profile, key: str) -> Optional[str]:
    direct = {
        "first_name": profile.first_name,
        "last_name": profile.last_name,
        "name": profile.name,
        "email": profile.email,
        "phone": profile.phone,
        "linkedin": profile.links.linkedin,
        "github": profile.links.github,
        "portfolio": profile.links.portfolio[0] if profile.links.portfolio else "",
        "timezone": profile.timezone,
        "location": profile.location,
        "country": profile.country,
        "education": profile.education[0].split(" — ")[0] if profile.education else "",
        "current_company": profile.experience[0].company,
        "current_title": profile.experience[0].title,
    }
    val = profile.standard_answers.get(key) or direct.get(key)
    return val or None


PREVIOUSLY_WORKED = re.compile(r"(previously|ever|have you)\s+(worked|been employed)\s+(for|at|by|with)\s+(.+?)\??$", re.I)


def previously_worked_answer(profile: Profile, label: str) -> Optional[str]:
    """'¿Trabajaste antes en X?' se responde con el historial del perfil (hecho verificable)."""
    m = PREVIOUSLY_WORKED.search(strip_accents(label or ""))
    if not m:
        return None
    from jobhunt.text import norm_company

    asked = [norm_company(x) for x in re.split(r"\bor\b|,|/|\(|\)|formerly", m.group(4), flags=re.I) if x.strip()]
    mine = {norm_company(e.company.split("(")[0]) for e in profile.experience} | {norm_company(e.company) for e in profile.experience}
    for formerly in re.findall(r"formerly ([\w .&-]+)", " ".join(e.company for e in profile.experience), re.I):
        mine.add(norm_company(formerly))
    return "Yes" if any(a and a in mine for a in asked) else "No"


def decide_field(profile: Profile, label: str, is_open_text: bool = False, role_in_ar_scope: bool = False) -> FieldDecision:
    cat = sensitive_category(label)
    if cat == "work_authorization":
        # Respuesta fija solo con: rol en el ámbito de Argentina + pregunta sin otro país + valor cargado.
        kind = work_auth_kind(label)
        value = getattr(profile.work_authorization, kind, "")
        if role_in_ar_scope and value and not named_country(label):
            return FieldDecision(kind="standard", category=f"work_authorization:{kind}", answer=value)
        return FieldDecision(kind="sensitive", category=cat)
    if cat:
        return FieldDecision(kind="sensitive", category=cat)
    prev = previously_worked_answer(profile, label)
    if prev:
        return FieldDecision(kind="standard", category="previously_worked", answer=prev)
    key = standard_key(label)
    if key:
        ans = standard_answer(profile, key)
        if ans:
            return FieldDecision(kind="standard", category=key, answer=ans)
        return FieldDecision(kind="unknown", category=key)
    if is_open_text:
        return FieldDecision(kind="open")
    return FieldDecision(kind="unknown")
