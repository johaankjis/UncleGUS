"""once(): the idempotent action guard, plus small JSON documents.

A checkpoint restore rolls back the disk, so any local record of "I already
sent the invite" is erased with it -- and the agent does the real-world
action twice. :meth:`Soul.once` keeps a durable **action ledger** in the
external store instead: claiming a key is an atomic ``HSETNX`` (native on
the JSON wire, the content-hash claim protocol on the connector path wire),
and once a key is ``done`` it can never be run again -- even after a
rollback, because the ledger never rolls back.

    with soul.once("invite:aunt-lisa:2026") as act:
        if act.should_run:
            send_email(...)
            act.done(result={"message_id": "..."})
        elif act.status == "done":
            print("already did this on", act.record.get("done_at"))

Also here: :meth:`Soul.get_doc` / :meth:`Soul.put_doc`, small named JSON
documents in the store (``soul:<name>:docs``) that survive every rollback --
the external half of a plan, an outbox, anything the body must not forget.

This module is part of the generic library: no agent-specific words, and it
never touches the journal/event timeline (only :meth:`Action.done` /
:meth:`Action.fail` append a journal event, via ``Soul.record``).
"""

from __future__ import annotations

import json
import re

from .store import SoulUnavailable

# Action keys and document names must be usable as a store hash field AND as
# a path segment on the connector wire (both are [A-Za-z0-9_.:-]); keys are
# deterministic from intent, e.g. "invite:aunt-lisa:2026".
_KEY_RE = re.compile(r"[A-Za-z0-9_.:\-]{1,128}\Z")

STATUS_NEW = "new"
STATUS_DONE = "done"
STATUS_STARTED = "started"
STATUS_RETRY = "retry"
STATUS_UNAVAILABLE = "unavailable"

# Journal event kinds written by done()/fail(); they show up in recent()
# lists and in lost-event lists after a rollback.
KIND_ACTION_DONE = "action_done"
KIND_ACTION_FAILED = "action_failed"


def _validate_name(value, what: str) -> str:
    value = str(value)
    if not _KEY_RE.match(value):
        raise ValueError(
            f"{what} {value!r} must match [A-Za-z0-9_.:-]{{1,128}} "
            f"(path-safe on the connector wire)"
        )
    return value


def _dumps(obj) -> str:
    """Compact JSON with sorted keys: byte-stable for the same content."""
    return json.dumps(obj, separators=(",", ":"), sort_keys=True)


def _now(soul) -> str:
    from .soul import _iso

    return _iso(soul.clock())


def _started_record(key, attempt, ts, boot_id, meta, *, claim=False):
    rec = {
        "key": key,
        "status": "started",
        "attempt": attempt,
        "started_at": ts,
        "boot_id": boot_id,
    }
    if meta is not None:
        rec["meta"] = meta
    if claim:
        # Marker for the retry claim fields ("<key>.a<n>"): real ledger
        # records never carry it, so Soul.actions() can skip the claims.
        rec["claim"] = True
    return rec


