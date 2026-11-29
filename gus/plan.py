"""The Thanksgiving plan: guests, dishes, and the persisted document.

The plan is a small JSON document in SpriteSoul (``get_doc("plan")``), so it
lives in external memory and survives every checkpoint restore. Every change
follows the house rule: the local journal is written FIRST
(``soul.record("plan_guest_added" | "plan_dish_assigned" |
"plan_guest_removed", ...)``), the external document SECOND, and both under
the memory lock. While memory is degraded every change is refused.

The full plan document (with real email addresses) never leaves the server:
the REST/state views mask addresses (``l***@example.com``).
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any, Callable

GUEST_CAP = 30
NAME_MAX = 60
DISH_MAX = 60
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SLUG_MAX = 40

PLAN_DOC = "plan"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def mask_email(email: str | None) -> str | None:
    """`lisa@example.com` -> `l***@example.com`; None stays None."""
    if not email or "@" not in email:
        return None
    user, _, domain = str(email).partition("@")
    head = f"{user[:1]}***" if user else "***"
    return f"{head}@{domain}"


def slugify(name: str) -> str:
    """`Aunt Lisa!` -> `aunt-lisa`: [a-z0-9-], max 40 characters."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    slug = (slug[:SLUG_MAX]).rstrip("-")
    return slug or "guest"


class PlanError(Exception):
    """Base plan failure; `status_code` maps to the REST response."""


class PlanDegraded(PlanError):
    status_code = 503


class PlanFull(PlanError):
    status_code = 409


class PlanNotFound(PlanError):
    status_code = 404


def validate_name(name: str) -> str:
    name = str(name).strip()
    if not (1 <= len(name) <= NAME_MAX):
        raise ValueError(f"name must be 1-{NAME_MAX} characters after trimming")
    return name


def validate_email(email: str | None) -> str | None:
    if email is None:
        return None
    email = str(email).strip().lower()
    if not email:
        return None
    if not EMAIL_RE.match(email):
        raise ValueError(f"email {email!r} is not a valid address")
    return email


def validate_dish(dish: str | None) -> str | None:
    if dish is None:
        return None
    dish = str(dish).strip()
    if len(dish) > DISH_MAX:
        raise ValueError(f"dish must be at most {DISH_MAX} characters")
    return dish or None


class Plan:
    """Guests and dishes, persisted in the soul (external memory)."""

    def __init__(self, memory, clock: Callable[[], float] = time.time) -> None:
        self.memory = memory
        self.clock = clock

    # -- document helpers -------------------------------------------------------

    def _doc(self, soul) -> dict[str, Any]:
        doc = soul.get_doc(PLAN_DOC)
        if not isinstance(doc, dict) or not isinstance(doc.get("guests"), list):
            return {"guests": [], "updated_at": None}
        doc.setdefault("updated_at", None)
        return doc

    @staticmethod
    def _unique_id(guests: list[dict[str, Any]], name: str) -> str:
        base = slugify(name)
        ids = {str(g.get("id")) for g in guests}
        if base not in ids:
            return base
        n = 2
        while True:
            suffix = f"-{n}"
            candidate = f"{base[:SLUG_MAX - len(suffix)]}{suffix}"
            if candidate not in ids:
                return candidate
            n += 1

    @staticmethod
    def _find(guests: list[dict[str, Any]], ref: str):
        """A guest by id, or by (case-insensitive) name. None if unknown."""
        ref = str(ref).strip()
        for guest in guests:
            if str(guest.get("id")) == ref:
                return guest
        for guest in guests:
            if str(guest.get("name", "")).strip().lower() == ref.lower():
                return guest
        return None

    def _mutate(self, mutate):
        """One serialized plan change: refuse when degraded, journal first,
        store the document second. Returns the updated document."""

        def run(soul):
            if soul.degraded:
                raise PlanDegraded("memory is degraded; try again in a moment")
            doc = self._doc(soul)
            result = mutate(soul, doc)
            if not soul.put_doc(PLAN_DOC, doc):
                raise PlanDegraded("external memory did not accept the plan")
            return result

        return self.memory.with_soul(run)

    # -- changes ------------------------------------------------------------------

    def add_guest(self, name: str, email: str | None = None,
                  dish: str | None = None) -> dict[str, Any]:
        """Add a guest; returns the updated plan document. Raises ValueError
        (validation), PlanFull (cap), PlanDegraded (503)."""
        name = validate_name(name)
        email = validate_email(email)
        dish = validate_dish(dish)

        def mutate(soul, doc):
            guests = doc["guests"]
            if len(guests) >= GUEST_CAP:
                raise PlanFull(f"the table is full: at most {GUEST_CAP} guests")
            guest_id = self._unique_id(guests, name)
            guest = {
                "id": guest_id,
                "name": name,
                "email": email,
                "dish": dish,
                "added_at": _iso(self.clock()),
            }
            # 1) the local journal first
            soul.record("plan_guest_added", {
                "guest_id": guest_id, "name": name, "dish": dish,
            })
            # 2) the external document second
            guests.append(guest)
            doc["updated_at"] = _iso(self.clock())
            return doc

        return self._mutate(mutate)

    def assign_dish(self, guest_ref: str, dish: str | None) -> dict[str, Any]:
        dish = validate_dish(dish)

        def mutate(soul, doc):
            guest = self._find(doc["guests"], guest_ref)
            if guest is None:
                raise PlanNotFound(f"no guest {guest_ref!r} at the table")
            guest["dish"] = dish
            soul.record("plan_dish_assigned", {
                "guest_id": guest["id"], "name": guest["name"], "dish": dish,
            })
            doc["updated_at"] = _iso(self.clock())
            return doc

        return self._mutate(mutate)

    def remove_guest(self, guest_ref: str) -> dict[str, Any]:
        """Remove a guest. The action ledger is never deleted: an invite that
        was sent stays sent for that guest id forever."""

        def mutate(soul, doc):
            guest = self._find(doc["guests"], guest_ref)
            if guest is None:
                raise PlanNotFound(f"no guest {guest_ref!r} at the table")
            doc["guests"] = [g for g in doc["guests"] if g is not guest]
            soul.record("plan_guest_removed", {
                "guest_id": guest["id"], "name": guest["name"],
            })
            doc["updated_at"] = _iso(self.clock())
            return doc

        return self._mutate(mutate)

    # -- views ---------------------------------------------------------------------

    def document(self) -> dict[str, Any]:
        """The raw plan document (full emails; server-side only)."""
        return self.memory.with_soul(self._doc)

    def view(self, delivery: str, event_year: int) -> dict[str, Any]:
        """The /api/state.plan + /api/plan shape: emails masked, invite
        status from the durable action ledger."""

        def build(soul):
            doc = self._doc(soul)
            ledger = {}
            for rec in soul.actions():
                key = str(rec.get("key") or "")
                if key.startswith("invite:"):
                    ledger[key] = rec
            guests = []
            for guest in doc["guests"]:
                rec = ledger.get(f"invite:{guest.get('id')}:{event_year}")
                invite = None
                if rec is not None and rec.get("status") in ("done", "started", "failed"):
                    invite = {
                        "status": rec["status"],
                        "at": rec.get("done_at") or rec.get("started_at")
                        or rec.get("failed_at"),
                    }
                guests.append({
                    "id": guest.get("id"),
                    "name": guest.get("name"),
                    "email": mask_email(guest.get("email")),
                    "dish": guest.get("dish"),
                    "invite": invite,
                })
            return {
                "guests": guests,
                "updated_at": doc.get("updated_at"),
                "delivery": delivery,
                "event_year": event_year,
            }

        return self.memory.with_soul(build)
