# The board: board.json in the Orchestrator desktop app

Every project's board lives in the **Orchestrator desktop app** (`<orchestrator-app>`).
Miro is not used any more: make **no Miro calls**, whatever an older doc or card says.

The board is `<board-root>/board.json`: tables, columns, colour-coded options and frames. The user edits it in
the app (desktop, or phone/laptop through Tailscale); you read and write it with **`board.py`**. A new project
gets its board with `board.py init` (`onboarding.md`).

```
B="python <orchestrator-app>/board.py --root <board-root>"
# or: board.py --project <Repo folder name>, or set BOARD_ROOT
```

## Workflow step → board.py
Older references and project docs may still describe a step "in Miro"; this is what you do instead.
| Step (as older docs describe it) | board.py |
|---|---|
| Read "My status" + "Claude Session Settings" (1-2 calls) | `$B round` - status + note, all settings, new ideas, design answers, delivered tasks, review answers, outbox count. |
| Read the ideas inbox | `$B list ideas Status=New` (`--json` for the full rows) |
| `board_batch.py ingest` / full board read | not needed - board.json is always current. `$B summary` for lanes and roadmap. |
| Workers write `outbox/*.json` | **unchanged** - workers still write outbox files and never touch the board. |
| `board_batch.py build` → `canvas_update_from_svg` → `commit` | Check the outbox as before (keep unmerged cards In progress, etc.), then `$B apply-outbox` (`--dry-run` first if unsure). Files are archived to `archive/outbox-<stamp>/`. |
| New card | `$B next T` → `$B add kanban Title="T73 ..." Status="Todo: Claude can do" Milestone="M8 Polish" Owner=Claude Ready=Ready Progress=0 Description="▱▱▱▱▱▱▱▱▱▱ 0% \| Next: ..."` |
| Update a card | `$B set kanban T38 Status="Review: playtest" Progress=90 Description="▰▰▰▰▰▰▰▰▰▱ 90% \| Done: ... Try: ..."` |
| Review question row | `$B next R` → `$B add review Title="R12 (T38, T40) ..." Area=Crawl "How to test=..." "Current value=..." Verdict="Not tested"` |
| Design question row | `$B next D` → `$B add design Question="D14 ..." Area=... Context=... Decision=... Reversible="Yes - config flag" Status="Decided by Claude"` |
| Answered design question | `$B set design D14 Status=Answered` (after recording it in DECISIONS.md) |
| Tasks for you | `$B add user_tasks Task="U11 ..." Type=Sound Status=Open Priority=Medium ...`; delivered: `$B set user_tasks U11 Status=Done` |
| Processed idea (delete the row) | `$B delete ideas "<idea text or row id>"` - only ideas, never cards or review rows. |
| Fold finished cards into a summary card | `$B set kanban T120 Description="..."` on the summary card, then `$B delete kanban T88` for each folded card (the board keeps the deleted rows in its `deleted` list). |
| Roadmap diagram counts | nothing to do - the app draws the roadmap live from the cards. |
| Setting "My status" for the user | `$B set status Me Status=AFK` (only when the user asks). |

**Dependencies:** write them in the description as `Blocked by T02, T03.` (also understood: `Depends on T02`).
The app draws arrows from a card to its blockers on hover, following the chain, so use exactly this wording and
real T-numbers; free text like "after the tutorial" draws no arrow. Set `Ready=Blocked` while a blocker is not Done.

Rules that stay the same: select cells accept only existing options (`$B tables` lists them; `--add-option`
adds one, e.g. a new milestone), the 10-cell progress bar starts every description, Review cards need a review
row, cards needing the user become "Todo: needs your input". `board.py` takes a short lock per write, so the
app and several sessions can write at the same time; never edit board.json by hand.

## New board, old Miro projects
- New project: `$B init --name "<Project>" --milestones "..." --areas "..." --repo <repo>` (`onboarding.md`).
- An old project still on Miro (`config.json` `"backend": "miro"`): the user presses "Re-import" and then
  "Switch to the app board" in the app; the app sends the open session a "Board moved" message. Finish your
  current step, then follow this file. Never switch back to Miro unless the user explicitly asks.
- Chats for "Todo: needs your input" cards are stored in `<board-root>/chats/` (`dialog-sessions.md`).

## Design rounds (the app's "Designs" tab)
For picking between visual options (character sheets, sprites, UI mockups). Each option is its own card with
images; the user marks options **finished** (pick), **rework** (one note per option) or **merge** (several
options + how to combine them) and presses Submit. Open rounds count as "needs you" in the app.

