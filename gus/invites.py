"""Invitations through the durable action ledger.

Every guest goes through `soul.once(f"invite:{guest_id}:{event_year}")`: the
ledger lives in external memory, so a checkpoint restore can never erase the
fact that an invite was sent. A rollback therefore NEVER causes a resend:
the second attempt reports `already_done` with the original `done_at`.

Per-guest results: sent | already_done | needs_human | failed | skipped
(no email) | unavailable (the store is down: fail closed).
"""

from __future__ import annotations

import logging

from .mailer import MailRefused, invite_html, invite_subject
from .plan import PlanDegraded

logger = logging.getLogger("gus.invites")


def _invite_key(guest_id: str, event_year) -> str:
    return f"invite:{guest_id}:{event_year}"


def send_invites(memory, plan, mailer, event_year: int) -> dict:
    """Send the invite to every guest on the plan (mock or real mailer).
    Returns {"delivery", "results"} with one result per guest."""
    if memory.degraded:
        # the once() guard would fail closed per guest anyway; refuse the
        # whole send up front so the caller gets one clear 503
        raise PlanDegraded("memory is degraded; nothing was sent")
    doc = plan.document()
    results = []
    for guest in doc.get("guests", []):
        guest_id = str(guest.get("id") or "")
        name = str(guest.get("name") or "")
        email = guest.get("email")
        if not email:
            results.append({
                "guest_id": guest_id, "name": name, "status": "skipped",
                "detail": "no email address on the plan",
            })
            continue

        action = memory.with_soul(
            lambda soul, k=_invite_key(guest_id, event_year): soul.once(
                k, meta={"guest_id": guest_id, "name": name})
        )
        if action.status == "unavailable":
            results.append({
                "guest_id": guest_id, "name": name, "status": "unavailable",
                "detail": "external memory unreachable; nothing was sent",
            })
            continue
        if action.needs_human or not action.should_run:
            if action.status == "done":
                results.append({
                    "guest_id": guest_id, "name": name,
                    "status": "already_done",
                    "at": action.record.get("done_at"),
                })
            else:  # started / lost retry race: a human must look, never guess
                results.append({
                    "guest_id": guest_id, "name": name,
                    "status": "needs_human",
                    "detail": "an earlier attempt never finished; check before sending",
                })
            continue

        # should_run: our claim (new or a won retry after a failure)
        try:
            message_id = mailer.send(
                to=str(email),
                subject=invite_subject(event_year),
                html=invite_html(name, event_year),
            )
        except MailRefused as e:
            memory.with_soul(lambda _soul: action.fail("not on allowlist"))
            results.append({
                "guest_id": guest_id, "name": name, "status": "failed",
                "detail": str(e),
            })
            continue
        except Exception as e:  # noqa: BLE001 - any mailer failure marks failed
            logger.warning("invite to %s failed: %s", guest_id, e)
            memory.with_soul(lambda _soul: action.fail(str(e)))
            results.append({
                "guest_id": guest_id, "name": name, "status": "failed",
                "detail": str(e),
            })
            continue

        ok = memory.with_soul(
            lambda _soul: action.done({"delivery": mailer.delivery,
                                 "message_id": message_id})
        )
        if not ok:
            # The mail went out but the ledger could not record it: the next
            # attempt will say needs_human (the record stays "started") --
            # never a silent double send.
            results.append({
                "guest_id": guest_id, "name": name, "status": "failed",
                "detail": "sent, but the action ledger could not record it",
            })
            continue
        results.append({
            "guest_id": guest_id, "name": name, "status": "sent",
            "at": action.record.get("done_at"),
        })
    return {"delivery": mailer.delivery, "results": results}
