"""Gmail API desde la cuenta del candidato (design D9). Token OAuth guardado en el keyring de Windows."""
from __future__ import annotations

import base64
import json
import mimetypes
from email.message import EmailMessage
from pathlib import Path
from typing import Optional, Protocol

KEYRING_SERVICE = "jobhunt-gmail"
# Alcance mínimo: enviar + leer metadatos de hilos propios (para detectar respuestas).
SCOPES = ["https://www.googleapis.com/auth/gmail.send", "https://www.googleapis.com/auth/gmail.metadata"]


class MailerUnavailable(Exception):
    pass


class Mailer(Protocol):
    sender: str

    def send(self, to: str, subject: str, body: str, *, thread_id: Optional[str] = None,
             in_reply_to: Optional[str] = None, html: Optional[str] = None,
             attachments: Optional[list[Path]] = None) -> dict: ...

    def thread_senders(self, thread_id: str) -> list[str]: ...


def build_message(sender: str, to: str, subject: str, body: str, *, in_reply_to: Optional[str] = None,
                  html: Optional[str] = None, attachments: Optional[list[Path]] = None) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    for p in attachments or []:
        p = Path(p)
        ctype, _ = mimetypes.guess_type(p.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(p.read_bytes(), maintype=maintype, subtype=subtype, filename=p.name)
    return msg


def _load_creds(sender: str):
    import keyring
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    raw = keyring.get_password(KEYRING_SERVICE, sender)
    if not raw:
        raise MailerUnavailable("Gmail no autorizado: corré `jobhunt gmail-auth`")
    creds = Credentials.from_authorized_user_info(json.loads(raw), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        keyring.set_password(KEYRING_SERVICE, sender, creds.to_json())
    if not creds.valid:
        raise MailerUnavailable("credenciales de Gmail inválidas: corré `jobhunt gmail-auth`")
    return creds


def authorize(sender: str, client_secrets: Path) -> None:
    """Flujo OAuth interactivo (abre el navegador). Lo corre el candidato una sola vez."""
    import keyring
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not Path(client_secrets).exists():
        raise MailerUnavailable(f"falta {client_secrets}: descargá el OAuth client (Desktop) desde Google Cloud Console")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets), SCOPES)
    creds = flow.run_local_server(port=0, login_hint=sender)
    keyring.set_password(KEYRING_SERVICE, sender, creds.to_json())


class GmailMailer:
    def __init__(self, sender: str):
        if not sender:
            raise MailerUnavailable("falta gmail.sender en config.yaml")
        from googleapiclient.discovery import build

        self.sender = sender
        self.service = build("gmail", "v1", credentials=_load_creds(sender), cache_discovery=False)

    def send(self, to, subject, body, *, thread_id=None, in_reply_to=None, html=None, attachments=None) -> dict:
        msg = build_message(self.sender, to, subject, body, in_reply_to=in_reply_to, html=html, attachments=attachments)
        payload = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
        if thread_id:
            payload["threadId"] = thread_id
        sent = self.service.users().messages().send(userId="me", body=payload).execute()
        meta = self.service.users().messages().get(userId="me", id=sent["id"], format="metadata", metadataHeaders=["Message-ID"]).execute()
        mid = next((h["value"] for h in meta.get("payload", {}).get("headers", []) if h["name"].lower() == "message-id"), "")
        return {"id": sent["id"], "thread_id": sent.get("threadId"), "message_id": mid}

    def thread_senders(self, thread_id: str) -> list[str]:
        t = self.service.users().threads().get(userId="me", id=thread_id, format="metadata", metadataHeaders=["From"]).execute()
        out = []
        for m in t.get("messages", []):
            for h in m.get("payload", {}).get("headers", []):
                if h["name"].lower() == "from":
                    out.append(h["value"])
        return out


def get_mailer(cfg) -> Optional[GmailMailer]:
    try:
        return GmailMailer(cfg.get("gmail.sender", ""))
    except MailerUnavailable:
        return None
    except Exception:
        return None
