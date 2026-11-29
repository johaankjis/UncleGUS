"""Mailers for the dinner invitations.

The default is `MockMailer`: it never touches the network and appends to a
"mock outbox" document in the soul, so the whole invite flow (and the
rollback -> never-resend demo) works offline.

`ResendMailer` sends real email through the Sprites gateway and is used ONLY
when every authorization variable is set explicitly (see Config.delivery):
GUS_EMAIL_MODE=resend, GUS_EMAIL_AUTHORIZED=yes-send-real-email,
RESEND_GATEWAY, GUS_FROM_EMAIL and GUS_EMAIL_ALLOWLIST (addresses or
@domain entries, `;`-separated). No API key ever lives on the Sprite: the
gateway injects it. A recipient not on the allowlist is refused -- the
invite for that guest fails with "not on allowlist" and nothing is sent.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timezone

import httpx

from .plan import mask_email

logger = logging.getLogger("gus.mailer")

OUTBOX_DOC = "outbox"
OUTBOX_CAP = 100


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


class MailRefused(Exception):
    """The recipient is not allowed (allowlist): nothing was sent."""


class MailError(Exception):
    """The delivery attempt failed."""


class MockMailer:
    """Never touches the network. Appends {to_masked, subject, at, message_id}
    to the soul document "outbox" (capped at the last 100) and returns a
    `mock-<uuid>` message id."""

    delivery = "mock"

    def __init__(self, memory, clock=time.time) -> None:
        self.memory = memory
        self.clock = clock

    def send(self, to: str, subject: str, html: str) -> str:
        message_id = f"mock-{uuid.uuid4()}"
        entry = {
            "to_masked": mask_email(to),
            "subject": subject,
            "at": _iso(self.clock()),
            "message_id": message_id,
        }

        def run(soul):
            doc = soul.get_doc(OUTBOX_DOC)
            messages = doc.get("messages") if isinstance(doc, dict) else None
            if not isinstance(messages, list):
                messages = []
            messages.append(entry)
            soul.put_doc(OUTBOX_DOC, {"messages": messages[-OUTBOX_CAP:]})

        self.memory.with_soul(run)
        logger.info("mock mail to %s: %s", entry["to_masked"], subject)
        return message_id


class ResendMailer:
    """Real delivery via POST {RESEND_GATEWAY}/emails (no auth header: the
    Sprites gateway identifies the Sprite and injects the Resend key)."""

    delivery = "resend"

    def __init__(self, gateway: str, from_email: str, allowlist,
                 timeout_s: float = 10.0, transport=None) -> None:
        self.gateway = str(gateway).rstrip("/")
        self.from_email = str(from_email)
        self.allowlist = {str(entry).strip().lower() for entry in allowlist}
        self.timeout_s = float(timeout_s)
        self._transport = transport

    def _allowed(self, to: str) -> bool:
        to = str(to).strip().lower()
        return to in self.allowlist or f"@{to.partition('@')[2]}" in self.allowlist

    def send(self, to: str, subject: str, html: str) -> str:
        if not self._allowed(to):
            raise MailRefused("not on allowlist")
        url = f"{self.gateway}/emails"
        payload = {
            "from": self.from_email,
            "to": [str(to)],
            "subject": subject,
            "html": html,
        }
        try:
            with httpx.Client(timeout=self.timeout_s, transport=self._transport) as client:
                response = client.post(url, json=payload)
        except httpx.HTTPError as e:
            raise MailError(f"gateway request failed: {e}") from e
        if response.status_code not in (200, 201, 202):
            raise MailError(
                f"{url} returned HTTP {response.status_code}: "
                f"{response.text[:200]}"
            )
        try:
            body = response.json()
        except ValueError as e:
            raise MailError("gateway returned invalid JSON") from e
        if isinstance(body, dict) and body.get("error"):
            raise MailError(str(body["error"])[:200])
        message_id = body.get("id") if isinstance(body, dict) else None
        return str(message_id) if message_id else f"resend-{uuid.uuid4()}"


def make_mailer(config, memory):
    """The configured mailer: ResendMailer only with ALL the explicit
    real-email authorization env vars; MockMailer otherwise."""
    if config.delivery == "resend":
        return ResendMailer(
            gateway=config.resend_gateway,
            from_email=config.from_email,
            allowlist=config.email_allowlist,
        )
    return MockMailer(memory)


def invite_subject(event_year: int) -> str:
    return f"Uncle Gus invites you to Thanksgiving {event_year}"


def invite_html(guest_name: str, event_year: int) -> str:
    return (
        f"<p>Dear {guest_name or 'family'},</p>"
        f"<p>Uncle Gus is setting the table for Thanksgiving {event_year}, "
        f"and the seat with your name on it is waiting. Bring your dish, "
        f"bring your appetite, and do not touch the thermostat.</p>"
        f"<p>Pass the gravy,<br>Uncle Gus</p>"
    )