class Action:
    """One guard returned by :meth:`Soul.once`.

    * ``should_run`` -- True only when this caller must perform the side
      effect (a fresh claim, or a won retry after a ``failed`` record).
    * ``status`` -- ``new`` | ``retry`` | ``done`` | ``started`` |
      ``unavailable``.
    * ``needs_human`` -- True when the stored record says ``started`` and
      nobody can tell whether the side effect happened. Never guess.
    * ``record`` -- the stored ledger record (None when unavailable).

    ``done(result)`` / ``fail(error)`` write the ledger and then journal the
    outcome; both return a bool and never raise. Usable as a context manager:
    leaving the block with an exception while the action should run but is
    not finished calls ``fail(repr(exc))`` and lets the exception propagate.
    """

    def __init__(self, soul, key, *, should_run, status, needs_human=False,
                 record=None, meta=None):
        self.soul = soul
        self.key = key
        self.should_run = bool(should_run)
        self.status = status
        self.needs_human = bool(needs_human)
        self.record = record
        self.meta = meta
        self._finished = False

    # -- completing the action ------------------------------------------------

    def done(self, result=None) -> bool:
        """Mark the action done in the ledger, then journal it. Never raises.

        Returns True when the ledger record was written; False when there was
        nothing to complete (not our claim / already finished) or the store
        was unavailable. A failed ledger write leaves the record ``started``:
        the next attempt reports ``needs_human`` rather than double-sending.
        """
        if not self.should_run or self._finished:
            return False
        self._finished = True
        rec = dict(self.record or {})
        rec.update({
            "key": self.key,
            "status": "done",
            "attempt": int(rec.get("attempt") or 1),
            "started_at": rec.get("started_at") or _now(self.soul),
            "boot_id": rec.get("boot_id") or self.soul.boot_id,
            "done_at": _now(self.soul),
        })
        if result is not None:
            rec["result"] = result
        if self.meta is not None:
            rec.setdefault("meta", self.meta)
        try:
            self.soul._store([["HSET", self.soul._k("actions"), self.key,
                               _dumps(rec)]])
        except SoulUnavailable as e:
            self.soul._degrade(str(e))
            return False
        self.record = rec
        self._journal(KIND_ACTION_DONE, {"key": self.key, "result": result or {}})
        return True

    def fail(self, error) -> bool:
        """Mark the action failed in the ledger, then journal it. Never raises."""
        if not self.should_run or self._finished:
            return False
        self._finished = True
        rec = dict(self.record or {})
        rec.update({
            "key": self.key,
            "status": "failed",
            "attempt": int(rec.get("attempt") or 1),
            "started_at": rec.get("started_at") or _now(self.soul),
            "boot_id": rec.get("boot_id") or self.soul.boot_id,
            "failed_at": _now(self.soul),
            "error": str(error),
        })
        if self.meta is not None:
            rec.setdefault("meta", self.meta)
        try:
            self.soul._store([["HSET", self.soul._k("actions"), self.key,
                               _dumps(rec)]])
        except SoulUnavailable as e:
            self.soul._degrade(str(e))
            return False
        self.record = rec
        self._journal(KIND_ACTION_FAILED, {"key": self.key, "error": str(error)})
        return True

    def _journal(self, kind, data) -> None:
        try:
            self.soul.record(kind, data)
        except Exception:  # noqa: BLE001 - journalling must never raise here
            pass

    # -- context manager --------------------------------------------------------

    def __enter__(self) -> "Action":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc is not None and self.should_run and not self._finished:
            self.fail(repr(exc))
        return False  # the exception always propagates


# -- once(): the claim/classify logic (Soul.once delegates here) ---------------


def _read(soul, key):
    raw = soul._store([["HGET", soul._k("actions"), key]])[0]
    if raw is None:
        return None
    try:
        rec = json.loads(raw)
    except ValueError:
        return None
    return rec if isinstance(rec, dict) else None


def _classify_stored(soul, key, rec):
    """An Action for a record another writer left behind."""
    status = rec.get("status")
    if status == "done":
        return Action(soul, key, should_run=False, status="done", record=rec)
    # "started": someone crashed mid-action (or is mid-action right now --
    # indistinguishable). Never guess.
    return Action(soul, key, should_run=False, status="started",
                 needs_human=True, record=rec)


