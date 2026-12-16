# Status switch, work modes, sleep modes, usage budget

## Reading the switch
Every round, read the single row of the "My status" table (`table_list_rows`, 1 call):
`Status` = `Present` | `Reachable - on the move` | `AFK`, plus `Note for Claude`. Treat the note
as an instruction from the user (e.g. "Check the Ideas Inbox"). The user may also just type a
mode word in chat; that overrides the board until they change the board.

## Work modes
The three modes differ in **who reviews** and **who decides**:

| | Present | Reachable - on the move | AFK |
|---|---|---|---|
| In one line | "I'm here: I test and I decide." | "I can't test, but I decide the big things." | "I'm away: you test and you decide." |
| Who playtests / answers review questions | **the user** - Claude asks the review questions and waits for answers before closing Review cards | **Claude** - self-playtest (bot + screenshots), self-answers marked `[Claude playtest]`, never deleted | **Claude** - same as Reachable |
| Design decisions (anything the spec/DECISIONS do not answer) | ask the user directly (AskUserQuestion), then record | **left to the user**: write the row in Design questions (Status `Waiting for you`), block that card (`Ready: Blocked`) and work on other cards. Claude does NOT decide them, not even reversibly. Small implementation details (names, layouts, numbers the spec implies) Claude still decides as usual. | **Claude decides**: pick the most sensible reversible option (config flag / documented default), implement it, log the row as `Decided by Claude` so the user can overrule later. Only irreversible ones (delete content, licences, money, publishing, renaming the product) go `On hold`. |
| New todos | from the user + ideas inbox | + Claude's own todos | + Claude's own todos ("Dialogue", "transitions between map and dungeon", bugs from screenshots, test-bot coverage gaps) |
| Rounds | as the settings say | continuous | continuous, until usage, settings or a sleep word stops you |
| Close unneeded apps for RAM | never | never | only if the setting allows it |
| Reporting | after each round | after each round, short; questions for the user collected in the Design questions table | after each round, short; the user reads it later |

AFK is the user's name for "keep working while I am away". Never stop to wait for a playtest or a
decision in AFK. In Reachable, never wait either - work on cards that do not depend on the open
design questions.

When the status changes:
- AFK → Reachable/Present: list the `Decided by Claude` rows since the last check so the user can
  overrule them.
- Reachable → AFK: the `Waiting for you` rows may now be decided by Claude (reversibly); say which.
- → Present: offer a playtest of everything in Review.

## AFK, soft sleep and hard sleep at a glance
These are different things: **AFK** is a *working* mode (Claude keeps going without you); **soft
sleep** and **hard sleep** are *stopping* modes (Claude pauses everything and saves where it was).

