# 11 : Demo video and submission

> **Planning document.** The shipped submission (the final demo video, connectors and real vs. simulated) is in the [`README`](../README.md). Pushover, Resend delivery and Exa were not built: email is mock-only.

## Deadline

**Sunday Nov 29, 2026, 11:59 PM PST** = Monday 2:59 AM ET. Aim to submit by 9 PM ET Sunday.

## Video: 90 seconds, beat by beat

```
 0:00 ─┬─ HOOK (problem)                                         ~15s
       │  Screen: Fly's checkpoint docs, then a terminal restore.
       │  VO: "Sprite checkpoints are an undo button for agents.
       │       But undo gives your agent amnesia. It repeats the
       │       mistake. Worse, it can send the same email twice."
 0:15 ─┼─ MEET GUS                                                ~15s
       │  The 3D room fades in. Gus waves.
       │  VO: "So I gave my agent a body and a memory outside it.
       │       This is Uncle Gus. He lives on a Sprite."
 0:30 ─┼─ BODY                                                     ~15s
       │  Terminal: feed_gus.sh. Pie disappears, belly grows.
       │  Gus: "I'm full of turkey and regret."
       │  Terminal: argue.sh. Face red, steam. Snippy reply.
 0:45 ─┼─ THE ROLLBACK (climax)                                    ~25s
       │  Gus writes "Ode to Gravy", sends invites (envelopes fly).
       │  Phone buzzes. Terminal: sprite restore.
       │  ◄◄ REW. Envelopes fly back in. Clock spins back.
       │  Gus turns: "I remember." Notebook lists what was lost.
       │  You: "Send the invites." Gus: "Already did. Your mother
       │       does not need two."
 1:10 ─┼─ THE TOOL                                                 ~12s
       │  Code: 5 lines of spritesoul. (Family at the table, if built.)
       │  VO: "It's a library. Any agent on Sprites gets it."
 1:22 ─┴─ CLOSE                                                    ~8s
          Gus on the couch, Zzz. Phone: "Don't touch the pie."
          VO: "Roll back the machine, not the memory. Happy Hacksgiving."
```

Record a clean backup of each beat separately in case a live step fails.

## Post on X (also Bluesky/LinkedIn if time)

```
Everyone gives their agent a computer. I gave mine a body. 🦃

Uncle Gus lives on a @flydotio Sprite. Fill his disk, he's stuffed.
Spike his CPU, he's in a dinner table fight. Restore a checkpoint
and he wakes up knowing what you erased, and he won't send Grandma
the invite twice.

Roll back the machine, not the memory. #Hacksgiving
[video]  [repo]
```

## Submission form fields

* **Code link:** public GitHub repo with README (judges read it).
* **Demo link:** the X post or a YouTube/Loom link.
* **Description (1 to 2 sentences):**
  > Uncle Gus is a Thanksgiving planning agent on Fly Sprites who treats his computer as his body and keeps his memory outside it in Upstash Redis, so when you restore a checkpoint he knows exactly what was erased, keeps the lesson, and never repeats real world actions like sending the invites twice. The memory layer ships as spritesoul, a small library any Sprite agent can use.

Form: https://docs.google.com/forms/d/e/1FAIpQLSfZ_xearoDOSRXI3VjAbM4BJlObUdxSFO0SDwyZ8G6M2lapRQ/viewform

## README must have

1. GIF of the rewind moment at the top
2. The two sentence description
3. The problem diagram (copy from `01_PRODUCT.md`)
4. Connectors used (Ollama Cloud, Upstash Redis, Pushover, Resend)
5. How to run your own Gus (from `10_SPRITES_OPS.md`)
6. spritesoul section with the 5 line example

## Judge Q&A prep

| Question | Answer |
|---|---|
| Who uses this? | Anyone running agents on Sprites with checkpoints. Gus is the demo; spritesoul is the product. |
| Hardest part? | Telling a rollback apart from a crash, a cold wake, and a fresh body, using seq numbers and write ordering. |
| Isn't this just a server Tamagotchi? | Those are animated meters. Gus is an agent that does real work and is the first we found that knows when it has been rolled back. |
| What next? | Ship spritesoul to PyPI, add a JS version, and auto record lessons from the last commands before a restore. |