def once(soul, key, meta=None) -> Action:
    """The implementation of ``Soul.once(key, meta=None)``."""
    key = _validate_name(key, "action key")

    if soul.degraded:
        # Fail closed: with the store unreachable we cannot know whether the
        # action already ran, so it must not run again.
        return Action(soul, key, should_run=False, status=STATUS_UNAVAILABLE)

    try:
        rec = _read(soul, key)
        if rec is not None and rec.get("status") == "failed":
            return _retry(soul, key, rec, meta)
        if rec is not None:
            return _classify_stored(soul, key, rec)

        # No record: claim the key atomically. Never a read-then-write.
        claim = _started_record(key, 1, _now(soul), soul.boot_id, meta)
        created = soul._store([
            ["HSETNX", soul._k("actions"), key, _dumps(claim)]
        ])[0]
        if created == 1:
            return Action(soul, key, should_run=True, status=STATUS_NEW,
                          record=claim, meta=meta)
        # Lost the claim race: classify by whatever the winner wrote.
        rec = _read(soul, key)
        if rec is None:
            # Torn write (possible on the claim-emulation wire): the safest
            # answer is "a human must look", not "run it again".
            return Action(soul, key, should_run=False, status=STATUS_STARTED,
                          needs_human=True)
        return _classify_stored(soul, key, rec)
    except SoulUnavailable as e:
        soul._degrade(str(e))
        return Action(soul, key, should_run=False, status=STATUS_UNAVAILABLE)


def _retry(soul, key, failed_rec, meta) -> Action:
    """A stored ``failed`` record: retry only by winning a fresh claim on
    ``<key>.a<attempt+1>``, then moving the main field back to ``started``
    with the attempt incremented. Exactly one concurrent retrier wins."""
    attempt = int(failed_rec.get("attempt") or 1)
    next_attempt = attempt + 1
    claim_field = f"{key}.a{next_attempt}"
    claim = _started_record(key, next_attempt, _now(soul), soul.boot_id, meta,
                            claim=True)
    created = soul._store([
        ["HSETNX", soul._k("actions"), claim_field, _dumps(claim)]
    ])[0]
    if created != 1:
        # Another retrier won the retry claim: it is (about to be) running
        # the action. Never guess, never run it twice.
        return Action(soul, key, should_run=False, status=STATUS_STARTED,
                      needs_human=True, record=failed_rec)
    started = _started_record(key, next_attempt, _now(soul), soul.boot_id, meta)
    soul._store([["HSET", soul._k("actions"), key, _dumps(started)]])
    return Action(soul, key, should_run=True, status=STATUS_RETRY,
                  record=started, meta=meta)


# -- the ledger listing (Soul.actions delegates here) --------------------------


def actions(soul) -> list:
    """All ledger records, oldest first by started_at; [] when unavailable.

    Retry claim fields (``<key>.a<n>``, marked ``claim``) are skipped: the
    main field is the one truth about the action's state. A successful read
    never clears ``degraded``."""
    try:
        fields = soul._store([["HKEYS", soul._k("actions")]])[0] or []
        recs = []
        for field in fields:
            raw = soul._store([["HGET", soul._k("actions"), str(field)]])[0]
            if raw is None:
                continue
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            if isinstance(rec, dict) and not rec.get("claim"):
                recs.append(rec)
    except SoulUnavailable as e:
        soul._degrade(str(e))
        return []
    recs.sort(key=lambda r: (str(r.get("started_at") or ""), str(r.get("key") or "")))
    return recs


# -- documents (Soul.get_doc / Soul.put_doc delegate here) ---------------------


def get_doc(soul, name):
    """A small JSON document by name, or None when missing/unavailable."""
    name = _validate_name(name, "document name")
    try:
        raw = soul._store([["HGET", soul._k("docs"), name]])[0]
    except SoulUnavailable as e:
        soul._degrade(str(e))
        return None
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def put_doc(soul, name, value) -> bool:
    """Store a small JSON document (compact, sorted keys: byte-stable).

    False when the store is unavailable (and the soul degrades). The document
    lives only in the store, so a disk rollback cannot erase it."""
    name = _validate_name(name, "document name")
    try:
        soul._store([["HSET", soul._k("docs"), name, _dumps(value)]])
        return True
    except SoulUnavailable as e:
        soul._degrade(str(e))
        return False
