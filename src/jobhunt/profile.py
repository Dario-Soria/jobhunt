"""Perfil del candidato: única fuente de hechos (spec candidate-profile)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator


class ProfileError(Exception):
    pass


# "I" como palabra suelta (I, I'm, I've...), sin confundirla con "I/O". Los logros se copian textuales al CV, que va
# sin primera persona (change cv-una-pagina, design D6): se frena acá, en el origen.
_FIRST_PERSON = re.compile(r"(?<![\w/])I(?:'(?:m|ve|d|ll))?(?![\w/'])")


class Fact(BaseModel):
    text: str
    tags: list[str] = Field(default_factory=list)

    @field_validator("text")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("texto vacío")
        if _FIRST_PERSON.search(v):
            raise ValueError(f"logro en primera persona, reescribilo sin 'I': {v.strip()[:80]}")
        return v.strip()


class Experience(BaseModel):
    company: str
    title: str
    start: str
    end: str = "Present"
    location: str = ""
    url: str = ""  # sitio de la empresa o del producto; el CV lo muestra al lado del nombre
    bullets: list[Fact] = Field(default_factory=list)


class Project(BaseModel):
    name: str
    url: str = ""
    role: str = ""
    start: str = ""
    end: str = "Present"
    stack: list[str] = Field(default_factory=list)
    bullets: list[Fact] = Field(default_factory=list)


class Links(BaseModel):
    linkedin: str
    github: str = ""
    show_github: bool = True  # si es False, el CV no muestra el link a GitHub
    portfolio: list[str] = Field(default_factory=list)


class Language(BaseModel):
    language: str
    level: str


class Certification(BaseModel):
    """Certificación con el emisor aparte: el CV la muestra como "Nombre (Emisor)", nunca con la empresa adelante."""

    name: str
    issuer: str = ""

    @model_validator(mode="before")
    @classmethod
    def _from_text(cls, v):
        return {"name": v} if isinstance(v, str) else v

    @field_validator("name")
    @classmethod
    def _name_only(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("nombre vacío")
        if re.search(r"\s[—–-]\s", v):
            raise ValueError(f"poné el emisor en 'issuer', no dentro del nombre: {v}")
        return v

    @property
    def label(self) -> str:
        return f"{self.name} ({self.issuer.strip()})" if self.issuer.strip() else self.name


def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


class Preferences(BaseModel):
    roles: list[str] = Field(default_factory=list)
    modality: str = "remote"
    employment: list[str] = Field(default_factory=lambda: ["full-time"])
    availability: str = ""


class WorkAuthorization(BaseModel):
    """Respuestas fijas del candidato (spec candidate-profile). Solo se usan con el rol en el ámbito de Argentina."""

    authorized_in_role_country: str = ""   # "¿Estás autorizado a trabajar en el país del rol?"
    requires_sponsorship: str = ""         # "¿Necesitás sponsorship de visa?"
    status: str = ""                       # "¿Cuál es tu estado de autorización de trabajo?"


class Profile(BaseModel):
    name: str
    first_name: str
    last_name: str
    headline: str
    email: str
    phone: str = ""
    location: str
    country: str
    timezone: str
    summary: str
    links: Links
    languages: list[Language]
    # skills y stack son lo ÚNICO que puede aparecer en la sección Skills del CV: tecnologías, herramientas, lenguajes,
    # plataformas y dominios técnicos. Los procesos y formas de trabajo van en `practices`: cuentan como hechos (juez,
    # formularios, emails) pero nunca se listan como habilidad; en el CV se ven en los logros.
    skills: list[str] = Field(default_factory=list)
    stack: list[str] = Field(default_factory=list)
    # Grupos de la sección Skills ("Video generation", "Backend"...): el CV muestra una línea por grupo, para que quien
    # lee encuentre de un vistazo modelos, frameworks y nube. Sus elementos también son habilidades permitidas.
    skill_groups: dict[str, list[str]] = Field(default_factory=dict)
    practices: list[str] = Field(default_factory=list)
    experience: list[Experience]
    projects: list[Project] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)
    preferences: Preferences = Field(default_factory=Preferences)
    standard_answers: dict[str, str] = Field(default_factory=dict)
    # Respuestas que el candidato cargó a mano en formularios (data/learned_answers.yaml, no va en profile.yaml).
    learned_answers: list[dict] = Field(default_factory=list)
    work_authorization: WorkAuthorization = Field(default_factory=WorkAuthorization)
    photo_path: Optional[str] = None

    @field_validator("name", "first_name", "last_name", "headline", "email", "location", "country", "timezone", "summary")
    @classmethod
    def _required_text(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("obligatorio")
        return v.strip()

    @field_validator("experience")
    @classmethod
    def _has_experience(cls, v: list[Experience]) -> list[Experience]:
        if not v:
            raise ValueError("se necesita al menos una experiencia")
        return v

    @model_validator(mode="after")
    def _skills_are_not_companies(self) -> "Profile":
        employers = {norm_name(e.company): e.company for e in self.experience}
        employers.update({norm_name(re.sub(r"\s*\(.*?\)", "", e.company)): e.company for e in self.experience})
        issuers = {norm_name(c.issuer): c.issuer for c in self.certifications if c.issuer.strip()}
        listed = [("skills", item) for item in self.skills] + [("stack", item) for item in self.stack]
        listed += [(f"skill_groups.{group}", item) for group, items in self.skill_groups.items() for item in items]
        for field_name, item in listed:
            if norm_name(item) in employers:
                raise ValueError(f"{field_name}: '{item}' es una empresa donde trabajaste, no una habilidad")
            if norm_name(item) in issuers:
                raise ValueError(f"{field_name}: '{item}' es el emisor de una certificación, no una habilidad")
        overlap = {norm_name(x) for x in self.practices} & {norm_name(item) for _, item in listed}
        if overlap:
            dup = [x for x in self.practices if norm_name(x) in overlap]
            raise ValueError(f"practices: {', '.join(dup)} también está en skills o stack; dejalo en un solo lugar")
        return self

    @property
    def technical_skills(self) -> list[str]:
        """Lo que el CV puede listar en Skills, sin repetidos."""
        grouped = [item for items in self.skill_groups.values() for item in items]
        return list(dict.fromkeys(self.skills + self.stack + grouped))

    def facts(self) -> list[str]:
        """Todos los hechos verificables del perfil, en texto plano (para el juez)."""
        out = [self.summary, f"Headline: {self.headline}", f"Location: {self.location} ({self.timezone})"]
        for e in self.experience:
            out.append(f"{e.title} at {e.company} ({e.start} - {e.end}, {e.location})" + (f" ({e.url})" if e.url else ""))
            out.extend(f"[{e.company}] {b.text}" for b in e.bullets)
        for p in self.projects:
            out.append(f"Project {p.name} ({p.url}) - {p.role}; stack: {', '.join(p.stack)}")
            out.extend(f"[{p.name}] {b.text}" for b in p.bullets)
        out.append("Skills: " + ", ".join(self.skills))
        out.append("Stack: " + ", ".join(self.stack))
        out.extend(f"Skills ({group}): " + ", ".join(items) for group, items in self.skill_groups.items() if items)
        if self.practices:
            out.append("Practices: " + ", ".join(self.practices))
        out.extend(f"Education: {e}" for e in self.education)
        out.extend(f"Certification: {c.label}" for c in self.certifications)
        out.extend(f"Language: {l.language} ({l.level})" for l in self.languages)
        from jobhunt.learned import learned_facts

        out.extend(learned_facts(self.learned_answers))
        return [f for f in out if f.strip()]

    def facts_text(self) -> str:
        return "\n".join(f"- {f}" for f in self.facts())


def load_profile(path: Path) -> Profile:
    path = Path(path)
    if not path.exists():
        raise ProfileError(f"no existe el perfil: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ProfileError(f"YAML inválido en {path}: {e}") from e
    try:
        profile = Profile.model_validate(data)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors())
        raise ProfileError(f"perfil inválido ({path.name}): {problems}") from e
    from jobhunt.learned import LEARNED_FILE, load_learned

    if not profile.learned_answers:
        profile.learned_answers = load_learned(path.parent / LEARNED_FILE)
    return profile
