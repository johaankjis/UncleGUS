# M1 : Functional Foundation, API contract (FROZEN)

This is the contract between the backend (`gus/`) and the browser (`web/`) for milestone M1.
It is a strict subset of `07_STATE_API.md`; fields reserved for later milestones are present
with fixed placeholder values so the frontend never has to change shape later.
Do not change this file without the manager's sign off.

## Scope

In: FastAPI app, real CPU/memory/disk sensors, mood engine with hysteresis, Ollama compatible chat
with canned fallback, browser chat UI with live vitals and mood.
Out (later milestones): `spritesoul`, Redis, rollback detection, `once()`, email, Pushover,
tools/actions, checkpoint restore, 3D room, family agents.

## Ownership (no overlapping edits)

| Path | Owner |
|---|---|
| `gus/`, `tests/`, `requirements.txt`, `requirements-dev.txt`, `pytest.ini` | Backend worker |
| `web/` (including `web/tests/`) | Frontend worker |
| `README.md`, `docs/`, `scripts/`, `.gitignore`, `AGENTS.md`, `CLAUDE.md` | Manager |

## Run

```bash
uvicorn gus.main:app --host 0.0.0.0 --port 8080
```

One process. It serves `web/` at `/` (static, `index.html` default) and the API at `/api/*`.
`web/` is located relative to the repo root (`<repo>/web`), not the working directory.
If `web/` is missing the API still runs.

## Configuration (env vars, all optional)

| Var | Default | Meaning |
|---|---|---|
| `GUS_HOME` | `~/.gus` | Local state dir. Pantry is `$GUS_HOME/pantry/` |
| `GUS_DISK_PATH` | `/home/sprite` if it exists, else `$HOME` | Path passed to `statvfs` |
| `GUS_STOMACH_BYTES` | `2147483648` (2 GiB) | Pantry size that equals 100% |
| `GUS_TICK_S` | `2` | Sensor loop period, seconds |
| `GUS_DROWSY_AFTER` | `240` | Seconds without chat before DROWSY |
| `GUS_GROGGY_S` | `45` | GROGGY duration after start or warm wake |
| `GUS_WAKE_GAP_S` | `30` | Tick gap that counts as a warm wake |
| `OLLAMA_GATEWAY` | unset | Base URL of an Ollama compatible server, e.g. `http://localhost:11434` locally or the Sprites gateway URL. Unset => canned replies |
| `GUS_MODEL` | `llama3.2` | Model name sent to `/api/chat` |
| `GUS_LLM_TIMEOUT` | `30` | Seconds |
| `MOCK_CONNECTORS` | `0` | `1` => never call any external service (canned replies only) |

No API keys anywhere. Local operation needs no credentials and no network.

## Moods

Values: `CONTENT`, `STUFFED`, `HEATED`, `DROWSY`, `GROGGY`, `SHOOK`.
`SHOOK` is reserved for rollback (M2) and is never produced in M1, but the UI must render it.

Priority, first match wins (see `04_BODY_SENSOR.md`):

| # | Mood | Enter | Leave |
|---|---|---|---|
| 1 | SHOOK | (M2) | (M2) |
| 2 | GROGGY | process start, or tick gap > `GUS_WAKE_GAP_S` | `GUS_GROGGY_S` after the wake |
| 3 | HEATED | `cpu_pct >= 85` for 3 consecutive ticks | `cpu_pct < 60` for 3 consecutive ticks |
| 4 | STUFFED | `stomach_pct >= 80` | `stomach_pct < 70` |
| 5 | DROWSY | no chat for `GUS_DROWSY_AFTER` s (timer starts at process start) | any chat |
| 6 | CONTENT | otherwise | |

`cpu_pct` is the mean of the last 3 tick deltas of `/proc/stat` (`psutil` is acceptable).
`stomach_pct = max(disk_pct, pantry_pct)`, `pantry_pct` capped at 100.

