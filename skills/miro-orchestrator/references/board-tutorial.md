# How the board works - explaining the Orchestrator app to the user

Use this wording when the user asks how the board works, and for the hand-over tour (adapt names;
translate if the report language is not English).

**Intro:** "Claude runs this project from its board in the Orchestrator app. You steer it with a few
things: ideas, your status, chats about cards that need you, design picks, review answers, design
answers and the settings. Everything else Claude keeps up to date. The app runs on your PC and opens on
your phone and laptop too (Tailscale address)."

1. **Overview.** Your status, the lane counts, the roadmap, **Needs you** (everything waiting for you,
   with 💬 Chat buttons), your chats, the project's Claude session and the latest changes.
2. **Todo and Done (kanban).** Every piece of work is a card `T<number>`. Columns from left to right:
   *needs your input* (you decide), *Claude can do* (Claude's queue), *In progress* (a worker is on it;
   the bar ▰▰▰▱▱ shows progress), *needs input* (blocked on you), *Review: playtest* (finished - please
   try it), *Done*. Drag cards between columns, click one to edit it. Hovering a blocked card draws arrows
   to the cards it waits for.
3. **💬 Chat (cards that need you).** Press Chat on a *needs your input* card: Claude already knows the
   topic, brings options and asks one question at a time. Answer in the chat - on the PC, phone or laptop.
   When everything is decided, Claude writes the decisions down, updates the card and closes the chat.
   You can leave and come back any time; "Your turn" on the card means Claude waits for you.
4. **Designs.** Visual options (characters, sprites, screens) as cards with images, per round. Tap options
   to select them, then mark them **Finished** (pick), **Rework** (with a note per option) or **Merge**
   (several options + how to combine them), and press Submit. 🔍 zooms (pixel art stays sharp).
5. **Ideas inbox.** Write any idea in a new row and leave Status on *New*. Claude reads it next round,
   turns it into cards (or a chat card if it needs you) and removes the row.
6. **My status.** *Present*: you can playtest - Claude asks you the review questions and waits for your
   answers. *Reachable - on the move*: Claude playtests itself and keeps working, but leaves every design
   decision to you. *AFK*: Claude works fully on its own and makes the decisions itself (reversibly).
   The note field is a direct message to Claude.
7. **Review questions.** One row per finished feature group. *How to test* tells you what to do,
   *Current value* shows the numbers as built. Fill *Verdict* (Keep / Tweak / Rework), *Rating* and
   *Your answer*. Rows marked `[Claude playtest]` are Claude's own test notes.
8. **Design questions.** Big choices. *Decided by Claude* rows are reversible defaults Claude picked (you
   can overrule them in *Your answer*); *Waiting for you* / *On hold* rows wait for you.
9. **Tasks for you.** Things only you can provide: music, a recorded line, a sprite or sound, a licence
   answer. Deliver it, write the file name or answer into *Your result* and set *Delivered*.
10. **Claude Session Settings.** Max workers in parallel and other knobs - Claude follows a change from
    the next round.
11. **Roadmap.** Milestones with rings and bars: green done, yellow in progress, grey todo.
12. **Sessions** (sidebar). Every Claude session as a card: wake up, soft sleep, hard sleep;
    🌙 **Good night** puts every session to sleep and turns the PC off; ☀ **Good morning** brings them back.

**Colours.** Green = done / ready / keep. Yellow = in progress. Orange = needs you. Red/pink = blocked or
rework. Blue = Claude / info. Grey = not started, not tested or on hold. Each milestone has its own colour.

**Words you can type to Claude any time:**
- *AFK* - "I'm away, keep working on your own" (Claude tests and decides; you find progress and a report).
- *soft sleep* - "wrap up and pause": workers finish what takes ≤ 10 minutes, the rest is saved; nothing is lost.
- *hard sleep* - "stop now": everything stops within a minute, unfinished work is saved as drafts (WIP).
- *wake up* - continue exactly where it stopped.
- *check the ideas inbox* - process new ideas now.
