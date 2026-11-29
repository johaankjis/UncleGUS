"""M3B: planning, invitations through the once() ledger, permanent rollback
history, and the rollback -> never-resend sequence (simulated checkpoint
restore of the local journal; external memory, the FakeRedis store file
OUTSIDE GUS_HOME, survives -- exactly like on a Sprite)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from gus.config import Config
from gus.mailer import MailRefused, MockMailer, ResendMailer, make_mailer
from gus.memory import Memory
from gus.plan import mask_email, slugify
from spritesoul import FakeRedis
from tests.conftest import make_client, make_config


def _boot(cfg, **kw):
    client = make_client(cfg, **kw)
    client.__enter__()
    return client


def _stop(client):
    client.__exit__(None, None, None)


def _add_guest(client, name, email=None, dish=None):
    r = client.post("/api/plan/guests",
                    json={"name": name, "email": email, "dish": dish})
    assert r.status_code == 201, r.text
    return r.json()


def _store_docs(cfg: Config) -> dict:
    raw = json.loads(Path(cfg.store_file).read_text())
    return raw["keys"].get(f"soul:gus:docs", {})


def _outbox(cfg: Config) -> list:
    doc = json.loads(_store_docs(cfg).get("outbox") or "null") or {}
    return doc.get("messages", [])


def _ledger(cfg: Config) -> dict:
    return json.loads(json.dumps(
        {k: json.loads(v) for k, v in
         json.loads(Path(cfg.store_file).read_text())["keys"]
         .get("soul:gus:actions", {}).items()}
    ))


def _checkpoint(cfg, tmp_path: Path) -> Path:
    snap = tmp_path / "checkpoint"
    shutil.copytree(cfg.home, snap)
    return snap


def _restore(cfg, snap: Path) -> None:
    shutil.rmtree(cfg.home)
    shutil.copytree(snap, cfg.home)


# -- the plan REST API -----------------------------------------------------------


def test_plan_crud_and_masking(tmp_path):
    cfg = make_config(tmp_path)
    client = _boot(cfg)
    try:
        assert client.get("/api/plan").json()["guests"] == []
        state = client.get("/api/state").json()
        assert state["plan"]["guests"] == []
        assert state["plan"]["delivery"] == "mock"
        assert state["plan"]["event_year"] == 2026

        view = _add_guest(client, "Aunt Lisa", "Lisa@Example.COM", "pecan pie")
        guest = view["guests"][0]
        assert guest["id"] == "aunt-lisa"
        assert guest["name"] == "Aunt Lisa"
        assert guest["email"] == "l***@example.com"  # masked, never full
        assert guest["dish"] == "pecan pie"
        assert guest["invite"] is None

        # the stored document keeps the full (lowercased) address server-side
        doc = json.loads(_store_docs(cfg)["plan"])
        assert doc["guests"][0]["email"] == "lisa@example.com"

        # duplicate name gets a unique slug, not an overwrite
        view = _add_guest(client, "Aunt Lisa")
        assert [g["id"] for g in view["guests"]] == ["aunt-lisa", "aunt-lisa-2"]

        # assign by id
        r = client.post("/api/plan/dishes",
                        json={"guest_id": "aunt-lisa-2", "dish": "gravy"})
        assert r.status_code == 200
        assert r.json()["guests"][1]["dish"] == "gravy"

        # unknown guest -> 404; the ledger is never part of the plan doc
        assert client.post("/api/plan/dishes",
                           json={"guest_id": "nobody", "dish": "x"}).status_code == 404
        assert client.delete("/api/plan/guests/nobody").status_code == 404

        # remove
        r = client.delete("/api/plan/guests/aunt-lisa-2")
        assert r.status_code == 200
        assert [g["name"] for g in r.json()["guests"]] == ["Aunt Lisa"]

        # the plan is really in /api/state too
        state = client.get("/api/state").json()
        assert [g["id"] for g in state["plan"]["guests"]] == ["aunt-lisa"]
    finally:
        _stop(client)


def test_plan_validation_and_cap(tmp_path):
    cfg = make_config(tmp_path)
    client = _boot(cfg)
    try:
        # name validation: empty and >60 -> 422; whitespace trimmed
        assert client.post("/api/plan/guests", json={"name": "   "}).status_code == 422
        assert client.post("/api/plan/guests",
                          json={"name": "x" * 61}).status_code == 422
        view = _add_guest(client, "  Bob  ")
        assert view["guests"][0]["name"] == "Bob"

        # email format -> 422; dish >60 -> 422
        assert client.post("/api/plan/guests",
                           json={"name": "X", "email": "not-an-email"}).status_code == 422
        assert client.post("/api/plan/guests",
                          json={"name": "X", "dish": "y" * 61}).status_code == 422

        # the guest cap: 30 -> 409, and the journal is not written for it
        for i in range(29):
            _add_guest(client, f"Guest {i}")
        r = client.post("/api/plan/guests", json={"name": "One too many"})
        assert r.status_code == 409
        assert len(client.get("/api/plan").json()["guests"]) == 30
    finally:
        _stop(client)


def test_slugify_and_mask_email_units():
    assert slugify("Aunt Lisa!") == "aunt-lisa"
    assert slugify("  Çousin Grég  ") == "ousin-gr-g"  # non-ascii chars collapse
    assert slugify("!!!") == "guest"
    assert len(slugify("x" * 100)) == 40
    assert mask_email("lisa@example.com") == "l***@example.com"
    assert mask_email("a@b.co") == "a***@b.co"
    assert mask_email(None) is None
    assert mask_email("") is None


def test_degraded_memory_refuses_plan_changes_with_503(tmp_path):
    cfg = make_config(tmp_path)
    memory = Memory(cfg, store=FakeRedis(fail_after=0))  # the store is down
    client = make_client(cfg, memory=memory)
    with client:
        assert client.get("/api/state").json()["degraded"] is True
        r = client.post("/api/plan/guests", json={"name": "Aunt Lisa"})
        assert r.status_code == 503
        r = client.post("/api/invites/send")
        assert r.status_code == 503
        assert client.get("/api/plan").json()["guests"] == []  # honest empty


# -- invitations through the ledger --------------------------------------------------


def test_invites_skip_send_already_done(tmp_path):
    cfg = make_config(tmp_path)
    client = _boot(cfg)
    try:
        _add_guest(client, "Aunt Lisa", "lisa@example.com")
        _add_guest(client, "No-Email Ned")
        _add_guest(client, "Ray", "ray@example.com")

        r = client.post("/api/invites/send")
        assert r.status_code == 200
        body = r.json()
        assert body["delivery"] == "mock"
        by_id = {x["guest_id"]: x for x in body["results"]}
        assert by_id["aunt-lisa"]["status"] == "sent"
        assert by_id["no-email-ned"]["status"] == "skipped"
        assert by_id["ray"]["status"] == "sent"
        assert len(_outbox(cfg)) == 2  # exactly one mail per emailed guest

        # the invite status shows up in the plan view (/api/state.plan)
        state = client.get("/api/state").json()
        lisa = [g for g in state["plan"]["guests"] if g["id"] == "aunt-lisa"][0]
        assert lisa["invite"]["status"] == "done"
        assert lisa["invite"]["at"]

        # sending again: nothing new goes out
        r = client.post("/api/invites/send")
        by_id = {x["guest_id"]: x for x in r.json()["results"]}
        assert by_id["aunt-lisa"]["status"] == "already_done"
        assert by_id["aunt-lisa"]["at"] == lisa["invite"]["at"]
        assert len(_outbox(cfg)) == 2

        # GET /api/actions: the ledger, safe fields only
        actions = client.get("/api/actions").json()["actions"]
        keys = {a["key"] for a in actions}
        assert keys == {"invite:aunt-lisa:2026", "invite:ray:2026"}
        for a in actions:
            assert a["status"] == "done"
            assert a["result"]["delivery"] == "mock"
            assert a["result"]["message_id"].startswith("mock-")
    finally:
        _stop(client)


def test_rollback_never_resends_the_money_line(tmp_path):
    """The M3B test sequence: add a guest and send, simulate a checkpoint
    restore of the local journal, reconcile, send again -> already_done and
    the mock outbox still has exactly one entry."""
    cfg = make_config(tmp_path)
    client = _boot(cfg)
    _add_guest(client, "Aunt Lisa", "lisa@example.com")
    snap = _checkpoint(cfg, tmp_path)  # sprite checkpoint create

    r = client.post("/api/invites/send")
    assert [x["status"] for x in r.json()["results"]] == ["sent"]
    sent_at = r.json()["results"][0]["at"]
    assert len(_outbox(cfg)) == 1
    _stop(client)

    _restore(cfg, snap)  # sprite restore: the disk goes back in time

    client = _boot(cfg)  # fresh boot reconciles body vs soul
    try:
        state = client.get("/api/state").json()
        assert state["rollback"]["detected"] is True
        assert state["mood"] == "SHOOK"
        # the permanent history: one restore record, forever
        history = state["rollback_history"]
        assert len(history) == 1
        assert history[0]["restore_id"] == state["rollback"]["restore_id"]
        assert history[0]["lost_kinds"]  # the action_done + plan events were lost

        # the ledger survived the rollback: refuse to resend
        r = client.post("/api/invites/send")
        results = r.json()["results"]
        assert [x["status"] for x in results] == ["already_done"]
        assert results[0]["at"] == sent_at
        assert len(_outbox(cfg)) == 1  # the money assertion: NO second mail

        # the plan (external doc) survived too, with its invite status
        lisa = client.get("/api/plan").json()["guests"][0]
        assert lisa["name"] == "Aunt Lisa"
        assert lisa["invite"] == {"status": "done", "at": sent_at}
    finally:
        _stop(client)

    # and a plain restart after that never replays the rewind
    client = _boot(cfg)
    try:
        state = client.get("/api/state").json()
        assert state["rollback"]["detected"] is False
        assert state["memory"]["boot"] == "COLD_WAKE"
        assert len(state["rollback_history"]) == 1  # but history stays
    finally:
        _stop(client)


def test_history_marks_recovered_turns_permanently(tmp_path):
    cfg = make_config(tmp_path)
    client = _boot(cfg)
    client.post("/api/chat", json={"message": "Turkey or ham?"})
    snap = _checkpoint(cfg, tmp_path)
    client.post("/api/chat", json={"message": "Who is bringing the pie?"})
    _stop(client)

    _restore(cfg, snap)
    client = _boot(cfg)
    try:
        messages = client.get("/api/history").json()["messages"]
        by_text = {m["text"]: m for m in messages}
        # the erased turn is recovered (permanent marker + restore id) ...
        pie = by_text["Who is bringing the pie?"]
        assert pie["recovered"] is True
        state = client.get("/api/state").json()
        assert pie["restore_id"] == state["rollback_history"][-1]["restore_id"]
        # ... and also flagged lost by THIS session's detection
        assert pie["lost"] is True
        # the surviving turn is neither
        turkey = by_text["Turkey or ham?"]
        assert turkey["recovered"] is False and turkey["lost"] is False
    finally:
        _stop(client)

    # recovered is permanent: it survives later clean restarts, while `lost`
    # (this-session) fades
    client = _boot(cfg)
    try:
        messages = client.get("/api/history").json()["messages"]
        pie = [m for m in messages if m["text"] == "Who is bringing the pie?"][0]
        assert pie["recovered"] is True
        assert pie["lost"] is False
    finally:
        _stop(client)


# -- mailers -------------------------------------------------------------------------


def test_make_mailer_defaults_to_mock(tmp_path):
    cfg = make_config(tmp_path)  # no email env vars at all
    memory = Memory(cfg)
    mailer = make_mailer(cfg, memory)
    assert isinstance(mailer, MockMailer)
    assert cfg.delivery == "mock"


def test_delivery_needs_every_authorization_var(tmp_path):
    base = dict(email_mode="resend", email_authorized="yes-send-real-email",
                resend_gateway="https://gw", from_email="gus@example.com",
                email_allowlist=("@example.com",), mock_connectors=False)
    assert make_config(tmp_path, **base).delivery == "resend"
    # each missing piece alone falls back to mock
    for missing in ("email_mode", "email_authorized", "resend_gateway",
                    "from_email", "email_allowlist"):
        overrides = {k: v for k, v in base.items() if k != missing}
        if missing == "email_authorized":
            overrides["email_authorized"] = "nope"  # wrong token is no authorization
        elif missing == "email_allowlist":
            overrides["email_allowlist"] = ()
        assert make_config(tmp_path, **overrides).delivery == "mock", missing


def test_mock_connectors_always_forces_mock_mail(tmp_path, monkeypatch):
    """F1 safety guard: MOCK_CONNECTORS=1 wins over every real-email variable."""
    from gus.config import Config
    from gus.mailer import MockMailer, make_mailer

    armed = dict(email_mode="resend", email_authorized="yes-send-real-email",
                 resend_gateway="https://gw", from_email="gus@example.com",
                 email_allowlist=("@example.com",))
    assert make_config(tmp_path, **armed, mock_connectors=False).delivery == "resend"
    cfg = make_config(tmp_path, **armed, mock_connectors=True)
    assert cfg.delivery == "mock"
    assert isinstance(make_mailer(cfg, memory=None), MockMailer)

    # Same through the real env parsing path.
    for k, v in {"GUS_EMAIL_MODE": "resend", "GUS_EMAIL_AUTHORIZED": "yes-send-real-email",
                 "RESEND_GATEWAY": "https://gw", "GUS_FROM_EMAIL": "gus@example.com",
                 "GUS_EMAIL_ALLOWLIST": "@example.com", "GUS_HOME": str(tmp_path / "h")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("MOCK_CONNECTORS", "0")
    assert Config.from_env().delivery == "resend"
    monkeypatch.setenv("MOCK_CONNECTORS", "1")
    assert Config.from_env().delivery == "mock"


def test_resend_mailer_allowlist_and_request(tmp_path):
    import httpx

    cfg = make_config(tmp_path, email_mode="resend",
                      email_authorized="yes-send-real-email",
                      resend_gateway="https://gw.test",
                      from_email="Uncle Gus <gus@example.com>",
                      email_allowlist=("ray@example.com", "@family.test"),
                      mock_connectors=False)
    assert cfg.delivery == "resend"
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["payload"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"id": "re_123"})

    mailer = ResendMailer(cfg.resend_gateway, cfg.from_email, cfg.email_allowlist,
                          transport=httpx.MockTransport(handler))
    assert mailer.send("ray@example.com", "Dinner", "<p>hi</p>") == "re_123"
    assert seen["url"] == "https://gw.test/emails"
    assert seen["payload"] == {"from": "Uncle Gus <gus@example.com>",
                               "to": ["ray@example.com"], "subject": "Dinner",
                               "html": "<p>hi</p>"}
    assert seen["auth"] is None  # no API key on the wire: the gateway injects it
    # domain entries work too
    assert mailer.send("cousin@family.test", "Dinner", "<p>hi</p>")
    # anyone else is refused, and nothing was sent
    with pytest.raises(MailRefused, match="not on allowlist"):
        mailer.send("stranger@example.org", "Dinner", "<p>hi</p>")
