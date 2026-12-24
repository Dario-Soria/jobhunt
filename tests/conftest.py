"""Fixtures compartidos: config temporal, base, perfil, HTTP simulado, Claude/Gmail/navegador falsos."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

import httpx
import pytest

from jobhunt.config import PROJECT_ROOT, load_config
from jobhunt.db import connect
from jobhunt.deliver.ats_forms import FormOutcome
from jobhunt.http import Http
from jobhunt.profile import load_profile

FIXTURES = Path(__file__).parent / "fixtures"
SRC = FIXTURES / "sources"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    shutil.copy(PROJECT_ROOT / "config.example.yaml", tmp_path / "config.example.yaml")
    (tmp_path / "companies.yaml").write_text(
        "companies:\n"
        "  - {name: Kore.ai, segment: 1, ats: greenhouse, slug: koreaiinc}\n"
        "  - {name: Netomi, segment: 1, ats: lever, slug: netomi}\n"
        "  - {name: Vapi, segment: 2, ats: ashby, slug: vapi}\n",
        encoding="utf-8",
    )
    (tmp_path / "data").mkdir()
    shutil.copy(FIXTURES / "profile.yaml", tmp_path / "data" / "profile.yaml")
    return tmp_path


@pytest.fixture
def cfg(root: Path):
    return load_config(root=root, overrides={"data_dir": str(root / "data"), "stop_file": str(root / "data" / "STOP"),
                                             "contacts": {"verify_smtp": False}})


@pytest.fixture
def conn(cfg):
    c = connect(cfg.db_path)
    yield c
    c.close()


@pytest.fixture
def profile(root: Path):
    return load_profile(root / "data" / "profile.yaml")


# ------------------------------------------------------------------ HTTP simulado

ROUTES: list[tuple[str, str, str]] = [
    ("boards-api.greenhouse.io/v1/boards/koreaiinc/jobs", "greenhouse_koreaiinc.json", "application/json"),
    ("api.lever.co/v0/postings/netomi", "lever_netomi.json", "application/json"),
    ("api.ashbyhq.com/posting-api/job-board/vapi", "ashby_vapi.json", "application/json"),
    ("hn.algolia.com/api/v1/search_by_date", "hn_search.json", "application/json"),
    ("hn.algolia.com/api/v1/items/", "hn_item.json", "application/json"),
    ("getonbrd.com/api/v0/search/jobs", "getonbrd.json", "application/json"),
    ("himalayas.app/jobs/api/search", "himalayas.json", "application/json"),
    ("remoteok.com/api", "remoteok.json", "application/json"),
    ("ycombinator.com/jobs/role/", "yc_sales.html", "text/html"),
    ("jobs.drivecapital.com/jobs", "getro_drive.html", "text/html"),
]


def make_transport(extra: dict[str, tuple[int, str, str]] | None = None, fail: set[str] | None = None):
    extra = extra or {}
    fail = fail or set()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        for frag in fail:
            if frag in url:
                return httpx.Response(503, text="down")
        for frag, (status, body, ctype) in extra.items():
            if frag in url:
                return httpx.Response(status, text=body, headers={"content-type": ctype})
        for frag, fname, ctype in ROUTES:
            if frag in url:
                return httpx.Response(200, content=(SRC / fname).read_bytes(), headers={"content-type": ctype})
        return httpx.Response(404, text="not found")

    return httpx.MockTransport(handler)


@pytest.fixture
def http():
    h = Http(transport=make_transport())
    yield h
    h.close()


# ------------------------------------------------------------------ Claude falso

class FakeClaude:
    """Imita client.messages.create / client.beta.messages.create y devuelve JSON según una función."""

    def __init__(self, responder: Callable[[str, str, dict], dict], usage=(1000, 200), stop_reason="end_turn"):
        self.responder = responder
        self.calls: list[dict] = []
        self.usage = usage
        self.stop_reason = stop_reason
        self.messages = SimpleNamespace(create=self._create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        system, prompt = kw.get("system", ""), kw["messages"][0]["content"]
        out = self.responder(system, prompt, kw)
        return SimpleNamespace(
            model=kw["model"], stop_reason=self.stop_reason, stop_details=None,
            usage=SimpleNamespace(input_tokens=self.usage[0], output_tokens=self.usage[1],
                                  cache_creation_input_tokens=0, cache_read_input_tokens=0),
            content=[SimpleNamespace(type="text", text=json.dumps(out))],
        )


def default_responder(system: str, prompt: str, kw: dict) -> dict:
    s = system.lower()
    if "decide whether a job posting" in s:
        return {"eligible": True, "confidence": "low", "reason": "sin restricciones"}
    if "recruiter. score" in s:
        return {"score": 88, "justification": "Encaje fuerte", "matches": ["agentes"], "gaps": [], "seniority_ok": True,
                "segment": 1, "customer_facing_ai_role": True}
    if "tailor a one-page resume" in s:
        return {"why_hire": "I built voice AI agents for enterprise customers at DevRev, which is what this role does with customers.",
                "experience_bullets": [{"experience_index": 0, "bullet_indices": [1, 0]}, {"experience_index": 1, "bullet_indices": [0]}],
                "project_order": [0], "project_bullets": [{"project_index": i, "bullet_indices": [0]} for i in range(8)],
                "focus": "experience", "skills": ["AI Agents", "Python", "Kubernetes"], "certification_order": [0]}
    if "strict reviewer" in s:
        return {"approved": True, "problems": [], "unsupported_claims": []}
    if "answer these application form questions" in prompt.lower():
        qs = [l[2:] for l in prompt.splitlines() if l.startswith("- ") and "?" in l]
        return {"answers": [{"question": q, "answer": "Because I build support agents."} for q in qs]}
    if "cold email" in prompt.lower():
        return {"subject": "Solutions Engineer role", "body": "Hi Ana,\n\nI built support agents at DevRev. Open to a 15-min call?\n\nJane"}
    if "follow-up" in prompt.lower():
        return {"message": "Hi Ana, following up with one more detail: I also built voice agents. Happy to chat."}
    if "linkedin" in prompt.lower():
        return {"message": "Hola! Vi el rol en la empresa, ¿me podrías referir? https://example.com/job"}
    raise AssertionError(f"respuesta no prevista para: {system[:80]}")


@pytest.fixture
def fake_claude():
    return FakeClaude(default_responder)


# ------------------------------------------------------------------ Gmail y navegador falsos

class FakeMailer:
    sender = "jane.doe@example.com"

    def __init__(self):
        self.sent: list[dict] = []
        self.threads: dict[str, list[str]] = {}

    def send(self, to, subject, body, *, thread_id=None, in_reply_to=None, html=None, attachments=None):
        tid = thread_id or f"t{len(self.sent) + 1}"
        self.sent.append({"to": to, "subject": subject, "body": body, "thread_id": tid, "attachments": attachments})
        self.threads.setdefault(tid, []).append(self.sender)
        return {"id": f"m{len(self.sent)}", "thread_id": tid, "message_id": f"<m{len(self.sent)}@x>"}

    def thread_senders(self, thread_id):
        return self.threads.get(thread_id, [])


class FakeFiller:
    def __init__(self, status="shadow", reasons=None):
        self.status, self.reasons, self.calls = status, reasons or [], []

    def run(self, apply_url, cv_path, answers, shot_path, *, submit, answer_open=None, role_in_ar_scope=False, job=None):
        self.calls.append({"url": apply_url, "submit": submit, "cv": cv_path, "in_scope": role_in_ar_scope})
        status = self.status if submit or self.status == "manual" else "shadow"
        return FormOutcome(status, self.reasons, {"First Name": "Jane"}, str(shot_path))


@pytest.fixture
def mailer():
    return FakeMailer()