## GET /api/state

`200`, JSON:

```json
{
  "mood": "CONTENT",
  "mood_reason": "Belly's fine, temper's fine. Pass the gravy.",
  "vitals": {"stomach": 0.31, "temper": 0.08, "heartbeat": 0.40},
  "raw": {"cpu_pct": 8.0, "mem_pct": 40.1, "disk_pct": 31.0, "pantry_pct": 0.0,
          "stomach_pct": 31.0, "uptime_s": 5321.4},
  "activity": "at_table",
  "speech": "Pass the gravy.",
  "awake_since": "2026-11-28T18:02:10Z",
  "last_wake": {"kind": "cold", "slept_s": null},
  "last_chat_at": null,
  "brain": {"mode": "canned", "model": null},
  "seq": 0,
  "rollback": {"detected": false, "detected_at": null, "lost": []},
  "plan": {"guests": []},
  "lessons": [],
  "degraded": false,
  "family": [],
  "server_time": "2026-11-28T18:05:00Z"
}
```

* `vitals.*` in `0..1` (`stomach = stomach_pct/100`, `temper = cpu_pct/100`, `heartbeat = mem_pct/100`).
* `raw.*` percentages in `0..100`, rounded to 1 decimal.
* `activity`: `on_couch` when DROWSY, `waking` when GROGGY, else `at_table`.
* `speech`: Gus's most recent reply, or a mood line before the first chat. Never empty.
* `last_wake.kind`: `cold` (process start) or `warm` (tick gap); `slept_s` is `null` for cold.
* `brain.mode`: `llm` if `OLLAMA_GATEWAY` is set and `MOCK_CONNECTORS != 1`, else `canned`.
  `brain.model` is `GUS_MODEL` in `llm` mode, else `null`.
* Timestamps: ISO 8601 UTC with `Z`, second precision.
* `seq`, `rollback`, `plan`, `lessons`, `degraded`, `family`: fixed placeholders in M1.

## POST /api/chat

Request: `{"message": "<1..2000 chars after trimming>"}`.

`200` response:

```json
{
  "reply": "Turkey's in the oven. Who's bringing the pie?",
  "source": "llm",
  "mood": "CONTENT",
  "tool_results": [],
  "state": { "...same shape as GET /api/state, taken after the reply..." }
}
```

* `source`: `llm` or `canned`. Any LLM failure (unset, timeout, non 200, bad JSON, empty
  content) => `canned`, still `200`. The chat endpoint never returns 5xx because of the LLM.
* A chat clears DROWSY immediately (the returned `state` reflects it).
* Prompt follows `05_GUS_BRAIN.md`: persona + mood modifier + body numbers, last 8 turns of history,
  max 3 sentences. Ollama call: `POST {OLLAMA_GATEWAY}/api/chat`, `stream: false`, no `tools` in M1.
* Canned: at least 3 lines per mood (all 6 moods), chosen so consecutive replies differ.

Errors: empty/whitespace/missing/too long `message`, or invalid JSON => `422` with FastAPI's
standard `{"detail": ...}` body.

## GET /api/history

`200`, `{"messages": [{"role": "user"|"gus", "text": "...", "ts": "...Z", "mood": "CONTENT", "source": "llm"|"canned"|null}]}`
In memory, oldest first, last 50. `mood` is Gus's mood when the message was recorded;
`source` is `null` for user messages.

## GET /api/health

`200`, `{"ok": true}`.

## Frontend polling (from 07_STATE_API.md)

* Poll `GET /api/state` every 1.5 s while active.
* Stop when the tab is hidden; resume on visible.
* Mood `DROWSY` => stop polling, show "Zzz, click to wake"; a click or keypress resumes.
* No input for 3 min => every 15 s; stop at 5 min until input.
* Request fails or takes > 4 s => dimmed "Gus is getting up..." state, retry with backoff (max 15 s).
