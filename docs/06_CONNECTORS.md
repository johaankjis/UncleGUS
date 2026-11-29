# 06 : Connectors (how Gus talks to the outside world)

> **Shipped status (M5):** only **Upstash Redis** (memory) and **Ollama Cloud** (brain) are wired. Email uses `MockMailer`; a Resend path exists in `gus/mailer.py` but stays disabled unless all five `GUS_EMAIL_*`/`RESEND_*` variables are set deliberately. Pushover and Exa below are design notes; no code ships for them.

## How Sprites connectors work

Credentials are stored once in the Fly.io org. A Sprite calls a gateway URL with **no auth header**. The gateway identifies the calling Sprite, checks the access policy, injects the real key, and forwards the request.

```
  Gus code                       Sprites gateway                  Provider
  ────────                       ───────────────                  ────────
  POST https://api.sprites.dev/  ──► who is calling? (Fly identity)
       v1/gateway/<provider>/        allowed for this Sprite?
       <connection_id>/<path>        attach stored key  ─────────► Ollama / Redis / ...
       (no Authorization header) ◄── stream response back ◄──────
```

Pattern: `https://api.sprites.dev/v1/gateway/<provider>/<connection_id>/<path>`

* Exact base URL for each connector is shown on its page in the Fly dashboard.
* From inside the Sprite, `GET https://api.sprites.dev/v1/gateway/list` lists available connectors (handy for coding agents).
* Requests must come from inside a running Sprite. Locally, use `MOCK_CONNECTORS=1`.

## Env vars

```bash
OLLAMA_GATEWAY=https://api.sprites.dev/v1/gateway/<ollama provider>/<conn_id>
REDIS_GATEWAY=https://api.sprites.dev/v1/gateway/<upstash provider>/<conn_id>
PUSHOVER_GATEWAY=https://api.sprites.dev/v1/gateway/<pushover provider>/<conn_id>
RESEND_GATEWAY=https://api.sprites.dev/v1/gateway/resend/<conn_id>
EXA_GATEWAY=...            # stretch, Grandma only
PUSHOVER_USER=<your user key>   # VERIFY whether the connector also stores this
GUS_MODEL=<ollama cloud model name>
GUS_FROM_EMAIL="Uncle Gus <onboarding@resend.dev>"
MOCK_CONNECTORS=0
```

Gateway URLs are not secrets, but keep them in a `.env` on the Sprite (gitignored) rather than in code.

## Per connector

### Ollama Cloud (the brain) : required

```
POST {OLLAMA_GATEWAY}/api/chat
{"model": "<GUS_MODEL>", "messages": [...], "tools": [...], "stream": false}
```

VERIFY: path and model names with `GET {OLLAMA_GATEWAY}/api/tags`. Nice nod: Ollama is a partner and one judge is from Ollama.

### Upstash Redis (the soul) : required

Upstash REST accepts a command as a JSON array:

```
POST {REDIS_GATEWAY}/            body: ["SET", "soul:gus:seq", "42"]
POST {REDIS_GATEWAY}/pipeline    body: [["RPUSH","soul:gus:events","{...}"],
                                        ["SET","soul:gus:seq","43"]]
```

Use `/pipeline` for the record() write so seq and event land together. Use `/multi-exec` if you want it atomic (VERIFY support through the gateway). `spritesoul/redis_rest.py` wraps this.

### Pushover (phone buzz) : recommended

```
POST {PUSHOVER_GATEWAY}/1/messages.json
form or json: {user: PUSHOVER_USER, title: "Uncle Gus", message: "..."}
```

VERIFY: whether the connector injects `token` only (most likely) and you pass `user`. This is a community connector added Nov 2026.

Send only on: rollback detected, nap start, wake up, invites sent. Every send goes through `once()`.

### Resend (invites) : recommended

```
POST {RESEND_GATEWAY}/emails
{"from": GUS_FROM_EMAIL, "to": ["..."], "subject": "...", "html": "..."}
```

For the demo, only invite **your own** addresses (plus aliases like you+lisa@gmail.com) so nobody real gets spammed while testing rollbacks. `onboarding@resend.dev` works as a sender without domain setup (VERIFY sending limits).

### Exa (stretch, Grandma's recipes)

```
POST {EXA_GATEWAY}/search   {"query": "classic cornbread stuffing recipe", "numResults": 3}
```

## Connector checklist (do this in the Fly dashboard first, about 15 min)

```
 [ ] Ollama Cloud    connector created, granted to sprite name prefix "uncle-"
 [ ] Upstash Redis   database created at upstash.com, REST token added as connector
 [ ] Pushover        app token added, Pushover app installed on phone
 [ ] Resend          API key added
 [ ] gateway/list from inside the Sprite shows all four
 [ ] one curl per connector from inside the Sprite returns 200
```

## Mock mode

`MOCK_CONNECTORS=1` swaps each client for an in memory fake: dict Redis, echo LLM (returns canned lines), print based Pushover and Resend. Lets you build the 3D room offline.
