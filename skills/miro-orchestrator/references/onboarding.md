# First run: create the board in the Orchestrator app, set everything up, explain it

Run this the first time the skill is used in a project (no `<board-root>/board.json` yet). Be friendly
and short; one step at a time; confirm each step worked before the next. **No Miro** - the board lives
in the Orchestrator desktop app.

## Step 1 - Is the app there?
- `curl -s http://127.0.0.1:8765/api/ping` → `{"ok": true, "app": "orchestrator"}`: the app runs.
- Not running: start it (`pythonw <orchestrator-app>/server.py`, or the
  desktop shortcut "Session Orchestrator"). It starts with Windows anyway.
- `board.py` lives in the app folder; nothing to install per project.

## Step 2 - Project basics (ask only what you can't find)
Read the repo first (README, docs, plan, git remote). Then ask in ONE question set, with defaults:
- Project name (default: repo folder name).
- Milestones (default: read from the plan, else propose 5-8 and let them edit).
- Areas for review/design questions (default: derived from the milestones).
- Max workers in parallel (default 3; see `session-settings.md`).
- Language for board texts and reports (default: the language the user writes in).

## Step 3 - Create the board
The board folder sits **next to the repo**, named `.<repo folder>_board` (e.g. `C:/Users/<you>/Projects/.my_game_board`
for `C:/Users/<you>/Projects/My_Game`); the app finds `.*_board` folders in `~/Unity` and `~/Side_Projects`
and matches them to the repo by name.
```
python <orchestrator-app>/board.py --root <board-root> init --name "<Project>" \
  --milestones "Setup,M0 Prototype,M1 ...,M8 Polish" --areas "Movement,UI,Art" --repo "<repo path>"
B="python <orchestrator-app>/board.py --root <board-root>"
```
`init` creates every table (kanban, My status, Claude Session Settings with defaults, Ideas inbox, Review
questions, Design questions, Tasks for you), `config.json` with `"backend": "local"`, and the folders
`outbox/`, `designs/`, `claims/`, `archive/`. Every project has the **Designs** tab (empty until the first
design round). Then:
- Settings the user chose: `$B set settings "Max workers at the same time" Value=2`, language, etc.
- Fill the kanban from the plan, one card per todo: `$B next T` → `$B add kanban Title="T01 ..." Status="Todo: Claude can do"
  Milestone="M0 Prototype" Owner=Claude Ready=Ready Progress=0 Description="▱▱▱▱▱▱▱▱▱▱ 0% | Next: ..."`
  (`card-building.md`). Dependencies as "Blocked by T02, T03." in the description.
- Cards that need the user's decision: "Todo: needs your input" + a `tasks.json` entry (`dialog-sessions.md`).
- Visual choices (characters, sprites, screens): a design round (`local-board.md`, "Design rounds").
- SPEC/PLAN stay in the repo as the source of truth.

## Step 4 - Local plumbing (one-time)
- Write the project's `AGENT_PROTOCOL.md` from the template (workers write outbox files, never the board).
- `Docs/DECISIONS.md` from the template.
- `Tools/Workflow/tasks.json` (empty `{}`) for dialog chats.
- Optional: copy `templates/task-command.md` to `.claude/commands/task.md` (terminal route for a dialog).
- No launcher, no Miro setup.

## Step 5 - Explain and hand over
The project now shows up in the app's sidebar. Give a short tour (`board-tutorial.md`):
1. **Ideas inbox** - drop ideas; Claude turns them into cards.
2. **My status** (Present / Reachable / AFK) - Claude adapts how it works.
3. **Todo: needs your input** cards - press **💬 Chat** on the card to talk it through with Claude, on the PC,
   phone or laptop.
4. **Designs** - when there are visual options, pick them: Finished, Rework (with a note) or Merge.
5. **Review: playtest** cards - answer the matching row in **Review questions**.
6. **Design questions**, **Tasks for you**, **Claude Session Settings**.
7. Phone/laptop: the same app at the Tailscale address (https://<pc>.<tailnet>.ts.net), 🌙 Good night included.
Then ask: "Shall I start the first round?"
