"""Perfil del candidato: única fuente de hechos (spec candidate-profile)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator


class ProfileError(Exception):
    pass


class Fact(BaseModel):
    text: str
    tags: list[str] = Field(default_factory=list)

    @field_validator("text")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("texto vacío")
        return v.strip()


class Experience(BaseModel):
    company: str
    title: str
    start: str
    end: str = "Present"
    location: str = ""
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
    portfolio: list[str] = Field(default_factory=list)


class Language(BaseModel):
    language: str
    level: str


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
    skills: list[str] = Field(default_factory=list)
    stack: list[str] = Field(default_factory=list)
    experience: list[Experience]
    projects: list[Project] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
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

    def facts(self) -> list[str]:
        """Todos los hechos verificables del perfil, en texto plano (para el juez)."""
        out = [self.summary, f"Headline: {self.headline}", f"Location: {self.location} ({self.timezone})"]
        for e in self.experience:
            out.append(f"{e.title} at {e.company} ({e.start} - {e.end}, {e.location})")
            out.extend(f"[{e.company}] {b.text}" for b in e.bullets)
        for p in self.projects:
            out.append(f"Project {p.name} ({p.url}) - {p.role}; stack: {', '.join(p.stack)}")
            out.extend(f"[{p.name}] {b.text}" for b in p.bullets)
        out.append("Skills: " + ", ".join(self.skills))
        out.append("Stack: " + ", ".join(self.stack))
        out.extend(f"Education: {e}" for e in self.education)
        out.extend(f"Certification: {c}" for c in self.certifications)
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
