# CLAUDE.md

All project instructions live in `AGENTS.md`. Read it first, then the specific file in `docs/` for the component you are touching.

Quick reminders:

* Priority order is in `AGENTS.md`. Do not build the 3D room before rollback detection works.
* Every real world side effect goes through `spritesoul.once()`.
* Local journal write first, soul write second.
* External APIs only through Sprites gateway URLs from env vars. Never store keys on the Sprite.