1. Make a folder with the images and a `round.json`:
   `{"id":"T330-r6","card":"T330","title":"Dragon element types","note":"what to decide","sheet":"sheet.png",
     "options":[{"id":"Fire","label":"Fire (Sword Fighter line)","desc":"flame horns, ...","images":["fire_idle.png","fire_attack.png"]}]}`
   `id` = card + round number (letters, digits, `- _ .`), a new id for every round. Option ids short (S3, Fire, A1),
   they appear in the verdicts. Images are paths relative to the folder (png/jpg/gif/webp, pixel art is shown
   unsmoothed with zoom). `sheet` (optional) is the full design sheet. `status` and `created` are filled in.
2. `$B designs add <folder>` publishes it (copied to `<board-root>/designs/<id>/`; `--replace` overwrites a round).
3. Each round: `$B designs list` - rounds with `[answered]` have verdicts. `$B designs get <id>` prints them
   (`--json` raw). verdicts.json: `{"submitted":..., "items":[{"kind":"finished|rework|merge","options":["S3","S4"],
   "note":"..."}], "note":"general note"}`.
4. Act on them (art workers), then `$B designs status <id> closed` and publish the next round under a new id.

## Art board (the app's "Art" tab) - every picture gets a permanent #ID
Put every screenshot, GIF, render, sprite, concept or UI mock you or a worker make into the art board, so the
user can see it and later say "go back to the sprite #12":
`$B gallery add <file> --folder "Characters/Dragon" --reason "why it was made" --title "Dragon idle - fire"
 --model <your model id, or the tool: PixelLab, Blender, Unity screenshot> --kind sprite|render|screenshot|gif|video|concept|ui|other
 --card T330 [--parent 7 --supersede] [--prompt "<generation prompt>"]` → prints `#13` and the stored path.
- Folders like a file tree: `Characters/<name>`, `Enemies/<name>`, `UI/<screen>`, `Screenshots/<milestone>`,
  `Renders/<topic>`, `Concepts/<topic>`. `--reason` is required; it is what the user sees under "More info".
- A new version of an existing picture: `--parent <old id> --supersede` (the old one becomes "older version").
- When a picture gets used: `$B gallery note 13 "used as Assets/Art/Dragon/dragon_idle.png"`.
- "Go back to #12": `$B gallery get 12` prints the stored file and its history - copy that file back to
  where it is used, then `$B gallery note 12 "restored as current"` and `$B gallery set 12 --status current`
  (and `--status superseded` on the replaced one).
- Rejected ideas: `$B gallery set <id> --status rejected` (kept, hidden by default).

## Builds ("Current version" on the Overview)
After every build the user can try, register it with the next version number:
`$B build add --version 0.0.4 --path "<Build/Game.exe | game.zip | app.apk | build folder>" --notes "what changed"
 --image <screenshot of the build> --card T88 --commit <short sha>` (the screenshot goes into the art board
under `Builds/<version>`). `$B build list` / `$B build current`. The app can start an .exe on the PC, open the
build folder, and offers single files (zip/apk/exe) for download on the phone.

## Files the user delivers ("Tasks for you")
The user drops files on the task's 📎 field; they land in `<board-root>/uploads/<U-number>/`, the status becomes
Delivered and Your result gets `📎 Files in <folder>: ...` (`$B round` prints it). Copy them where the task says.

## Chat answer buttons
In card chats, end a question with a ```choices``` JSON block (question, options with id+label, recommended,
why) - the app shows one button per option plus a "Claude's recommendation" button (see chats.py).

## Tool locks: heavy and light, with a queue (never poll)
The app keeps two machine-wide locks for all sessions and projects:
- **heavy** - one heavy job on the whole PC (Unity test runs, batchmode, builds, playtests);
  folder `C:/Users/<you>/Side_Projects/.heavy_lock`.
- **light** - a pool of 2 slots for lighter tool instances (an extra Unity editor, an emulator);
  folders `C:/Users/<you>/Unity/.unity_shared_slots/slot-1|2`.

```
L="python <orchestrator-app>/locks.py"
$L take heavy --what "PlayMode tests T73"   # TAKEN -> run the job, then:  $L release heavy
                                            # QUEUED -> stop waiting (see below)
$L ask heavy --what "full verify"           # your script creates the lock folder itself: only reserve
$L leave heavy                              # no longer needed (leave the queue / drop a reservation)
$L status
```
- `take`/`ask` return at once. On **QUEUED do not wait, sleep-loop or start a background poller**:
  note the job in your plan, end your turn or work on something that needs no lock. The app sends
  you **"lock free: heavy"** (or light) when it is your turn and keeps the slot reserved for you for
  15 minutes. Then run `take` again (answers TAKEN) or start your script, and release right after
  the job. A reservation you do not use passes to the next session.
- Never remove a lock folder you did not take; the user can free a stale one in the app.
- Scripts that still `mkdir` the folder and poll every 30 s keep working, but call them only after
  `ask` answered FREE (or after the "lock free" message), so they never sit in a poll loop.
- Going to sleep: release what you hold and `leave` the queues; after waking, `take` again for jobs
  that are still pending. A session that is asleep or closed when its turn comes is skipped.
