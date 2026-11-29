"""Soul: the memory that survives rollback.

On every fresh start, :meth:`Soul.reconcile` compares the local journal
(which rolls back with checkpoints) against the external store (which never
does), classifies the boot, and heals both sides. Store events are
write-once per seq (``HSETNX``); nothing but ``event_cap`` pruning ever
deletes them, so the store's event hash is an append-only history that
survives every rollback.

Rollback handling is idempotent across crashes at any step (invariant 4):
the ``rollback_detected`` event written locally first carries a deterministic
``restore_id``; a retry resumes from it, and the ``restores`` list is the
authoritative dedupe (scanned before appending, so a torn
``RPUSH + SADD`` pipeline can never produce two records).

Two rules keep a rollback from ever being *masked*:

* ``record()`` mirrors to the store only after a successful
  ``reconcile()``/``retry()`` has confirmed the two timelines are in sync.
  While degraded or unreconciled it writes **locally only**, so events can
  never silently collide with (and hide) the erased history in the store.
* ``degraded`` stays ``True`` until a *successful* reconcile; reads and
  write-behind helpers never clear it, so a caller that retries "while
  degraded" keeps retrying until the timelines are actually reconciled.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .actions import Action, actions as _actions_impl, get_doc as _get_doc_impl
from .actions import once as _once_impl, put_doc as _put_doc_impl
from .events import (
    Event,
    append_journal,
    dumps_event,
    parse_event,
    read_journal,
    read_synced_file,
    write_seq_file,
    write_synced_file,
)
from .store import SoulUnavailable

KIND_NEWBORN = "NEWBORN"
KIND_COLD_WAKE = "COLD_WAKE"
KIND_ROLLED_BACK = "ROLLED_BACK"
KIND_REINCARNATED = "REINCARNATED"
KIND_RESYNC = "RESYNC"
KIND_DEGRADED = "DEGRADED"

RD_KIND = "rollback_detected"  # the local event written when a rollback is handled
LESSON_CAP = 50


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _parse_iso(s):
    if not s:
        return None
    try:
        return (
            datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%SZ")
            .replace(tzinfo=timezone.utc)
            .timestamp()
        )
    except ValueError:
        return None


def _safe_int(v):
    if v is None:
        return None
    try:
        return int(str(v))
    except ValueError:
        return None


def _restore_id(name: str, local_head_id, store_head_id) -> str:
    """Deterministic id for a rollback: same disk state + same store state
    => same id, so a retry after a partial failure reproduces it exactly."""
    basis = f"{name}|{local_head_id or ''}|{store_head_id or ''}"
    return "r_" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


@dataclass
class ReconcileResult:
    kind: str
    local_seq: int | None = None
    soul_seq: int | None = None  # values seen before reconcile wrote anything
    lost_events: list = field(default_factory=list)  # ascending, ROLLED_BACK/REINCARNATED
    diverged: bool = False
    divergent_local_events: list = field(default_factory=list)
    asleep_for: float | None = None
    restore_id: str | None = None
    detected_at: str | None = None
    new_detection: bool = False
    error: str | None = None


class Soul:
    """Memory for one agent on one machine. See the package README."""

    def __init__(self, name, local_dir, store, *, clock=time.time, event_cap=1000,
                 boot_id=None):
        self.name = str(name)
        self.local_dir = Path(local_dir)
        self.store = store
        self.clock = clock
        self.event_cap = max(1, int(event_cap))
        self.boot_id = str(boot_id) if boot_id else ("b_" + uuid.uuid4().hex[:8])
        self.degraded = False
        self.degraded_error = None
        # True until the first successful reconcile(): the timelines have
        # not been confirmed in sync, so record() must stay local-only.
        # Set again by any failed reconcile, any failed record() store
        # write, and any HSETNX collision; cleared ONLY by _finish() (the
        # end of every successful reconcile).
        self._needs_reconcile = True
        self._events = []  # valid local journal events, ascending
        # Sync watermark (see events.write_synced_file). None = unknown
        # (pre-watermark directory): every local event counts as confirmed.
        self._synced = None
        self._seen_soul_seq = None
        self._seen_seq_val = None
        self._reload()

    # -- keys ------------------------------------------------------------------

    def _k(self, suffix: str) -> str:
        return f"soul:{self.name}:{suffix}"

    # -- public API ------------------------------------------------------------

    @property
    def seq(self) -> int:
        """Current local seq (0 when nothing recorded)."""
        return self._events[-1].seq if self._events else 0

    def reconcile(self) -> ReconcileResult:
        """Call once at startup. NEVER raises: store errors => DEGRADED."""
        try:
            return self._reconcile()
        except SoulUnavailable as e:
            return self._degraded_result(str(e))
        except OSError as e:
            return self._degraded_result(f"local storage error: {e}")

    def retry(self) -> ReconcileResult:
        """Re-reconcile after an outage. Idempotent."""
        return self.reconcile()

    def record(self, kind, data=None) -> Event:
        """Append an event: durable locally FIRST, then mirrored to the
        store. Never raises on store errors (the event stays local; the next
        reconcile/RESYNC pushes it up).

        While degraded or not yet reconciled with the store, the event is
        written **locally only**: mirroring an event from an unconfirmed
        timeline could silently collide with the erased history the store
        still holds (HSETNX no-ops) and mask a rollback. ``reconcile()`` at
        startup is mandatory; ``retry()`` after an outage resyncs everything
        recorded in the meantime.
        """
        ev = Event(
            seq=self.seq + 1,
            id=uuid.uuid4().hex,
            ts=_iso(self.clock()),
            boot_id=self.boot_id,
            kind=str(kind),
            data=copy.deepcopy(data) if data else {},
        )
        self._append_local(ev)
        if self.degraded or self._needs_reconcile:
            return ev  # local only; the next successful reconcile pushes it
        prev_seq = self._events[-2].seq if len(self._events) >= 2 else 0
        try:
            if self._mirror_event(ev):
                if self._synced is not None and self._synced >= prev_seq:
                    self._set_synced(ev.seq)
            else:
                # A different event lives at this seq in the store: the
                # timelines forked. Never SET seq here (it would regress).
                # Degrade too, so callers that retry while `degraded`
                # (the documented recovery loop) reconcile the fork.
                self._degrade("seq collision with the store; reconcile required")
                self._needs_reconcile = True
        except SoulUnavailable as e:
            self._degrade(str(e))
            self._needs_reconcile = True
        return ev

    def heartbeat(self) -> bool:
        """Touch the store heartbeat. False (never raises) if unavailable.

        A successful heartbeat does NOT clear ``degraded``: only a
        successful reconcile()/retry() does (it must re-classify the boot
        after an outage, and a heartbeat says nothing about the timelines).
        """
        try:
            self._store([["SET", self._k("heartbeat"), _iso(self.clock())]])
            return True
        except SoulUnavailable as e:
            self._degrade(str(e))
            return False

    def add_lesson(self, text) -> bool:
        """Remember a short lesson forever (store-side, survives rollback).

        Does not clear ``degraded`` (only reconcile()/retry() does)."""
        try:
            self._store([
                ["LPUSH", self._k("lessons"), str(text)],
                ["LTRIM", self._k("lessons"), "0", str(LESSON_CAP - 1)],
            ])
            return True
        except SoulUnavailable as e:
            self._degrade(str(e))
            return False

    def lessons(self, limit=10) -> list:
        """Newest lessons first; [] if the store is unavailable.

        A successful read never clears ``degraded``."""
        limit = 10 if limit is None else int(limit)
        if limit <= 0:
            return []
        try:
            vals = self._store([
                ["LRANGE", self._k("lessons"), "0", str(limit - 1)]
            ])[0] or []
            return [str(v) for v in vals]
        except SoulUnavailable as e:
            self._degrade(str(e))
            return []

    def recent(self, limit=20) -> list:
        """Recent events, oldest..newest, from the store; falls back to the
        local journal when the store is unavailable or empty.

        A successful read never clears ``degraded``."""
        limit = 20 if limit is None else int(limit)
        try:
            keys = self._store([["HKEYS", self._k("events")]])[0] or []
            seqs = sorted(
                {s for s in (_safe_int(k) for k in keys) if s is not None},
                reverse=True,
            )[: max(limit, 0)]
            if seqs:
                vals = self._store([
                    ["HMGET", self._k("events"), *[str(s) for s in sorted(seqs)]]
                ])[0] or []
                out = [e for e in (parse_event(v) for v in vals) if e is not None]
                out.sort(key=lambda e: e.seq)
                return out
        except SoulUnavailable as e:
            self._degrade(str(e))
        return self._events[-limit:] if limit > 0 else []

    def events(self, seqs) -> list:
        """Stored events for the given seqs (oldest first), straight from the
        store -- including events a rollback erased from the local disk.
        Missing seqs are simply absent; [] if the store is unavailable.

        A successful read never clears ``degraded``."""
        try:
            return self._stored_events(seqs)
        except SoulUnavailable as e:
            self._degrade(str(e))
            return []

    def restores(self) -> list:
        """Rollback records, oldest first; [] if the store is unavailable.

        A successful read never clears ``degraded``."""
        try:
            vals = self._store([
                ["LRANGE", self._k("restores"), "0", "-1"]
            ])[0] or []
        except SoulUnavailable as e:
            self._degrade(str(e))
            return []
        out = []
        for v in vals:
            try:
                rec = json.loads(v)
            except ValueError:
                continue
            if isinstance(rec, dict):
                out.append(rec)
        return out

    # -- idempotent actions + documents (see actions.py) -------------------------

    def once(self, key, meta=None) -> Action:
        """The idempotent action guard: claim ``key`` in the durable ledger.

        ``with soul.once(k) as act:`` -- run the side effect only when
        ``act.should_run`` is True, then ``act.done(result)`` (or
        ``act.fail(error)``). A ``done`` record can never run again, even
        after a checkpoint restore: the ledger lives only in the store.
        Fails closed (``should_run`` False, status ``unavailable``) when
        the store is unreachable or the soul is degraded. Raises ValueError
        for a key that is not path-safe ([A-Za-z0-9_.:-]{1,128}).
        """
        return _once_impl(self, key, meta)

    def actions(self) -> list:
        """All action-ledger records, oldest first; [] when unavailable."""
        return _actions_impl(self)

    def get_doc(self, name):
        """A small JSON document by name, or None when missing/unavailable."""
        return _get_doc_impl(self, name)

    def put_doc(self, name, value) -> bool:
        """Store a small JSON document; False when the store is unavailable."""
        return _put_doc_impl(self, name, value)


    # -- reconcile -----------------------------------------------------------------

    def _reconcile(self) -> ReconcileResult:
        self._reload()
        events = self._events
        L = events[-1].seq if events else None
        self._seen_soul_seq = None
        self._seen_seq_val = None

        seq_val, hash_keys, heartbeat_ts = self._store([
            ["GET", self._k("seq")],
            ["HKEYS", self._k("events")],
            ["GET", self._k("heartbeat")],
        ])

        seq_int = _safe_int(seq_val)
        self._seen_seq_val = seq_val
        hash_seqs = sorted({s for s in (_safe_int(k) for k in (hash_keys or []))
                            if s is not None})
        hash_max = hash_seqs[-1] if hash_seqs else None
        min_held = hash_seqs[0] if hash_seqs else None
        # The store's effective max seq is robust to a failed `SET seq`
        # (HSETNX applied, SET not): max of the seq key and the highest
        # stored event. The hash is the write-once truth; the seq key only
        # matters when the hash is empty.
        N = max((x for x in (hash_max, seq_int) if x is not None), default=None)
        self._seen_soul_seq = N

        # Pending rollback? (crash during a previous rollback handling;
        # invariant 4 -- resume it idempotently instead of re-classifying.)
        rd_index = None
        for i in range(len(events) - 1, -1, -1):
            if events[i].kind == RD_KIND:
                rd_index = i
                break
        if rd_index is not None and N is not None:
            # (an empty/wiped store can't hold a half-handled rollback:
            #  handling only starts against a non-empty store -> RESYNC)
            rd = events[rd_index]
            R = rd.data.get("restore_id") or ""
            if R:
                # Never resume the *detection steps* of a rollback that
                # newer store history supersedes: once the store is past
                # rd.seq, steps (b) rd-stored and (c) the restores record
                # have completed (only a completed handling lets record()
                # mirror above rd.seq), and re-doing them would re-insert
                # a pruned rd, regress the seq key and re-announce old
                # news -- masking the rollback that actually just
                # happened. Deciding this by timestamps is unreliable:
                # clocks can skew backwards. Fork copies (step d) are the
                # exception: they land ABOVE rd.seq one at a time, so the
                # store being ahead does not mean every original was
                # copied.
                superseded = N is not None and N > rd.seq
                # A pruned rd (below the store's held window) counts as
                # stored: it was HSETNX'd once and only event_cap pruning
                # removed it.
                rd_stored = (
                    (min_held is not None and rd.seq < min_held)
                    or self._event_stored(rd.seq)
                )
                reported = self._restore_reported(R)
                need_copies = False
                if rd.data.get("diverged") and (hash_max is None or L >= hash_max):
                    _, _, originals = self._fork_structure(rd_index, min_held)
                    copied = {e.data.get("origin_id") for e in events[rd_index + 1:]}
                    if any(o.id not in copied for o in originals):
                        need_copies = True
                resume = need_copies or (
                    not superseded and ((not rd_stored) or (not reported))
                )
                if resume:
                    return self._resume_rollback(
                        rd, rd_index, R, rd_stored, reported, L, N, hash_max,
                        min_held,
                    )

        # ---- the contract's classification table ----
        if L is None and N is None:
            self._finish()
            return ReconcileResult(kind=KIND_NEWBORN)

        if L is None:
            # body wiped / new body, soul exists: lost = everything still held
            lost = self._stored_events(hash_seqs)
            return self._handle_rollback(
                KIND_REINCARNATED, L=None, N=N, hash_max=hash_max,
                store_head_id=self._store_head_id(hash_max),
                lost=lost, lost_from=(lost[0].seq if lost else 1), lost_to=N or 0,
                divergent=[], diverged=False,
            )

        if N is None:
            # local history exists, store holds nothing: push everything up
            self._finish()
            return ReconcileResult(kind=KIND_RESYNC, local_seq=L, soul_seq=None)

        store_head_id = self._store_head_id(hash_max)
        cmp = min(L, hash_max if hash_max is not None else N)
        local_by_seq = {e.seq: e for e in events}

        # Compare event ids at the highest seq both sides should share
        # (invariant 5). One HGET short-circuits the common case.
        se = parse_event(self._store([
            ["HGET", self._k("events"), str(cmp)]
        ])[0])
        le = local_by_seq.get(cmp)
        if le is not None and (se is None or se.id == le.id):
            # `se is None` means the store no longer holds cmp: common
            # history only when it sits below the store's pruned window.
            # A hole inside the window is a seq the machine's own timeline
            # never had stored (fork originals above the store's old max),
            # so we must walk down instead of assuming common history.
            if se is None and (
                (min_held is not None and cmp >= min_held) or not self._confirmed(cmp)
            ):
                cands = [e.seq for e in reversed(events) if e.seq < cmp]
                C, matched = self._walk(cands, local_by_seq, min_held)
            else:
                C, matched = cmp, True
        else:
            cands = [e.seq for e in reversed(events) if e.seq < cmp]
            C, matched = self._walk(cands, local_by_seq, min_held)

        if matched and C == cmp:
            if L == N:
                self._finish()
                return ReconcileResult(
                    kind=KIND_COLD_WAKE, local_seq=L, soul_seq=N,
                    asleep_for=self._asleep_for(heartbeat_ts),
                )
            if L < N:
                lost = self._stored_events(range(L + 1, N + 1))
                return self._handle_rollback(
                    KIND_ROLLED_BACK, L=L, N=N, hash_max=hash_max,
                    store_head_id=store_head_id,
                    lost=lost, lost_from=L + 1, lost_to=N,
                    divergent=[], diverged=False,
                )
            # L > N, same event at N: plain RESYNC (never a rollback alarm)
            self._finish()
            return ReconcileResult(kind=KIND_RESYNC, local_seq=L, soul_seq=N)

        # Timelines forked: ids differ at the shared head. Find the last
        # common seq; store-only events after it are lost, local-only events
        # after it are divergent and will be re-recorded under new seqs.
        lost = self._stored_events(range(C + 1, N + 1))
        divergent = [e for e in events if e.seq > C]
        return self._handle_rollback(
            KIND_ROLLED_BACK, L=L, N=N, hash_max=hash_max,
            store_head_id=store_head_id,
            lost=lost, lost_from=C + 1, lost_to=N,
            divergent=divergent, diverged=True,
        )

    # -- rollback handling -----------------------------------------------------------

    def _handle_rollback(self, kind, *, L, N, hash_max, store_head_id, lost,
                         lost_from, lost_to, divergent, diverged, resume=None):
        lost_kinds = [e.kind for e in lost]

        if resume is None:
            local_head_id = self._events[-1].id if self._events else None
            R = _restore_id(self.name, local_head_id, store_head_id)
            # seq = max(local, store) + 1: above every seq the store has
            # ever held (invariant 1) and never colliding with a local seq
            # (a fork can have the local timeline ahead of the store's).
            rd = Event(
                seq=max(L or 0, N or 0) + 1,
                id=uuid.uuid4().hex,
                ts=_iso(self.clock()),
                boot_id=self.boot_id,
                kind=RD_KIND,
                data={
                    "restore_id": R,
                    "lost_from": int(lost_from),
                    "lost_to": int(lost_to),
                    "lost_count": len(lost),
                    "lost_kinds": lost_kinds,
                    "diverged": bool(diverged),
                },
            )
            # (a) LOCAL FIRST: the journal line doubles as the durable memo
            # of restore_id, so any crash after this resumes deterministically.
            self._append_local(rd)
            rd_stored = False
        else:
            rd = resume["rd"]
            R = rd.data["restore_id"]
            rd_stored = resume["rd_stored"]
        detected_at = rd.ts

        # (b) mirror the rollback_detected event to the store (write-once),
        # then advance the seq key monotonically (rd.seq is above every seq
        # the store has ever held, so this can only move it forward).
        if not rd_stored:
            self._store([
                ["HSETNX", self._k("events"), str(rd.seq), dumps_event(rd)],
            ])
            self._set_seq(rd.seq)

        # (c) the restores record, exactly once: scan the list first (the
        # authoritative dedupe), then RPUSH + SADD together. A torn pipeline
        # (RPUSH applied, SADD not) still yields exactly one record.
        reported = resume["reported"] if resume else self._restore_reported(R)
        new_detection = not reported
        if not reported:
            rec = {
                "restore_id": R,
                "detected_at": detected_at,
                "from_seq": int(lost_from),
                "to_seq": int(lost_to),
                "lost_kinds": lost_kinds,
                "diverged": bool(diverged),
            }
            self._store([
                ["RPUSH", self._k("restores"),
                 json.dumps(rec, separators=(",", ":"))],
                ["SADD", self._k("restore_ids"), R],
            ])

        # Re-record forked local events under new seqs (above the store's
        # max) with origin_seq/origin_id, so nothing local is silently
        # dropped. Copies land local-first + store, exactly like record().
        # A copy may already exist locally from a crashed attempt whose
        # store write never landed: ensure it is actually IN the store
        # (HSETNX + id compare) instead of assuming, or the first copy of
        # a fork would be lost forever while later copies land above it.
        for orig in divergent:
            copy = next(
                (e for e in self._events
                 if e.data.get("origin_id") == orig.id),
                None,
            )
            if copy is None:
                copy = Event(
                    seq=self.seq + 1,
                    id=uuid.uuid4().hex,
                    ts=_iso(self.clock()),
                    boot_id=self.boot_id,
                    kind=orig.kind,
                    data={**orig.data, "origin_seq": orig.seq,
                          "origin_id": orig.id},
                )
                self._append_local(copy)
            try:
                stored_ok = self._mirror_event(copy)
            except SoulUnavailable:
                raise  # the caller (reconcile) turns this into DEGRADED
            if not stored_ok:
                # Ultra-rare: another event already took this copy's seq
                # (its local write survived a crash on a timeline that was
                # later forked again). Re-copy at a fresh seq so the
                # original's content is never dropped.
                copy2 = Event(
                    seq=self.seq + 1,
                    id=uuid.uuid4().hex,
                    ts=_iso(self.clock()),
                    boot_id=self.boot_id,
                    kind=orig.kind,
                    data={**orig.data, "origin_seq": orig.seq,
                          "origin_id": orig.id},
                )
                self._append_local(copy2)
                self._mirror_event(copy2)

        self._finish()
        return ReconcileResult(
            kind=kind, local_seq=L, soul_seq=N, lost_events=list(lost),
            diverged=diverged, divergent_local_events=list(divergent),
            asleep_for=None, restore_id=R, detected_at=detected_at,
            new_detection=new_detection, error=None,
        )

    def _resume_rollback(self, rd, rd_index, R, rd_stored, reported, L, N,
                         hash_max, min_held=None):
        kind = KIND_REINCARNATED if rd_index == 0 else KIND_ROLLED_BACK
        lost_from = int(rd.data.get("lost_from", 1))
        lost_to = int(rd.data.get("lost_to", N or 0))
        lost = self._stored_events(range(lost_from, lost_to + 1))
        divergent = []
        if rd.data.get("diverged"):
            _, _, divergent = self._fork_structure(rd_index, min_held)
        return self._handle_rollback(
            kind, L=L, N=N, hash_max=hash_max, store_head_id=None,
            lost=lost, lost_from=lost_from, lost_to=lost_to,
            divergent=divergent, diverged=bool(rd.data.get("diverged")),
            resume={"rd": rd, "rd_stored": rd_stored, "reported": reported},
        )

    # -- helpers ----------------------------------------------------------------------

    def _walk(self, cands, local_by_seq, min_held=None):
        """Walk candidate seqs (descending) until local and store agree on
        the event id at the same seq. A seq the store no longer holds counts
        as common history only below its held window (pruned); a hole inside
        the window is a seq never stored on this machine's timeline, so the
        walk keeps going down. Returns (last_common_seq, matched)."""
        if not cands:
            return 0, False
        vals = self._store([
            ["HMGET", self._k("events"), *[str(s) for s in cands]]
        ])[0] or []
        for s, raw in zip(cands, vals):
            le = local_by_seq.get(s)
            if le is None:
                continue
            se = parse_event(raw)
            if se is None:
                if (min_held is None or s < min_held) and self._confirmed(s):
                    return s, True  # confirmed once, pruned below the window
                continue  # never stored on this timeline: keep walking down
            if se.id == le.id:
                return s, True
        return 0, False

    def _fork_structure(self, rd_index, min_held=None):
        """Recompute (last_common_seq, matched, local_events_after_it) for the
        events written before a pending rollback_detected event."""
        before = self._events[:rd_index]
        if not before:
            return 0, False, []
        local_by_seq = {e.seq: e for e in before}
        cands = [e.seq for e in reversed(before)]
        C, matched = self._walk(cands, local_by_seq, min_held)
        if not matched:
            C = 0
        return C, matched, [e for e in before if e.seq > C]

    def _stored_events(self, seqs):
        seqs = sorted({int(s) for s in seqs})
        if not seqs:
            return []
        vals = self._store([
            ["HMGET", self._k("events"), *[str(s) for s in seqs]]
        ])[0] or []
        out = [e for e in (parse_event(v) for v in vals) if e is not None]
        out.sort(key=lambda e: e.seq)
        return out

    def _store_head_id(self, hash_max):
        if hash_max is None:
            return None
        se = parse_event(self._store([
            ["HGET", self._k("events"), str(hash_max)]
        ])[0])
        return se.id if se else None

    def _event_stored(self, seq) -> bool:
        return self._store([
            ["HGET", self._k("events"), str(seq)]
        ])[0] is not None

    def _restore_reported(self, R) -> bool:
        vals = self._store([
            ["LRANGE", self._k("restores"), "0", "-1"]
        ])[0] or []
        for v in vals:
            try:
                rec = json.loads(v)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("restore_id") == R:
                return True
        return False

    def _asleep_for(self, heartbeat_ts):
        then = _parse_iso(heartbeat_ts)
        if then is None:
            return None
        return max(0.0, float(self.clock()) - then)

    def _finish(self):
        """End of every successful reconcile: push every local event the
        store is missing (write-once), update boot + heartbeat, prune to
        event_cap. Only this pruning ever deletes store events.

        Missing means a hole at any seq, not just above the store's max:
        a crash can leave an event durable locally with its store write
        lost (degraded recording, a torn copy re-record), and skipping
        holes would lose it forever once later events land above it.

        Never hole-filled (each would corrupt external history):
          * any seq below the store's held window (``min_held``): it was
            pruned, so re-pushing it would resurrect it, and a crash mid-push
            would lower ``min_held`` so a later plain rollback reads the
            pruned range as holes, i.e. a false fork. Checked for EVERY
            event: degraded recording is local-only and lands above the
            store's max, so a legitimate unsynced event is never below it.
          * any event whose id is the ``origin_id`` of a local copy: it sat
            on an abandoned fork branch and is preserved via that copy.
            The skip requires the copy to ACTUALLY exist -- a crash after
            the local ``rollback_detected`` but before the copies were
            written, followed by e.g. a store wipe, reaches ``_finish``
            with no copies at all; skipping the originals by position
            (``seq >= lost_from`` of any diverged rd) would drop them
            from external memory forever. When handling completed, the
            copies exist locally, so this is behaviour-identical there.
        """
        keys = self._store([["HKEYS", self._k("events")]])[0] or []
        seqs = {s for s in (_safe_int(k) for k in keys) if s is not None}
        hash_max = max(seqs) if seqs else None
        min_held = min(seqs) if seqs else None
        copied_ids = set()
        for e in self._events:
            data = e.data if isinstance(e.data, dict) else {}
            if data.get("origin_id"):
                copied_ids.add(data["origin_id"])
        missing = []
        for e in self._events:
            if e.seq in seqs:
                continue  # write-once: never try to touch an occupied seq
            if min_held is not None and e.seq < min_held:
                continue  # below the held window: never resurrect (an
                #           unconfirmed one there was copied as divergent)
            if e.id in copied_ids:
                continue  # abandoned fork branch, preserved via its copy
            missing.append(e)
        head = self._events[-1].seq if self._events else 0
        seq_int = _safe_int(self._seen_seq_val)
        # self-heal a missing or stale seq key (e.g. HSETNX applied but
        # `SET seq` failed): a missing key must also count as stale, or it
        # would stay None forever. The value never moves backwards.
        stale = head > 0 and (seq_int is None or seq_int < head)
        if missing or stale:
            cmds = [["HSETNX", self._k("events"), str(e.seq), dumps_event(e)]
                    for e in missing]
            cmds.append(["SET", self._k("seq"),
                         str(max(head, seq_int or 0))])
            self._store(cmds)
        self._store([
            ["SET", self._k("boot"), self.boot_id],
            ["SET", self._k("heartbeat"), _iso(self.clock())],
        ])
        if seqs or missing:
            all_seqs = seqs | {e.seq for e in missing}
            top = max(all_seqs)
            prune = sorted(s for s in all_seqs if top - s >= self.event_cap)
            if prune:
                self._store([
                    ["HDEL", self._k("events"), *[str(s) for s in prune]]
                ])
        # The end of every successful reconcile: the timelines are in sync,
        # so everything local is confirmed (or represented by copies).
        if self._events:
            self._set_synced(self._events[-1].seq)
        self._needs_reconcile = False
        self._revive()

    # -- local writes / degraded state --------------------------------------------

    def _mirror_event(self, ev: Event) -> bool:
        """Mirror one already-durable local event to the store (write-once).

        Returns True when the event is in the store hash under its own seq
        (freshly HSETNX'd, or an idempotent re-mirror of the same event),
        False when a *different* event occupies the seq (a fork) -- or when
        the store's event hash is empty (wiped; the seq key alone proves
        nothing), so the event is never written alone into a store that
        forgot our earlier history. The seq key is only advanced after a
        successful HSETNX, and never backwards: a collision must not
        regress it (the next reconcile classifies the fork instead).
        Raises SoulUnavailable on a store failure, after which the event
        may or may not be stored -- _finish re-checks.
        """
        if ev.seq > 1:
            held = self._store([["HLEN", self._k("events")]])[0]
            if not held:
                # The store's event hash is empty -- a full wipe, or a
                # partial one that left the `seq` key behind (which used to
                # bypass this guard: the key looked alive while every
                # confirmed event was gone). The seq key proves nothing:
                # writing just this event would make the store look pruned
                # below it and strand our earlier history. Report it like a
                # collision so the caller reconciles (RESYNC).
                return False
        created, cur = self._store([
            ["HSETNX", self._k("events"), str(ev.seq), dumps_event(ev)],
            ["GET", self._k("seq")],
        ])
        if created == 1:
            if cur is None or ev.seq > (_safe_int(cur) or 0):
                self._store([["SET", self._k("seq"), str(ev.seq)]])
            return True
        stored = parse_event(self._store([
            ["HGET", self._k("events"), str(ev.seq)]
        ])[0])
        return stored is not None and stored.id == ev.id

    def _set_seq(self, value: int) -> None:
        """Advance the store's seq key, monotonically: never backwards."""
        cur = _safe_int(self._store([["GET", self._k("seq")]])[0])
        if cur is None or value > cur:
            self._store([["SET", self._k("seq"), str(value)]])

    def _append_local(self, ev: Event) -> None:
        if self._synced is None:
            # No watermark yet: a brand-new history (nothing durable -> 0) or
            # a legacy directory from before the watermark existed. Freeze
            # the legacy assumption at the CURRENT seq -- everything up to
            # here was confirmed -- so events appended from now on count as
            # unconfirmed and can never be mistaken for pruned common
            # history (which would silently drop them from external memory).
            self._set_synced(self.seq)
        append_journal(self.local_dir, ev)
        write_seq_file(self.local_dir, ev.seq)
        self._events.append(ev)

    def _reload(self) -> None:
        self._events = read_journal(self.local_dir)
        self._synced = read_synced_file(self.local_dir)
        if self._synced is not None and self._synced > self.seq:
            # A torn/truncated journal left the watermark AHEAD of the last
            # valid local seq. Left as is, every future append would inherit
            # a confirmation it never had (the events the watermark counted
            # are gone), and a degraded event below it could be read as
            # pruned common history and silently dropped. Clamp to the
            # journal's real head and persist BEFORE the next append, or a
            # crash in between would reboot on the stale file and re-open
            # the same hole for the event just appended.
            clamped = self.seq
            try:
                write_synced_file(self.local_dir, clamped)
            except OSError:
                pass  # best effort: re-clamped identically on every boot
            self._synced = clamped

    def _confirmed(self, seq) -> bool:
        """Was the local event at `seq` ever confirmed in the store?

        A seq the store no longer holds is pruned COMMON history only if it
        was confirmed; otherwise it was recorded locally (degraded, on a
        rolled-back body) and never reached the store, even though it may sit
        below the store's held window. Treating it as pruned would drop it."""
        return self._synced is None or seq <= self._synced

    def _set_synced(self, seq: int) -> None:
        if self._synced is not None and seq == self._synced:
            return
        write_synced_file(self.local_dir, seq)
        self._synced = int(seq)

    def _store(self, cmds):
        return self.store.pipeline(cmds)

    def _degrade(self, msg) -> None:
        self.degraded = True
        self.degraded_error = msg

    def _revive(self) -> None:
        self.degraded = False
        self.degraded_error = None

    def _degraded_result(self, error) -> ReconcileResult:
        # A failed reconcile means the timelines are unconfirmed: record()
        # must stay local-only until a successful reconcile/retry.
        self._degrade(error)
        self._needs_reconcile = True
        return ReconcileResult(
            kind=KIND_DEGRADED,
            local_seq=self._events[-1].seq if self._events else None,
            soul_seq=self._seen_soul_seq,
            error=error,
        )
