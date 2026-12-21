"""Filtros duros por reglas: rol, seniority, elegibilidad geográfica y título (design D4)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from jobhunt.text import strip_accents

# Cuatro familias de títulos (spec job-qualification): A preventa, B posventa y entrega, C constructor de IA,
# D automatización e integraciones. Se buscan sobre el título sin acentos.
TARGET_ROLE = re.compile(
    # A. Preventa
    r"solutions?\s+engineer|sales\s+engineer|solutions?\s+architect|solutions?\s+consultant|customer\s+engineer|"
    r"pre[\s-]?sales|technical\s+(solutions|sales)|field\s+engineer|demo\s+engineer|"
    # B. Posventa: quien arma la solución del lado del cliente
    r"(customer|client)\s+(success\s+)?architect|"
    # C. Constructor de IA
    r"forward[\s-]+deployed|\bfde\b|deployed\s+(ai\s+)?engineer|applied\s+ai\s+engineer|ai\s+deployment|"
    r"deployment\s+(engineer|strategist|lead)|agent\s+(engineer|deployment)|"
    # En español: "Ingeniero/a de Soluciones", "Arquitecto de Soluciones", "Preventa", "Ingeniero de Ventas".
    r"(ingenier|arquitect|consultor|especialista)[oa]?s?(/a)?\s+(de\s+|en\s+)?(soluciones|preventa)|\bpre[\s-]?venta\b|"
    r"ingenier[oa]s?(/a)?\s+de\s+ventas",
    re.I,
)
ADJACENT_ROLE = re.compile(
    # A. Preventa
    r"value\s+(engineer|consultant)|solutions?\s+(lead|manager|director|specialist)|"
    r"head\s+of\s+(solutions|customer\s+engineering|deployment)|"
    # B. Posventa y entrega
    r"implementation\s+(engineer|consultant|manager|lead|specialist|analyst|architect)|professional\s+services|"
    r"technical\s+account\s+manager|customer\s+success\s+engineer|technical\s+success|technical\s+consultant|"
    r"(technical|customer|client)\s+onboarding|onboarding\s+(engineer|manager|specialist|consultant)|"
    r"(technical|solutions?|client|customer|service|ai)\s+delivery\s+(manager|lead|engineer|consultant)|"
    r"delivery\s+(engineer|consultant)|engagement\s+manager|partner\s+engineer|"
    r"developer\s+(advocate|relations)|devrel|"
    # C. Constructor de IA
    r"ai\s+(engineer|specialist|consultant|strategist|architect|enablement|adoption|transformation|implementation|"
    r"automation|agents?|product\s+engineer|lead)|"
    r"(llm|genai|gen\s+ai|generative\s+ai|agentic|agents?)\s+(engineer|architect|developer|consultant|specialist|lead)|"
    r"agent\s+(architect|developer|builder)|prompt\s+engineer|conversational\s+ai|gtm\s+(engineer|ai)|"
    # D. Automatización e integraciones
    r"automation\s+(engineer|architect|consultant|specialist|developer|lead|analyst)|intelligent\s+automation|"
    r"hyperautomation|\brpa\b|integrations?\s+(engineer|architect|consultant|specialist|developer)|technical\s+integration|"
    r"workflow\s+(automation|implementation)|"
    # En español
    r"(ingenier|especialista|consultor|analista|arquitect|lider|gerente|jefe|responsable)[oa]?s?(/a)?\s+(de\s+|en\s+)"
    r"(implementacion(es)?|integracion(es)?|automatizacion|rpa|servicios\s+profesionales)|"
    r"servicios\s+profesionales|\bimplementador[a]?\b|hiperautomatizacion|automatizacion\s+(de\s+procesos|inteligente)|"
    r"ingenier[oa]s?(/a)?\s+(de\s+|en\s+)?(ia|llm|inteligencia\s+artificial)\b|"
    r"(especialista|arquitect[oa]|lider|consultor[a]?)\s+(de\s+|en\s+)?(adopcion\s+de\s+)?(ia|inteligencia\s+artificial)\b|"
    r"consultor[a]?(/a)?\s+(tecnic[oa]|de\s+ia)",
    re.I,
)
# "QA Automation Engineer", "Test Automation": automatización de pruebas, no de procesos de negocio.
TEST_AUTOMATION = re.compile(r"\b(qa|quality|test(ing|er)?|sdet)\b", re.I)
# Portugués (el candidato no lo habla). Marcas que no existen en español ni en inglés; se miran sobre el título con
# sus acentos. "São Paulo" es un lugar, no una marca de idioma.
PT_TITLE = re.compile(
    r"[çãõ]|\b(engenheir[oa]s?|arquitet[oa]s?|desenvolvedor(a|es)?|vendas|s[êe]nior\s*(e|/|ou)\s*pleno|pleno\s*(e|/|ou)\s*s[êe]nior|sênior|júnior|"
    r"est[áa]gio|gerente\s+de\s+contas|coordenador[a]?|especialista\s+em|analista\s+de\s+neg[óo]cios)\b",
    re.I,
)
_PT_PLACE = re.compile(r"s[ãa]o\s+paulo|florian[óo]polis|bras[íi]lia|maranh[ãa]o|cura[çc]ao", re.I)
PT_NAMED = re.compile(r"\b(portugu[eéê]se?|portuguese)\b", re.I)
_OTHER_LANGUAGE_OK = re.compile(r"\b(spanish|espa[nñ]ol|espanhol|english|ingl[eéê]s)\s*(or|o|ou|/)\s|(\bor\b|\bo\b|\bou\b|/)\s*(spanish|espa[nñ]ol|espanhol)", re.I)
PT_REQUIRED = re.compile(
    r"(fluent|fluency|advanced|native|proficien\w+|professional|business[\s-]level|bilingual|c1|c2)\s+(\w+\s+){0,3}portuguese|"
    r"portuguese\s*[:(\-–]?\s*(\w+\s+){0,2}(fluent|fluency|native|advanced|proficien\w+|required|is\s+required|mandatory|c1|c2)|"
    r"portugu[eé]s\s+(avanzado|fluido|nativo|excluyente|requerido|obligatorio)|"
    r"portugu[eê]s\s+(fluente|avan[cç]ado|nativo|obrigat[óo]rio)",
    re.I,
)
_PT_OPTIONAL = re.compile(r"nice[\s-]to[\s-]have|\bplus\b|bonus|preferred|desirable|deseable|valorable|advantage|diferencial|desej[áa]vel", re.I)
_PT_WORDS = re.compile(r"\b(voc[êe]|n[ãa]o|experi[êe]ncia|conhecimento|desenvolvimento|solu[çc][õo]es|requisitos|benef[íi]cios|vaga|atua[çc][ãa]o|equipe)\b", re.I)


def portuguese_reason(title: str, description: str = "") -> str:
    """Motivo si el aviso está en portugués o lo exige; "" si no."""
    t = _PT_PLACE.sub(" ", title or "")
    if PT_TITLE.search(t):
        return "título en portugués"
    if PT_NAMED.search(t) and not _OTHER_LANGUAGE_OK.search(t):
        return "el título pide portugués"
    d = (description or "")[:20000]
    for m in PT_REQUIRED.finditer(d):
        # La misma línea del aviso: "Nice to have: Salesforce, Terraform, Portuguese fluency".
        line_start = d.rfind("\n", 0, m.start()) + 1
        window = d[max(line_start, m.start() - 250): m.end() + 80]
        if not _PT_OPTIONAL.search(window) and not _OTHER_LANGUAGE_OK.search(window):
            return "la descripción exige portugués"
    if len({w.lower() for w in _PT_WORDS.findall(d[:6000])}) >= 5 and len(re.findall(r"[çãõ]", d[:6000])) >= 8:
        return "aviso escrito en portugués"
    return ""


JUNIOR = re.compile(r"\b(junior|jr\.?|intern(ship)?|trainee|entry[\s-]level|graduate|new\s+grad|associate|apprentice|working\s+student|practicante|pasante|becari[oa])\b|\b(engineer|architect)\s+i\b", re.I)
NON_TARGET_FUNCTION = re.compile(r"\b(account\s+executive|sdr|bdr|recruit\w*|talent\s+acquisition|accountant|counsel|paralegal|designer|nurse|driver)\b", re.I)

# Elegibilidad geográfica. Solo se mira la ubicación (y la cabecera de HN), nunca palabras sueltas de la
# descripción: "global company" o "international customers" no dicen nada de dónde se puede vivir.
# Nombra Argentina/LATAM: elegible.
LATAM_GEO = re.compile(
    r"\b(latam|latin\s+america|south\s+america|argentina|buenos\s+aires)\b|utc\s*-\s*3|gmt\s*-\s*3|\bart\b", re.I)
# Todo el mundo: elegible, salvo que la misma ubicación nombre EE. UU./Canadá ("Anywhere, US", "Global (USA)").
WORLD_GEO = re.compile(r"\b(anywhere|worldwide|global(ly)?|work\s+from\s+anywhere|any\s+location|international)\b", re.I)
# "Americas"/"AMER" muchas veces es solo EE. UU. y Canadá: lo decide el LLM leyendo el aviso.
AMERICAS_GEO = re.compile(r"\b(americas|amer)\b", re.I)
NAMES_US_CA = re.compile(r"\b(united\s+states|canada|north\s+america)\b", re.I)
NAMES_US_CS = re.compile(r"\b(US|USA|U\.S\.A?\.?)(?![\w.])")
# Países LATAM cercanos: un aviso restringido a ellos puede o no aceptar Argentina -> lo decide el LLM.
NEAR_LATAM = re.compile(r"\b(mexico|m[eé]xico|brazil|brasil|s[aã]o\s+paulo|colombia|bogot[aá]|chile|santiago|peru|lima|uruguay|montevideo|costa\s+rica)\b", re.I)
# Provincias y ciudades argentinas que no son Buenos Aires: ahí solo sirve un puesto remoto. Solo se miran cuando la
# ubicación nombra Argentina ("Córdoba", "Santa Fe" o "San Juan" también son ciudades de otros países).
AR_INTERIOR = re.compile(
    r"\b(cordoba|rosario|santa\s+fe|mendoza|tucuman|salta|jujuy|neuquen|rio\s+negro|bariloche|chubut|santa\s+cruz|"
    r"tierra\s+del\s+fuego|ushuaia|la\s+pampa|san\s+luis|san\s+juan|la\s+rioja|catamarca|santiago\s+del\s+estero|chaco|"
    r"resistencia|formosa|corrientes|misiones|posadas|entre\s+rios|parana|rio\s+cuarto|villa\s+maria)\b", re.I)
BUENOS_AIRES = re.compile(r"\b(buenos\s+aires|caba|capital\s+federal|amba|gba)\b", re.I)
ONSITE_WORDS = re.compile(r"\b(hybrid|hibrid[oa]|on[\s-]?site|presencial|in[\s-]office|in[\s-]person)\b", re.I)
REMOTE_WORDS = re.compile(r"\b(remote|remot[oa]|teletrabajo|home\s*office|work\s+from\s+home|desde\s+casa)\b", re.I)
_NON_PLACE = re.compile(
    r"remote([\s-]friendly|[\s-]first)?|hybrid|on[\s-]?site|in[\s-]office|travel[\s-]required|flexible|full[\s-]?time|"
    r"part[\s-]?time|contract|\bor\b|\band\b|\bwith\b|\bsome\b|\bmostly\b|\bin\s+person\b|https?://\S+|[|/;,()\-–]",
    re.I,
)


# Un país o ciudad fuera de LATAM en el TÍTULO ("Solutions Architect - Sweden", "Technical CX, Japan",
# "Principal Engineer | Sweden | Remote"): el puesto es para ese lugar aunque el portal diga "Anywhere".
TITLE_PLACE = re.compile(
    r"\b(united\s+states|canada|united\s+kingdom|england|london|ireland|dublin|germany|berlin|munich|france|paris|"
    r"spain|madrid|barcelona|portugal|lisbon|italy|milan|netherlands|amsterdam|belgium|switzerland|zurich|sweden|"
    r"stockholm|norway|denmark|finland|nordics|poland|warsaw|czechia|czech\s+republic|romania|ukraine|turkey|israel|"
    r"tel\s+aviv|india|bangalore|bengaluru|hyderabad|singapore|japan|tokyo|korea|seoul|china|australia|sydney|"
    r"melbourne|new\s+zealand|philippines|dach|emea|apac|europe|san\s+francisco|new\s+york|nyc|seattle|austin|"
    r"boston|chicago|toronto|vancouver)\b",
    re.I,
)
TITLE_PLACE_CS = re.compile(r"\b(US|USA|UK|EU)\b")


def title_place(title: str) -> str:
    """El lugar fuera de LATAM que nombra el título, o "" si no nombra ninguno (o también abre a LATAM/todo el mundo)."""
    t = strip_accents(title or "")
    if LATAM_GEO.search(t) or WORLD_GEO.search(t) or AMERICAS_GEO.search(t):
        return ""
    m = TITLE_PLACE.search(t) or (None if t.isupper() else TITLE_PLACE_CS.search(t))
    return m.group(0) if m else ""


def location_places(location: str) -> str:
    """Lo que queda de la ubicación al quitar palabras de modalidad: si queda algo, es un lugar concreto."""
    rest = _NON_PLACE.sub(" ", strip_accents(location or ""))
    return re.sub(r"\s+", " ", rest).strip()
NEGATIVE_GEO_LOCATION = re.compile(
    r"\b(us|usa|u\.s\.?|united\s+states|canada|uk|united\s+kingdom|eu|europe|emea|apac|india|germany|france|"
    r"australia|singapore|japan|israel|ireland|netherlands|spain|poland)\s*(only|-?\s*based)?\b",
    re.I,
)
NEGATIVE_GEO_TEXT = re.compile(
    r"(us|usa|u\.s\.|united\s+states)[\s-]+only|only\s+(open\s+to|hiring\s+in|accepting)\s+(candidates\s+)?(in|from)\s+the\s+(us|u\.s\.|united\s+states)|"
    r"must\s+(be\s+)?(located|based|reside|live)\s+in\s+the\s+(us|u\.s\.|united\s+states|uk|eu)|"
    r"authori[sz]ed\s+to\s+work\s+in\s+the\s+(us|u\.s\.|united\s+states)|"
    r"(us|u\.s\.)\s+citizen(ship)?\s+(is\s+)?required|requires?\s+(us|u\.s\.)\s+citizenship|"
    r"(active\s+)?security\s+clearance|\bclearable\b|remote\s*[\(\-–,]\s*(us|usa|u\.s\.|united\s+states|canada|uk|europe|eu|emea|eea)\b|"
    r"remote\s+(us|usa|u\.s\.|united\s+states|canada|uk|europe|eu|emea|eea)\b|"
    r"\b(us|u\.s\.)\s+citizens?\s*(only|,|;)|us\s+citizen/visa\s+only",
    re.I,
)
# Líneas de ubicación copiadas del ATS dentro de la descripción ("Illinois, USA, Remote", "United States - Remote",
# "Remote, California, United States").
US_LOCATION_LINE = re.compile(
    r"\b(usa|united\s+states(\s+of\s+america)?)\s*(,|-|–|—|\(|\|)\s*remote\b|"
    r"\bremote\s*,\s*[a-z]+(\s[a-z]+)?\s*,\s*(usa|united\s+states)\b", re.I)
LATAM_MENTION = re.compile(r"\b(argentina|buenos\s+aires|latam|latin\s+america|south\s+america)\b", re.I)
DEGREE = re.compile(
    r"(bachelor'?s|bs/ba|b\.s\.|ba/bs|4[\s-]year|four[\s-]year|undergraduate)\s+(degree|in)|degree\s+(in|from)\s+(computer|engineering|a\s+related)|"
    r"(degree|bachelor'?s)\s+(is\s+)?required",
    re.I,
)
DEGREE_EQUIV = re.compile(r"or\s+(equivalent|comparable)\s+(practical\s+|professional\s+|work\s+)?(experience|combination)|equivalent\s+experience", re.I)


@dataclass
class RuleResult:
    decision: str                       # discard | pass | ambiguous
    reason: str = ""
    eligibility: str = ""               # eligible | not_eligible | ambiguous
    role_kind: str = ""                 # target | adjacent | other
    flags: list[str] = field(default_factory=list)


def role_check(title: str) -> tuple[Optional[str], str]:
    t = strip_accents(title or "")
    if JUNIOR.search(t):
        return None, "seniority"
    if NON_TARGET_FUNCTION.search(t):
        return None, "rol"
    if TARGET_ROLE.search(t):
        return "target", ""
    m = ADJACENT_ROLE.search(t)
    if m and not ("automation" in m.group(0).lower() and TEST_AUTOMATION.search(t)):
        return "adjacent", ""
    # Un título que no está en las listas no se descarta: si la ubicación sirve, decide la nota (los títulos
    # cambian mucho de empresa a empresa: "AI Enablement Lead", "GTM AI Systems", "Customer Architect").
    return "other", ""


def _list_has_argentina(values) -> bool:
    return any(re.search(r"argentina|latam|latin america|south america|americas|anywhere|worldwide", str(v), re.I) for v in values or [])


# Fuentes cuyo "no es remoto" es un dato del aviso. En Greenhouse, Lever y los buscadores solo significa que la
# ubicación no dice "remote": no alcanza para descartar.
RELIABLE_REMOTE_FLAG = ("ashby", "indeed")


def interior_onsite(location: str, title: str, remote: Optional[bool], source: str = "") -> Optional[tuple[str, str]]:
    """Presencial o híbrido solo en Buenos Aires (spec job-qualification). Para una ubicación en otra provincia
    argentina: descarta si hay señal de presencial o híbrido, ambiguo si no hay dato de modalidad, None si es remoto
    (o si la ubicación no es de otra provincia)."""
    loc = strip_accents(location or "")
    if not re.search(r"argentina", loc, re.I) or not AR_INTERIOR.search(loc) or BUENOS_AIRES.search(loc):
        return None
    text = loc + " " + strip_accents(title or "")
    if ONSITE_WORDS.search(text):
        return "not_eligible", f"presencial o híbrido fuera de Buenos Aires ({location})"
    if remote is True or REMOTE_WORDS.search(text):
        return None
    if remote is False and source in RELIABLE_REMOTE_FLAG:
        return "not_eligible", f"presencial o híbrido fuera de Buenos Aires ({location})"
    return "ambiguous", f"otra provincia sin dato de modalidad ({location})"


def geo_check(location: str, remote: Optional[bool], description: str, extra: dict, source: str,
              title: str = "") -> tuple[str, str]:
    loc = strip_accents(location or "")
    desc = strip_accents(description or "")[:20000]
    header = extra.get("header", "") if source == "hn" else ""

    # Datos estructurados primero.
    locs = extra.get("location_restrictions")
    if locs is not None and source == "himalayas":
        tzs = extra.get("timezone_restrictions") or []
        if locs and not _list_has_argentina(locs):
            return "not_eligible", "restringido a " + ", ".join(locs[:5])
        if tzs and not any(abs(float(t) - (-3)) < 0.01 for t in tzs):
            return "not_eligible", "zona horaria incompatible"
        return "eligible", "Argentina/anywhere según Himalayas"
    if source == "getonbrd":
        countries = extra.get("countries") or []
        if remote and (not countries or _list_has_argentina(countries) or extra.get("remote_modality") == "fully_remote"):
            return "eligible", "remoto LATAM (Get on Board)"
    if extra.get("visa") and "us citizen" in str(extra.get("visa")).lower():
        return "not_eligible", "solo ciudadanos/visa de EE. UU."

    if NEGATIVE_GEO_TEXT.search(loc + " " + header) or NEGATIVE_GEO_TEXT.search(desc):
        return "not_eligible", "restringido a otro país"
    if US_LOCATION_LINE.search(desc) and not LATAM_MENTION.search(loc + " " + desc):
        return "not_eligible", "restringido a Estados Unidos (según la descripción)"
    if source == "weworkremotely" and re.fullmatch(r"\s*anywhere in the world\s*", loc, re.I):
        # WWR pone "Anywhere in the World" por defecto, también en avisos que son solo para EE. UU. o Europa.
        # La fuente ya no se lee (cobra por postular), pero sus avisos viejos siguen en la base y se vuelven a mirar.
        if LATAM_MENTION.search(desc):
            return "eligible", "la descripción menciona Argentina/LATAM"
        return "ambiguous", "WWR dice 'Anywhere in the World' (no es confiable)"
    head = loc + " " + header
    interior = interior_onsite(location, title, remote, source)
    if interior:
        return interior
    if LATAM_GEO.search(head):
        return "eligible", "la ubicación incluye Argentina/LATAM"
    if WORLD_GEO.search(head) or AMERICAS_GEO.search(head):
        if NAMES_US_CA.search(head) or NAMES_US_CS.search(head):
            return "ambiguous", f"dice global/Américas pero nombra EE. UU./Canadá ({location})"
        if not WORLD_GEO.search(head):
            return "ambiguous", f"'Americas/AMER' puede ser solo EE. UU./Canadá ({location})"
        return "eligible", "ubicación abierta a todo el mundo"
    places = location_places(loc)
    is_remote = remote is True or bool(re.search(r"remote", loc + " " + header, re.I))
    if places:
        # La ubicación nombra lugares concretos y ninguno es LATAM/global.
        if NEAR_LATAM.search(places) and (is_remote or source in ("ashby", "greenhouse", "lever")):
            return "ambiguous", f"restringido a país LATAM cercano ({location})"
        return "not_eligible", f"restringido a {location}"
    if remote is False and not is_remote:
        return "not_eligible", "presencial/híbrido"
    if is_remote:
        # Antes una palabra suelta de la descripción ("global", "international") lo daba por elegible sin
        # preguntarle al LLM: así pasaban avisos solo para EE. UU./Canadá.
        return "ambiguous", "remoto sin detalle de países"
    return "not_eligible", "sin indicio de remoto"


AR_SCOPE = re.compile(
    r"\b(argentina|buenos\s+aires|latam|latin\s+america|south\s+america|americas|amer|anywhere|worldwide|global(ly)?|"
    r"work\s+from\s+anywhere|any\s+location)\b",
    re.I,
)


def role_in_argentina_scope(location: str, extra: dict, source: str) -> bool:
    """El rol está en Argentina, en una región que la incluye, o en cualquier lugar (spec candidate-profile)."""
    if source == "himalayas" and extra.get("location_restrictions") is not None:
        locs = extra.get("location_restrictions") or []
        return not locs or any(re.search(r"argentina", str(l), re.I) for l in locs)
    if source == "getonbrd":
        countries = extra.get("countries") or []
        if not countries or any(re.search(r"argentina", str(c), re.I) for c in countries):
            return True
    loc = strip_accents(location or "")
    if AR_SCOPE.search(loc):
        return True
    return not location_places(loc)  # remoto sin ningún país concreto


def requires_degree(description: str) -> bool:
    d = description or ""
    for m in DEGREE.finditer(d):
        window = d[m.start(): m.end() + 160]
        if not DEGREE_EQUIV.search(window):
            return True
    return False


def apply_rules(title: str, location: str, remote: Optional[bool], description: str, extra: dict, source: str) -> RuleResult:
    kind, why = role_check(title)
    if kind is None:
        # HN mezcla varios roles en un post: si el título no dice nada, mirar la cabecera/descripción.
        if source == "hn" and why == "rol" and TARGET_ROLE.search((extra.get("header") or "") + " " + (description or "")[:1500]):
            kind = "target"
        else:
            return RuleResult(decision="discard", reason=why)
    pt = portuguese_reason(title, description)
    if pt:
        return RuleResult(decision="discard", reason=f"idioma: portugués ({pt})", role_kind=kind)
    flags = {"adjacent": ["rol adyacente"], "other": ["título fuera de la lista"]}.get(kind, [])
    if requires_degree(description):
        flags.append("requiere título")
    place = title_place(title)
    if place:
        return RuleResult(decision="discard", reason=f"no elegible: ubicación (el título nombra {place})",
                          eligibility="not_eligible", role_kind=kind, flags=flags)
    geo, geo_reason = geo_check(location, remote, description, extra, source, title=title)
    if geo == "not_eligible":
        return RuleResult(decision="discard", reason=f"no elegible: ubicación ({geo_reason})", eligibility=geo, role_kind=kind, flags=flags)
    decision = "pass" if geo == "eligible" else "ambiguous"
    return RuleResult(decision=decision, reason=geo_reason, eligibility=geo, role_kind=kind, flags=flags)
