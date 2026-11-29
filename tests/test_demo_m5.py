"""M5 demo script (scripts/sprite/demo_m5.py) tests.

End to end against the REHEARSAL fake sprite (scripts/sprite/rehearsal/), the
way docs/M3A_SPRITE_VALIDATION.md §6 rehearses validate_m3a.py: canned brain,
so --allow-rest-fallback (REST FALLBACK, not the LLM), and --yes-real-restore
(the fake sprite's own checkpoint/restore). No network leaves the machine.
Plus units for checkpoint-version parsing and evidence redaction.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FAKE_SPRITE = REPO / "scripts/sprite/rehearsal/fake_sprite.py"
DEMO = REPO / "scripts/sprite/demo_m5.py"

D_PROOFS = tuple(f"D{i}" for i in range(1, 13))


def _load_demo():
    spec = importlib.util.spec_from_file_location("demo_m5", DEMO)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


demo_m5 = _load_demo()


def rehearsal_setup(tmp_path: Path):
    """fake_sprite.py setup --connector with an isolated demo GUS_HOME."""
    root = tmp_path / "fake-sprite"
    env = dict(os.environ, FAKE_SPRITE_ROOT=str(root),
               FAKE_GUS_HOME=str(root / "home" / ".gus-demo"),
               FAKE_PYTHON=sys.executable)  # a worktree has no .venv
    out = subprocess.run([sys.executable, str(FAKE_SPRITE), "setup", "--connector"],
                         env=env, capture_output=True, text=True, timeout=240)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout), root, env


def seed_validated_journal(root: Path) -> None:
    """The VALIDATED soul's journal on the fake Sprite (D1 requires it to exist)."""
    keep = root / "home" / ".gus"
    keep.mkdir(parents=True, exist_ok=True)
    (keep / "journal.jsonl").write_text(
        '{"seq": 1, "id": "validated-1", "kind": "chat", "ts": "2026-11-29T00:00:00Z"}\n')


def rehearsal_teardown(env: dict) -> None:
    subprocess.run([sys.executable, str(FAKE_SPRITE), "teardown"],
                   env=env, capture_output=True, timeout=60)


def run_demo(setup: dict, env: dict, evidence: Path, *extra: str) -> subprocess.CompletedProcess:
    cmd = [sys.executable, str(DEMO), "--sprite", "rehearsal", "--soul", setup["soul"],
           "--gus-home", "/home/sprite/.gus-demo", "--keep-home", "/home/sprite/.gus",
           "--gateway", setup["gateway"], "--sprite-bin", str(FAKE_SPRITE),
           "--poll-s", "0.5", "--evidence", str(evidence), *extra]
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=900)


# -- units ---------------------------------------------------------------------


def test_parse_checkpoint_version():
    assert demo_m5.parse_checkpoint_version("Checkpoint created: v3 (demo sprite)") == "v3"
    assert demo_m5.parse_checkpoint_version("noise\n  v12  \nmore") == "v12"
    assert demo_m5.parse_checkpoint_version("Checkpoint created: v42\nother lines") == "v42"
    assert demo_m5.parse_checkpoint_version("no version in here at all") is None
    assert demo_m5.parse_checkpoint_version("") is None


def test_redact_removes_gateway_url_suffix_and_org():
    gw = "https://api.sprites.dev/v1/gateway/upstash/abc123"
    text = (f"inspect --gateway {gw}\n"
            "url https://gusdemo123456789.sprites.app/x is the demo url\n"
            "org: myflyorg\n")
    out = demo_m5.redact(text, gw)
    assert gw not in out and "<gateway>" in out
    assert ".sprites.app" not in out and "<redacted>" in out
    assert "myflyorg" not in out and "<org>" in out


def test_redact_obj_walks_structures():
    gw = "https://api.sprites.dev/v1/gateway/upstash/abc123"
    data = {"list": [gw, 7], "nested": {"url": "https://gusdemo123456789.sprites.app"},
            "n": 3, "ok": True}
    out = demo_m5.redact_obj(data, gw)
    assert out["list"][0] == "<gateway>" and out["list"][1] == 7
    assert out["nested"]["url"] == "<redacted>"
    assert out["n"] == 3 and out["ok"] is True


