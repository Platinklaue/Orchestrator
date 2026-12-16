# Session Orchestrator – a Claude Code skill + desktop app

Run software projects from a **local project board** with **Claude Code** as the orchestrator: Claude
plans rounds of work, runs several worker subagents in parallel (each in its own git worktree), merges
and tests their work, and keeps the board up to date - while you steer it from the board, on the PC,
your phone or your laptop.

The repo has two parts:

| Folder | What it is |
|---|---|
| `skills/miro-orchestrator/` | The Claude Code skill (rules, round loop, worker protocol, modes, templates) |
| `app/` | The **Session Orchestrator** desktop app: the boards, your Claude sessions and the usage guard in one window |

(The skill started on Miro boards, which is where the name comes from. Boards now live in the app, as a
plain `board.json` per project, and Miro is no longer used.)

## The app
A small Python web app (standard library only) that opens in its own Edge app window on
http://127.0.0.1:8765. Each project has a board folder (`.<project>_board`) and the app shows for each:

- **Overview** - milestones, a *Current version* panel (the latest registered build with its version
  number, a render and Run / Open folder buttons) and everything that **needs you**.
- **Todo / Done kanban** - cards `T<number>` with progress bars, status, milestone and "Try:" steps.
- **Ideas inbox**, **Review questions**, **Design questions**, **Tasks for you** (with a file drop area:
  drop the files a task needs straight onto it).
- **Designs** - visual option rounds: pick *finished*, *rework* or *merge* for each option.
- **Chats** - a conversation per card that needs you, with answer buttons for the options Claude offers,
  one for Claude's recommendation (including combinations), or your own answer.
- **Art board** - screenshots, renders, sprites and GIFs in folders. Every file gets a permanent ID and
  an *info* panel (date, model, reason, where it was used later, what replaced it), so you can say
  "go back to the sprite from #12".
- **Sessions** - your open Claude Code sessions with their mode, and the words you can send them:
  **AFK**, **soft sleep**, **hard sleep**, **wake up** and **Good night** (every session saves, closes the
  programs it started and hard-sleeps, then the PC shuts down; after 20 minutes it shuts down anyway
  unless you stop it).
- **Usage guard** - reads the 5-hour and weekly limits from Claude Code's status line and asks
  `/usage` itself (0 tokens; every minute near the limit). At a threshold you choose (default 90 %) it puts
  every active session into hard sleep, and wakes them a few
  minutes after the 5-hour window resets. At a second threshold for the **weekly** limit (default 98 %) it
  soft-sleeps them until the weekly reset.
- **Tool locks** - a *heavy* lock (one heavy job on the PC at a time: test runs, builds, playtests) and
  *light* slots (e.g. an extra Unity editor or an emulator), with a queue. A session that finds a lock busy
  queues itself with `app/locks.py take <kind>` and ends its turn; when the lock is free the app reserves it
  for the next session in the queue and sends it "lock free". No session polls or keeps a listener running.

Sessions use `app/board.py` (a CLI) to read and write the board, so nobody edits the JSON by hand.

### Requirements
- Windows 10/11 (session control, the shutdown and the app window use Windows tools), Microsoft Edge.
- Python 3.10+ on PATH (`python` / `pythonw`).
- [Claude Code](https://docs.claude.com/en/docs/claude-code); the usage numbers need a Pro or Max plan.
- Optional: [Tailscale](https://tailscale.com) to open the app from your phone and laptop
  (`tailscale serve --bg 8765`; the app accepts `*.ts.net` hosts).

### Install
1. Copy `app/` anywhere, e.g. `C:\Users\<you>\Tools\SessionOrchestrator\`.
2. Start it with `Session Orchestrator.bat` (add `--dry-run` to never shut the PC down).
3. For the usage bar and the usage guard, add the status line to `~/.claude/settings.json`:
   ```json
   "statusLine": {"type": "command", "command": "python C:/Users/<you>/Tools/SessionOrchestrator/usage_status.py"}
   ```
   Every open session then reports the usage whenever it gets a reply.

## The skill
Copy `skills/miro-orchestrator` to `~/.claude/skills/miro-orchestrator/`
(Windows: `C:\Users\<you>\.claude\skills\miro-orchestrator\`), or:
```
npx skills add Platinklaue/Orchestrator
```
**Then replace `<orchestrator-app>`** in `SKILL.md` and `references/*.md` with the folder you copied
`app/` to, so sessions find `board.py`.

Start a Claude Code session in your project and say for example:
> "Set up a board for this project and run it with the miro-orchestrator skill."

Claude creates the project's board, asks a few questions (each with a default) and starts working in
rounds.

### What's inside the skill
| Path | Content |
|---|---|
| `SKILL.md` | Entry point: core rules, modes, where to read what |
| `references/local-board.md` | The board CLI: cards, ideas, reviews, designs, art board, builds, chats, uploads |
| `references/onboarding.md`, `board-setup.md` | First run and board setup |
| `references/round-loop.md`, `worker-protocol.md` | How rounds and parallel workers run |
| `references/review-cycle.md`, `modes-and-sleep.md`, `session-settings.md` | Reviews, decisions, modes, sleep, good night, usage pause, settings |
| `references/card-building.md`, `code-index.md`, `dialog-sessions.md`, `usage-tracking.md` | Card building, optional SymDex code index, dialog sessions, usage estimate |
| `scripts/`, `templates/` | Helper scripts, worker protocol, sleep state, decisions log |

## Notes
- Claude never pushes untested work: worker branches are merged and the full test suite runs on the
  merged result first.
- The app listens on 127.0.0.1 only and rejects other hosts (except `*.ts.net` for Tailscale) and
  cross-site requests. Nothing is sent anywhere except to your own Claude sessions and git remote.

## License
MIT - see [LICENSE](LICENSE).
