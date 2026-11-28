# 01 : Product

## One line

Uncle Gus is a Thanksgiving planning agent on Fly Sprites who treats his computer as his body and keeps his memory outside it, so when you roll him back he remembers everything and never sends the family invites twice.

## The problem (say this in the first 15 seconds of the video)

Checkpoints are the main reason to run agents on Sprites: let the agent experiment, and if it breaks something, restore. But a restore gives the agent amnesia. That causes two real problems:

```
 PROBLEM 1: repeated mistakes             PROBLEM 2: repeated real world actions

  agent installs bad package               agent emails the family invites
        │                                         │
     breaks things                           (outside world now has them)
        │                                         │
   you restore checkpoint                    you restore checkpoint
        │                                         │
  agent has no memory of it                 local record of sending is gone
        │                                         │
  installs it AGAIN tomorrow                 sends invites AGAIN  (spam, or
                                             worse: pays a bill twice)
```

Researchers list external side effects as an open problem for agents that branch and backtrack. Fly's own posts present checkpoints as an undo button. Nobody we found has asked what the undo button feels like from the agent's side.

## The answer

**Roll back the machine, not the memory.** Lessons and the record of real world actions live outside the checkpoint (Upstash Redis via a Sprites connector), so they survive. Packaged as `spritesoul`, a few lines any Sprite agent can adopt.

## Why it is wrapped in a weird uncle

Because the hackathon is Thanksgiving themed, has a "Weird Uncle Award," and judges remember characters. Every family has an uncle who never forgets. Gus is that uncle, literally.

```
  computer thing          Thanksgiving thing        what judges see
  ──────────────          ──────────────────        ───────────────
  disk filling up    ──►  ate too much         ──►  belly grows, belt undone
  CPU spike          ──►  dinner table fight   ──►  red face, steam
  Sprite pauses      ──►  food coma on couch   ──►  Zzz, football on TV
  checkpoint restore ──►  family pretending    ──►  room rewinds like VHS,
                          it never happened         Gus: "I remember."
  external memory    ──►  the uncle who still  ──►  his little notebook
                          brings up 2019
```

## Prior art (be honest in Q&A)

| Exists already | What it lacks |
|---|---|
| Meta Muse: cute named agent with its own VM | It does not feel or remember its VM's state |
| Grok companions: personality | No body, no real machine |
| SysMon, Statix, TamaGrotChi: server pets whose mood tracks CPU/disk | Not agents, cannot talk or do work, no rollback awareness |
| Cursor / Codex best of N, Fly "Agent Swarms on Sprites" | About parallel attempts, not memory surviving restore |
| Phishing sandboxes, agent office sims | Unrelated mechanics |

**What is new:** an agent that detects its own rollbacks via memory stored outside the checkpoint, keeps lessons, and blocks duplicate real world actions. Plus the packaging as a reusable library.

## Judging fit

| Criterion | How we score |
|---|---|
| Innovation | Rollback aware memory is new; body metaphor is a fresh UX for system state |
| Impact | Fixes amnesia and duplicate side effects for every agent using checkpoints; `spritesoul` is reusable |
| Technical depth | Seq based reconciliation, idempotent action ledger, sleep detection via clock gaps, 3D state rendering |
| Presentation | 3D room, VHS rewind, phone buzz, a character people quote |

Prize targets: Grand Prize ($2,500) via the library + polish, Weird Uncle ($1,000) as the natural fallback.

## Pitch versions

* **Technical judges:** "Sprite checkpoints only snapshot the filesystem. We keep a sequence numbered journal both on disk and in Redis through a connector. On boot, if disk seq < soul seq, the agent knows it was restored and exactly which events were lost, and an idempotency ledger stops it from redoing real world actions."
* **Everyone else:** "Everyone gives their agent a computer. I gave mine a body. Restore him from a checkpoint and he wakes up knowing you erased part of his life. And he won't send Grandma the invite twice."