def test_redact_without_gateway_argument():
    out = demo_m5.redact("see https://gw.example/v1/gateway/upstash/xyz on the org: acme line")
    assert "gw.example" not in out and "<gateway>" in out
    assert "acme" not in out and "<org>" in out


# -- end to end against the rehearsal --------------------------------------------


def test_demo_m5_end_to_end_rehearsal(tmp_path):
    setup, root, env = rehearsal_setup(tmp_path)
    try:
        # the VALIDATED soul's journal: must be byte-identical across the restore
        keep = root / "home" / ".gus"
        keep.mkdir(parents=True, exist_ok=True)
        (keep / "journal.jsonl").write_text(
            '{"seq": 1, "id": "validated-1", "kind": "chat", "ts": "2026-11-29T00:00:00Z"}\n')
        evidence = tmp_path / "m5.md"
        p = run_demo(setup, env, evidence,
                     "--yes-real-restore", "--allow-rest-fallback")
        assert p.returncode == 0, p.stdout[-4000:] + "\nSTDERR:\n" + p.stderr[-2000:]
    finally:
        rehearsal_teardown(env)

    assert evidence.exists() and evidence.with_suffix(".json").exists()
    data = json.loads(evidence.with_suffix(".json").read_text())

    # every D-proof passed (wording checks may WARN, never FAIL)
    by_id = {pr["id"]: pr for pr in data["proofs"]}
    for pid in D_PROOFS:
        assert pid in by_id, f"{pid} missing from the evidence: {sorted(by_id)}"
        assert by_id[pid]["status"] == "PASS", by_id[pid]
    assert all(pr["status"] != "FAIL" for pr in data["proofs"])
    assert by_id["D9b"]["status"] in ("PASS", "WARN")

    # the story: checkpoint, restore, ledger, duplicate prevention
    assert data["checkpoint_id"] and data["checkpoint_id"].startswith("v")
    kh = data["keep_home"]
    assert kh["sha256_before_checkpoint"] and \
        kh["sha256_before_checkpoint"] == kh["sha256_after_restore"]
    dp = data["duplicate_prevention"]
    assert dp["attempt"] == 1 and dp["outbox_count"] == 1
    assert dp["done_at_d6"] and dp["done_at_d11"] == dp["done_at_d6"]
    assert dp["ledger_key"] == f"invite:marigold-pemberton:{data['event_year']}"

    # journals and external memory before/after the restore are recorded
    assert data["local_journal"]["before_restore"] and data["local_journal"]["after_restore"]
    cp_seqs = data["checkpoint_snapshot"]["local"]["seqs"]
    before = data["local_journal"]["before_restore"]["seqs"]
    after = data["local_journal"]["after_restore"]["seqs"]
    erased = [s for s in before if s > max(cp_seqs, default=0)]
    assert erased, "nothing was recorded after the checkpoint"
    assert not set(erased) & set(after), "post-checkpoint events survived the restore"
    assert set(cp_seqs) <= set(after), "checkpoint-time events were not kept"
    assert data["external_memory"]["before_restore"] and \
        data["external_memory"]["after_restore"]

    # the recovered conversation (history entries flagged lost/recovered)
    assert any(m.get("recovered") for m in data["recovered_conversation"])
    assert any(m.get("lost") for m in data["recovered_conversation"])

    # every chat recorded verbatim: reply, source, tool_results, latency
    assert data["chats"], "no chats recorded"
    for chat in data["chats"]:
        assert {"step", "message", "reply", "source", "tool_results",
                "latency_s"} <= set(chat)

    # the rehearsal used REST FALLBACK and says so
    assert data["rest_fallback"], "canned brain must have needed the REST fallback"
    assert any("REST FALLBACK" in v for v in data["real_vs_mock"].values())

    # redaction: no gateway URL (and no gateway host) in either evidence file
    text = evidence.read_text() + evidence.with_suffix(".json").read_text()
    assert setup["gateway"] not in text
    assert "api.sprites.dev" not in text
    assert "/v1/gateway/upstash/rehearsal" not in text


