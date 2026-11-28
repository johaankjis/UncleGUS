# 10 : Sprites operations (deploy, checkpoint, restore, demo controls)

Facts below come from docs.fly.io/sprites as of Nov 2026. Re-check anything marked VERIFY.

> **Verified 2026-11-28 for M3A:** see `docs/M3A_SPRITE_VALIDATION.md` (the runbook actually used).
> Corrections to this page: copy files with `sprite file push [-s S] <src> <dest>` (no `cp`);
> `sprite checkpoint create` prints `Checkpoint created: v<N>` (ids v0, v1, ...); restore is
> `sprite restore v<N>` (async; services come back like a cold boot); service logs live in
> `/.sprite/logs/services/<name>.log`; public URL is `sprite url update --auth public`
> (or `sprite config update --url-auth public`).

## Mental model

```
 your laptop                         Fly.io
 ───────────                         ──────
 sprite CLI  ──── create / exec ──►  Sprite "uncle-gus"  (Linux microVM)
             ──── checkpoint ──────►    filesystem snapshot (FS ONLY)
             ──── restore ─────────►    FS replaced + environment restarts
                                        services come back like cold boot
 browser     ──── https URL ───────►    port 8080 (or service --http-port)
```

## First time setup

```bash
# install CLI and log in: see https://docs.fly.io/sprites/quickstart.md
sprite create uncle-gus
sprite use uncle-gus            # writes .sprite in current dir

# get code onto it (pick one)
sprite exec -- git clone https://github.com/<you>/uncle-gus.git
#   or copy files:  sprite exec --file ./local.tar.gz:/home/sprite/gus.tgz -- tar xzf gus.tgz

sprite exec --dir /home/sprite/uncle-gus -- pip install -r requirements.txt   # VERIFY pip flags

# register the app as a service (survives restore + cold wake)
sprite exec -- sprite-env services create gus --cmd python3 \
  --args "-m,uvicorn,gus.main:app,--host,0.0.0.0,--port,8080" \
  --dir /home/sprite/uncle-gus --http-port 8080

# make the URL public for judges (default auth is org members only)
sprite url update --auth public
sprite url                       # prints the URL
```

Notes:

* `--cmd` takes only the binary; `--args` is comma separated.
* Only one service can have an HTTP port.
* A service crash auto restarts. `stop` is sticky. Use `restart` to restart.
* Services do **not** keep the Sprite from pausing.

## Checkpoints and restore

```bash
sprite checkpoint create --comment "before dinner"
sprite checkpoint list
sprite restore <version-id>          # alias: sprite checkpoint restore
```

* Restore is **destructive** for anything since the checkpoint (that is the point).
* It is async: the command returns, the environment restarts, sessions end. A following `sprite exec` retries automatically while it comes back.
* After restore Gus's service starts fresh and runs `reconcile()`.

## The demo rollback script

```bash
# scripts/demo_rollback.sh   (run from your laptop)
set -e
S=uncle-gus
echo "1) checkpoint: the family before dinner"
sprite checkpoint create -s $S --comment "before dinner"
V=$(sprite checkpoint list -s $S | awk 'NR==2{print $1}')   # VERIFY output format
echo "   saved $V"
echo "2) now chat: ask Gus to write a poem and send invites. Press enter when done."
read
echo "3) rewinding Gus to $V ..."
sprite restore -s $S "$V"
echo "4) refresh the room and watch."
```

Rehearse the timing: restore plus service boot can take several seconds. The room shows "Gus is getting up..." meanwhile.

## Before recording checklist

```
 [ ] fresh checkpoint named "clean" exists (to reset between takes)
 [ ] Redis demo keys cleared OR use a fresh soul name per take: SOUL_NAME=gus_take3
 [ ] invites go only to your own addresses / aliases
 [ ] phone on Do Not Disturb EXCEPT Pushover
 [ ] URL is public, loads in an incognito window
 [ ] screen recorder at 1080p, browser zoom so the room fills the frame
```

Tip: a fresh `SOUL_NAME` per take lets you restore the "clean" checkpoint and replay the whole demo without old soul data confusing it.

## Useful links

* Docs home: https://docs.fly.io/sprites
* Docs index for agents: https://docs.fly.io/llms.txt
* CLI: https://docs.fly.io/sprites/cli/commands.md
* Services: https://docs.fly.io/sprites/concepts/services.md
* Checkpoints: https://docs.fly.io/sprites/concepts/checkpoints.md
* Lifecycle: https://docs.fly.io/sprites/concepts/lifecycle.md
* Connectors: https://docs.fly.io/sprites/concepts/connectors.md
* Networking / URL: https://docs.fly.io/sprites/concepts/networking.md