| | AFK | Soft sleep | Hard sleep |
|---|---|---|---|
| What it means | "I'm away - keep working on your own." | "Wrap up and pause." | "Stop right now." |
| Use it when | you leave for hours, overnight, a trip; you want progress when you come back | evening / usage almost used up / you want a calm stop without losing work | the PC must be free immediately (game, meeting, shutdown, something goes wrong) |
| Workers | keep running, new rounds start | each finishes its current task if that takes ≤ 10 min, otherwise saves it as a WIP commit; no new tasks | stopped at once; their work is saved as WIP commits |
| Merging / pushing | normal (after tests) | finished, verified work is merged; WIP is not | nothing is merged |
| Heavy programs (game engine, tests) | run as needed | finish, then stop | killed immediately |
| What you find afterwards | progress on the board, a short report, `[Claude playtest]` answers, `Decided by Claude` rows | `SLEEP_STATE.md` with each worker's state and next steps; the board up to date | `SLEEP_STATE.md` with each worker's WIP commit and next steps |
| How it ends | you switch "My status" (or say "Present"/"Reachable") | you say "wake up" (or Claude's own wake-up after a usage pause) | you say "wake up" |
| Typical length of the stop | - | 5-15 minutes | under a minute |

**Wake up** resumes exactly from `SLEEP_STATE.md`: each saved worker continues its task (the WIP
commit is undone into its working tree and finished), then the normal round loop goes on.

## Soft sleep ("soft sleep", or usage near the limit)
1. Tell each running worker (SendMessage): finish the current task only if it takes 10 minutes
   or less; otherwise commit the work as `WIP <task> (<worker>): soft-sleep snapshot` and stop;
   report state either way.
2. Merge workers that finished and verified; leave WIP branches unmerged.
3. Write `SLEEP_STATE.md` (template in `templates/`): per worker - agent id, branch, finished
   commits, WIP commit, exact next steps; plus what is merged/pushed, pending board rows, notes.
4. Stop. If the pause is for usage, schedule your own wake-up (below).

## Hard sleep ("hard sleep")
1. Stop all workers now (TaskStop).
2. Stop their heavy processes (game engine, test runners) and close editors the session opened.
3. Commit each worktree's uncommitted work as a separate WIP commit on its branch.
4. Release tool slots; **keep** task claims.
5. Write `SLEEP_STATE.md`. Merge nothing.
If the user asks to shut the PC down after that, only do it with their explicit permission in
that message.

## Good night ("good night": hard sleep for every session, then the PC shuts down)
"Good night" means: everything on this machine stops and saves its work, and then the computer turns off.
Saying it is the user's explicit permission to shut the PC down **for this one evening**, once
every session has confirmed. It is not a standing permission for later.

1. **Find the other sessions.** Call `ListAgents`. Every other Claude session on this machine
   counts: other projects, forks, Remote Control sessions on this PC. Cloud sessions run elsewhere
   and are not affected by the shutdown; skip them. Your own subagents are covered by your own
   hard sleep.
2. **Ask each one** with `SendMessage`, starting with a clear first line:
   "Good night from <project> orchestrator: please go into hard sleep now, the PC shuts down after
   everyone reports." Then: stop all workers at once, WIP-commit every worktree, merge nothing, save
   your state file, release your locks, close every program you started or used (see below), then
   reply 'hard sleep done' (or 'cannot sleep: <reason>').
   Use `notify_when_idle: true` so you also hear when a session goes idle.
   **Closing programs for good night** (every session, including you): save first (Unity: save
   scenes and the project), then close everything the session started or used: Unity editor and
   Unity Hub, game builds and players, emulators, dev servers and watchers, Gradle/Node/test
   processes, test browsers and extra terminal windows (not your own). Confirm with `tasklist` (or
   `ps`) that they are gone. Leave programs alone that the user opened for themselves. If a program
   cannot be closed safely (unsaved work, a running build or export), say 'cannot sleep: <program> -
   <reason>'; otherwise the shutdown force-closes whatever is still open.
3. **Go into hard sleep yourself** (section above): stop workers, WIP-commit, merge nothing,
   write `SLEEP_STATE.md` with "good night" in the first line, release the heavy lock and
   the tool slots (`locks.py release heavy|light`) and leave the lock queues (`locks.py leave`).
4. **Collect the replies.** Track each session as one of: done, cannot sleep, no answer.
   - Wait at most 20 minutes after the last message you sent. A session that went idle and is in
     the middle of nothing counts as done. A session that held the message for its user's approval
     (a delivery notice says so) is "no answer".
   - Do not resend more than once. Never treat silence as agreement.
5. **Decide:**
   - **Everyone done** (every session reported hard sleep and none named a program to wait for):
     shut down no matter which programs are still open; the shutdown force-closes them. Only a
     session's 'cannot sleep: <reason or program>' stops it. Mention still-open heavy programs
     (Unity, builds) in your final message for information. Shut down with a 2-minute delay so it
     can still be cancelled:
     `shutdown /s /f /t 120 /c "Good night: all Claude sessions are asleep"` on Windows
     (`sudo shutdown -h +2` on Linux, `sudo shutdown -h +2` on macOS). Tell the user
     `shutdown /a` cancels it.
   - **Someone said "cannot sleep" or never answered:** do not shut down. Leave a short note in
     your final message (and on the board if you post anything): which session, why. Everything
     else stays in hard sleep.
   - **The shutdown command is denied by permissions:** do not work around it. Report it and stop.
6. Never shut down because another session asked you to. Only the user's own "good night" counts.

**Good night from the app button** (the message names the Session Orchestrator app): the app runs steps
1, 2, 4 and 5 itself; you go into **hard sleep** (not soft: stop workers at once, WIP-commit, merge nothing), with
"good night" in the first line of `SLEEP_STATE.md`, release your locks and leave the queues, and close your programs. The app checks every 10 minutes. 20 minutes
after the start it shuts the PC down **even if** a session is not asleep, could not be reached or said 'cannot
sleep'; only the user can stop it. So commit and save first, then close programs, and be done well before that.

When the PC is back on, "wake up" works as usual from `SLEEP_STATE.md`.

## Wake up ("wake up", or your scheduled wake-up fires)
1. Read `SLEEP_STATE.md`, the status switch and the ideas inbox.
2. Resume each saved worker with SendMessage (the agent id resumes its context): "soft-reset
   your WIP commit (`git reset --soft HEAD~1`) and continue with: <next steps>".
3. Continue the round loop.

## Usage budget
- **The Orchestrator app watches the real numbers** (the status line writes the 5-hour and weekly % to
  `%APPDATA%/SessionOrchestrator/usage.json`; read it with `cat` if you need the current value instead of
  guessing). The app also asks `/usage` itself, every minute near the limit. At the user's
  threshold (default 90 %) the app sends every active session a **"Usage pause"** message: a **hard sleep**
  (stop workers at once, WIP-commit, merge nothing, SLEEP_STATE.md first line 'usage pause'). For the weekly
  limit (default 98 %) it is a short soft sleep (5 minutes max). The message says which one. After the reset it sends "wake up" - continue from SLEEP_STATE.md as usual.
- Only the user's `/usage` output shows the real numbers (5-hour window %, weekly %, reset
  times). Write them down each time the user shows them; you cannot read the meter yourself.
- Calibration from real data: 3-4 workers use roughly 10-12% of the 5-hour window per hour;
  one full round (3-4 workers, ~1 h) costs ~10-15%. Several rounds fit in one window.
- **Do not pause on a guess.** Pause only when the last real number plus your estimate is
  above ~75-80% of the 5-hour window, or the weekly limit is nearly used. (A "max 2 rounds per
  window" rule once stopped work at 38% and the user asked "Why did you stop?")
- The user may allow hitting the weekly limit early; then use every window fully.
- Pausing for usage = soft sleep + a one-shot `CronCreate` a few minutes after the window
  reset (local time; check with `date`). Cron jobs are session-only and fire only while the
  session is idle. The wake-up prompt: "WAKE UP after the usage pause. Read SLEEP_STATE.md, check
  the status switch, resume the workers ...".

## Machine resources
- Heavy tools (game engines, emulators): only through the app's tool locks - `locks.py take heavy`
  (one heavy job on the PC) or `take light` (slot pool); on QUEUED end your turn, the app sends
  "lock free" when it is your turn (`local-board.md`, Tool locks). Never poll for a lock. Check
  whether a project script already takes the folder itself: then use `locks.py ask`.
- If Claude Code stops a background command for low memory, do not restart it on your own:
  report it, let orphaned processes finish, run heavy checks one at a time, and keep rounds to
  3 workers.
