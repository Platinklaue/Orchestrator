# Dialog chats for "Todo: needs your input" cards

Some cards need the user's taste or a real decision (art style, story, how a big feature should
work). Instead of a long chat in the main session, each such card gets its own **conversation**:
the user presses **💬 Chat** on the card in the Orchestrator app (kanban card, or the Overview's
"Needs you" list) - on the PC, or on the phone/laptop through Tailscale. The app starts a Claude Code
session on this PC that already knows the card, the context and a set of options, and shows it as a
chat. When they are done, the agent writes the decisions down, updates the board, commits, and the chat
closes itself. No browser link, no terminal window, no launcher.

## How the app runs a chat (Orchestrater_App/chats.py)
- First press: a fresh git worktree on `decision/<T>-<stamp>` from origin/main (from HEAD without a
  remote; the project folder itself if it is no git repo) in `<repo>_sessions/`.
- Each turn is one headless `claude -p` call in that worktree (`--session-id`, then `--resume`), with the
  card's agent (`--agent`, if `.claude/agents/<agent>.md` exists), `--permission-mode acceptEdits`, the
  board folder added (`--add-dir`), and allowed commands: git add/commit/push/fetch/rebase/status/diff/log,
  gh pr create/merge/view, `python <app>/board.py ...`, `touch .session-done`. Anything else is denied and
  shown in the chat as "Not allowed in the app chat".
- The opening prompt is the card's `tasks.json` entry (below); without one, a generic one built from the
  card's title and description.
- The app appends the **finishing protocol**: decisions into `Docs/DECISIONS.md` + spec; card update with
  board.py (Done, or "Todo: Claude can do" at 30% if building is still to do); new build cards with
  `board.py next T` / `add`; commit `T<nn>: <summary>`; push + `gh pr create` + `gh pr merge --merge
  --delete-branch` (without a remote: commit only, the orchestrator merges `decision/*` in its next round);
  one closing line; `touch .session-done`. The app then marks the chat finished and removes the worktree
  only if its commits are in main (unmerged work is kept).
- "⌨ Terminal on PC" in the chat opens the same session in a terminal on the PC (`claude --resume`).
- Chats are stored in `<board-root>/chats/<T>-<stamp>.json` (messages, state, branch, session id).

## Making a card a dialog chat (orchestrator or worker)
1. Write the `Tools/Workflow/tasks.json` entry (session builder below).
2. Pick the agent: a project agent if one fits (e.g. game-designer, art-director), else leave it empty.
3. Commit `tasks.json` (`ideas: T48 ... chat`).
4. Card: `$B set kanban T48 Status="Todo: needs your input" Owner=You Description="▱▱▱▱▱▱▱▱▱▱ 0% | Press 💬 Chat to talk it through: <one-line topic>"`.
   The Session column stays empty (no links any more).

## Session builder (how the orchestrator writes the opening prompt)
```json
"T173": { "title": "Slaves: prisoners as workers, quarters, slave trade", "agent": "game-designer", "prompt": "..." }
```
The prompt (the agent has no other context) has these parts, in this order:
1. **Role and goal:** "You are the <area> designer for <project>. Talk this card through with the user and settle it."
2. **The user's words:** the idea row / review answer verbatim, with its date.
3. **What exists:** 3-6 bullets of what the project already does here (checked in the code - grep or the
   code index, `code-index.md` - not from memory), plus the files/doc sections/DECISIONS entries to read first.
4. **Options:** 3-8 concrete, different options, one line each with the trade-off; mark the one you would
   pick and why; include "keep as is" when it is real.
5. **Open questions:** the 2-5 decisions the user must make, in the order to ask them.
6. **Tone and pace:** one question at a time, the user's language, numbered options, accept "you decide".
   Short messages - the user may be on the phone. Plain text (no interactive question widgets).
7. **Finish:** the app adds the finishing protocol; mention anything card-specific (e.g. which spec section).
Visual choices (several sprites/sheets) belong in a **design round** instead (`local-board.md`), or both:
the chat settles the direction, the design round picks the art.

## The orchestrator, each round
- Merge any `decision/*` branch that is not merged yet (chats in repos without a remote, or a failed merge).
- Cards the chat set to "Todo: Claude can do" are normal queue cards now.
- Treat the decisions like any other recorded decision.

## Without the app
If the app is not available, run the same prompt as a conversation in the main session and do the
finishing steps by hand. (The old terminal launcher in `scripts/dialog/` is legacy.)