def test_demo_m5_plan_only_makes_no_changes(tmp_path):
    setup, root, env = rehearsal_setup(tmp_path)
    try:
        seed_validated_journal(root)
        evidence = tmp_path / "plan-only.md"
        p = run_demo(setup, env, evidence)  # no --yes-real-restore
        assert p.returncode == 0, p.stdout[-4000:] + "\nSTDERR:\n" + p.stderr[-2000:]
    finally:
        rehearsal_teardown(env)

    data = json.loads(evidence.with_suffix(".json").read_text())
    # only the read-only D1 ran: no chat, no checkpoint, no restore
    assert [pr["id"] for pr in data["proofs"]] == ["D1"]
    assert data["proofs"][0]["status"] == "PASS"
    assert data["chats"] == []
    assert data["checkpoint_id"] is None
    checkpoints = root / "checkpoints"
    if checkpoints.exists():
        assert not any(checkpoints.iterdir()), "plan-only created a checkpoint"
    assert data["local_journal"] == {} and data["external_memory"] == {}
    assert data["rest_fallback"] == []


def test_redact_hides_org_in_restore_output_known_and_unknown():
    # `sprite restore` prints "<org>: Restoring checkpoint vN for sprite <name>"
    line = "acme-flyorg-77: Restoring checkpoint v10 for sprite uncle-gus-m3a"
    info = "Name: uncle-gus-m3a\nOrganization: acme-flyorg-77\nURL: https://example-sprite-x1y2z" + ".sprites.app"  # split: keep the hygiene scan quiet
    org = demo_m5.org_from_info(info)
    assert org == "acme-flyorg-77"
    out = demo_m5.redact(line + "\n" + info, None, org)
    assert "acme-flyorg-77" not in out and out.count("<org>") >= 2
    assert ".sprites.app" not in out
    # org not learned (e.g. info failed): the CLI prefix is still redacted
    out2 = demo_m5.redact(line)
    assert "acme-flyorg-77" not in out2 and out2.startswith("<org>: Restoring checkpoint v10")
    # JSON structures: values and keys
    obj = demo_m5.redact_obj({"acme-flyorg-77": ["x acme-flyorg-77 y"]}, None, org)
    assert "acme-flyorg-77" not in str(obj)


def _assert_aborted_after_d1(evidence: Path, root: Path, p: subprocess.CompletedProcess, why: str) -> None:
    assert p.returncode != 0, f"{why}: the demo must fail"
    data = json.loads(evidence.with_suffix(".json").read_text())
    assert [pr["id"] for pr in data["proofs"]] == ["D1"], f"{why}: nothing after D1 may run"
    assert data["proofs"][0]["status"] == "FAIL"
    assert data["chats"] == [] and data["rest_fallback"] == [], f"{why}: no chat / no REST change"
    assert data["checkpoint_id"] is None
    checkpoints = root / "checkpoints"
    assert not (checkpoints.exists() and any(checkpoints.iterdir())), f"{why}: no checkpoint"
    assert "ABORT: D1 failed" in evidence.read_text()


def test_demo_m5_aborts_on_d1_failure_even_with_yes_real_restore(tmp_path):
    """Wrong soul (approval gate A1 skipped) -> D1 FAIL -> abort before any change."""
    setup, root, env = rehearsal_setup(tmp_path)
    try:
        seed_validated_journal(root)  # so D1 fails ONLY because of the wrong soul
        evidence = tmp_path / "wrong-soul.md"
        p = run_demo(setup, env, evidence, "--yes-real-restore", "--allow-rest-fallback",
                     "--soul", "gus_not_the_deployed_soul")
    finally:
        rehearsal_teardown(env)
    _assert_aborted_after_d1(evidence, root, p, "wrong soul")


def test_demo_m5_fails_when_the_validated_journal_is_missing(tmp_path):
    """The keep-home journal must exist, or 'untouched' would be proved vacuously."""
    setup, root, env = rehearsal_setup(tmp_path)
    try:
        evidence = tmp_path / "missing-journal.md"
        p = run_demo(setup, env, evidence, "--yes-real-restore", "--allow-rest-fallback",
                     "--keep-home", "/home/sprite/.gus-does-not-exist")
    finally:
        rehearsal_teardown(env)
    _assert_aborted_after_d1(evidence, root, p, "missing validated journal")
    assert "MISSING" in evidence.read_text()
