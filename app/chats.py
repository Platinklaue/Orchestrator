"""In-app chats for "Todo: needs your input" cards (replaces the terminal dialog-session launcher).

The app runs the conversation as a real Claude Code session on this PC, headless, one `claude -p` call per
turn (`--session-id` for the first, `--resume` for the next), and shows it as a chat - on the desktop and,
through Tailscale, on the phone and laptop. Like the old launcher, each chat works in its own git worktree on
`decision/<T>-<stamp>` from origin/main and ends with the finishing protocol (decisions recorded, card updated,
commit, push, PR merged, `.session-done`).

State: <board-root>/chats/<chat-id>.json
  {id, card, title, session_id, cwd, repo, branch, agent, state: preparing|running|idle|done|failed,
   messages: [{role: user|assistant|tool|note, text, at}], created, updated}
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
BOARD_PY = os.path.join(HERE, "board.py").replace("\\", "/")
CREATE_NO_WINDOW = 0x08000000
_LOCK = threading.Lock()
PROCS: dict[str, subprocess.Popen] = {}
ACTIVE: set[str] = set()     # chats with a preparing/running background thread
STOPPED: set[str] = set()


class ChatError(Exception):
    pass


def claude_exe() -> str:
    exe = os.path.join(os.environ.get("APPDATA", ""), "npm", "node_modules", "@anthropic-ai", "claude-code", "bin",
                       "claude.exe")
    # the real exe, not the npm .cmd shim (the shim cuts arguments at newlines)
    return exe if os.path.isfile(exe) else (shutil.which("claude.exe") or shutil.which("claude") or "claude")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def chat_dir(root: str) -> str:
    return os.path.join(root, "chats")


def _path(root: str, cid: str) -> str:
    if not re.match(r"^[A-Za-z0-9_\-]+$", cid or ""):
        raise ChatError("bad chat id")
    return os.path.join(chat_dir(root), cid + ".json")


def load(root: str, cid: str) -> dict:
    try:
        with open(_path(root, cid), encoding="utf-8") as f:
            c = json.load(f)
    except FileNotFoundError:
        raise ChatError(f"no chat {cid}") from None
    if c["state"] in ("running", "preparing") and cid not in ACTIVE:
        c["state"] = "idle"     # the app restarted during a turn
    return c


def save(root: str, c: dict) -> None:
    os.makedirs(chat_dir(root), exist_ok=True)
    c["updated"] = _now()
    p = _path(root, c["id"])
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in c.items() if not k.startswith("_")}, f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def list_chats(root: str) -> list[dict]:
    d = chat_dir(root)
    if not os.path.isdir(d):
        return []
    out = []
    for f in os.listdir(d):
        if f.endswith(".json"):
            try:
                c = load(root, f[:-5])
            except (ChatError, ValueError):
                continue
            last = next((m for m in reversed(c["messages"]) if m["role"] == "assistant"), None)
            out.append({k: c.get(k) for k in ("id", "card", "title", "state", "created", "updated", "branch")} |
                       {"count": len(c["messages"]), "last": (last or {}).get("text", "")[:160]})
    out.sort(key=lambda c: c["updated"] or "", reverse=True)
    return out


def for_card(root: str, card: str) -> dict | None:
    """The newest chat of a card that is not finished (to reopen instead of starting a second one)."""
    for c in list_chats(root):
        if c["card"] == card and c["state"] != "done":
            return c
    return None


# ------------------------------------------------------------------ starting a chat
def _git(repo: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                          creationflags=CREATE_NO_WINDOW, timeout=180)


def _task_entry(repo: str, card: str) -> dict:
    for rel in ("Tools/Workflow/tasks.json", "tasks.json"):
        p = os.path.join(repo, rel)
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    t = json.load(f).get(card)
                if t:
                    return t
            except ValueError:
                pass
    return {}


def _agent_exists(repo: str, agent: str) -> bool:
    if not agent or agent == "general-purpose":
        return False
    return any(os.path.isfile(os.path.join(d, f"{agent}.md")) for d in
               (os.path.join(repo, ".claude", "agents"), os.path.expanduser("~/.claude/agents")))


def _prepare_worktree(repo: str, card: str) -> tuple[str, str, str]:
    """(cwd, branch, note). Own worktree from origin/main, else from HEAD, else the repo itself."""
    if not os.path.isdir(os.path.join(repo, ".git")) and _git(repo, "rev-parse", "--git-dir").returncode != 0:
        return repo, "", "no git repo - working in the project folder"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    branch = f"decision/{card}-{stamp}"
    wt = os.path.join(os.path.dirname(repo), os.path.basename(repo) + "_sessions", f"{card}-{stamp}")
    os.makedirs(os.path.dirname(wt), exist_ok=True)
    base = "origin/main"
    if _git(repo, "fetch", "--quiet", "origin", "main").returncode != 0:
        base = "HEAD"
    r = _git(repo, "worktree", "add", "--quiet", "-b", branch, wt, base)
    if r.returncode != 0 or not os.path.isdir(wt):
        return repo, "", "could not create a worktree (" + (r.stderr or r.stdout).strip()[:200] + ") - working in the project folder"
    _git(wt, "lfs", "checkout")
    return wt, branch, f"worktree {wt} on {branch} from {base}"


def finishing_protocol(card: str, board_root: str, branch: str) -> str:
    b = f'python {BOARD_PY} --root "{board_root}"'
    git = (f"""1. git add the changed files and commit: '{card}: <short summary>' with the trailer
   'Co-Authored-By: Claude <noreply@anthropic.com>'.
2. git push -u origin HEAD
3. gh pr create --base main --head {branch} --title '{card}: <short summary>' --body '<decisions in 3-6 bullets>'
4. gh pr merge --merge --delete-branch
   If main moved on: git fetch origin main; git rebase origin/main (keep both sides in doc conflicts),
   git push --force-with-lease, then retry the merge. Without a GitHub remote or gh, just commit on {branch};
   the orchestrator merges decision/* branches in its next round.""" if branch else
           "1. Commit nothing yourself (no branch was created); the orchestrator picks the changes up.")
    return f"""
== How this chat works ==
You talk with the user in the Orchestrator app's chat (desktop, phone or laptop). Ask one question at a time
and keep messages short enough to read on a phone. Whenever you ask the user to decide something, end that
message with a choices block - the app turns it into answer buttons, one per option plus a "Claude's
recommendation" button (the user can still type an own answer):
```choices
{{"question": "Which HUD layout?", "options": [{{"id": "1", "label": "Minimal - only HP, saves screen space"}},
 {{"id": "2", "label": "Full - HP, mana, buffs; busier"}}], "recommended": "2", "why": "players asked for buff info"}}
```
2-8 options, each label one line with its trade-off. "recommended" is one option id, or a combination written
out when you would mix options (e.g. "1 + the buff row from 2"). JSON must be valid. Write the options only in
the block (not again as a list above it), and leave the block out when you are not asking anything. Change files with the Edit/Write tools (no shell heredocs or
`>>` redirects), and call board.py exactly as shown below - full path, no shell variables like $B.
The project board lives in the Orchestrator app; use
`{b} ...` to read or change it (e.g. `{b} get kanban {card}`); never use Miro.

== Finishing protocol (do this yourself, without asking again) ==
{"You are working in your own git worktree on branch '" + branch + "'." if branch else ""}
When the card's questions are answered and the decisions are written (Docs/DECISIONS.md "## {card} ...", date,
"Decided by the user", plus the spec), and the user does not need to answer anything else:
0. Update the card: {b} set kanban {card} Status=Done Progress=100 Ready=Ready Description="▰▰▰▰▰▰▰▰▰▰ 100% | Decided (DECISIONS {card}): <one line>"
   If building the decided feature is still to do: Status="Todo: Claude can do" Owner=Claude Ready=Ready Progress=30
   and a matching description. New build cards: `{b} next T`, then `{b} add kanban Title="T<nn> ..." ...`.
{git}
5. Tell the user in one line what was decided and merged, then create the file .session-done in your working
   folder (bash: touch .session-done). The app then closes this chat.
If the user wants to stop early, still record and commit what was decided, then touch .session-done.
"""


ALLOWED = ["Bash(git add:*)", "Bash(git commit:*)", "Bash(git push:*)", "Bash(git fetch:*)", "Bash(git rebase:*)",
           "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)", "Bash(gh pr create:*)", "Bash(gh pr merge:*)",
           "Bash(gh pr view:*)", "Bash(touch .session-done)", f"Bash(python {BOARD_PY}:*)", "Read", "Grep", "Glob",
           "Edit", "Write",
           # read-only shell helpers (compound commands like `cd X; grep ...` need every part allowed)
           "Bash(cd:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(head:*)", "Bash(tail:*)", "Bash(grep:*)", "Bash(sed -n:*)",
           "Bash(wc:*)", "Bash(git ls-files:*)", "Bash(git show:*)", "Bash(git branch:*)", "Bash(for:*)"]


def start(root: str, project: dict, card: str, title: str, description: str, log=print) -> dict:
    """Create the chat file now; prepare the worktree and run Claude's opening turn in the background."""
    existing = for_card(root, card)
    if existing:
        return load(root, existing["id"])
    repo = project.get("repo") or ""
    if not os.path.isdir(repo):
        raise ChatError(f"{project['name']}: repo folder not found ({repo or 'unknown'})")
    cid = f"{card}-{time.strftime('%Y%m%d-%H%M%S')}"
    c = {"id": cid, "card": card, "title": title, "project": project["name"], "repo": repo, "board_root": root,
         "session_id": str(uuid.uuid4()), "cwd": "", "branch": "", "agent": "", "state": "preparing",
         "messages": [{"role": "note", "text": "Preparing a workspace and reading the project…", "at": _now()}],
         "created": _now(), "turns": 0}
    save(root, c)
    ACTIVE.add(cid)

    def prep():
        try:
            entry = _task_entry(repo, card)
            cwd, branch, note = _prepare_worktree(repo, card)
            agent = entry.get("agent", "")
            c.update(cwd=cwd, branch=branch, agent=agent if _agent_exists(repo, agent) else "")
            c["messages"] = [{"role": "note", "text": note + (f" · agent {c['agent']}" if c["agent"] else ""), "at": _now()}]
            prompt = entry.get("prompt") or (
                f"You are the dialog partner for board card {card} \"{title}\" in the project {project['name']}.\n"
                f"Card description: {description or '(none)'}\n\n"
                "Talk this card through with the user and settle it. First read what you need (the spec and plan in "
                "Docs/, Docs/DECISIONS.md, related cards via board.py, the relevant code). Then open with a 2-3 line "
                "summary of the question and your first question with 3-8 concrete options in a choices block "
                "(one line each with the trade-off, your recommendation and why). One question at a time, the user's language, accept "
                "'you decide'.")
            save(root, c)
            _run_turn(root, c, prompt, first=True)
        except Exception as e:  # noqa: BLE001 - shown in the chat
            c["state"] = "failed"
            c["messages"].append({"role": "note", "text": f"Could not start: {e}", "at": _now()})
            save(root, c)
        finally:
            ACTIVE.discard(cid)
    threading.Thread(target=prep, daemon=True).start()
    return c


def send(root: str, cid: str, text: str) -> dict:
    c = load(root, cid)
    if c["state"] in ("running", "preparing"):
        raise ChatError("Claude is still answering - wait or press Stop")
    if c["state"] == "done":
        raise ChatError("This chat is finished")
    if not text.strip():
        raise ChatError("empty message")
    c["messages"].append({"role": "user", "text": text.strip(), "at": _now()})
    c["state"] = "running"
    save(root, c)
    ACTIVE.add(cid)
    threading.Thread(target=_run_turn, args=(root, c, text.strip(), False), daemon=True).start()
    return c


def stop(root: str, cid: str) -> None:
    """Kill the running turn; the turn thread notes "Stopped." and sets the chat idle."""
    p = PROCS.get(cid)
    if p and p.poll() is None:
        STOPPED.add(cid)
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)


def _tool_line(block: dict) -> str:
    name, inp = block.get("name", "tool"), block.get("input") or {}
    detail = inp.get("command") or inp.get("file_path") or inp.get("pattern") or inp.get("description") or ""
    return f"{name}: {str(detail)[:140]}" if detail else name


def _run_turn(root: str, c: dict, prompt: str, first: bool) -> None:
    ACTIVE.add(c["id"])
    c["state"] = "running"
    save(root, c)
    proto = os.path.join(chat_dir(root), c["id"] + ".protocol.txt")
    with open(proto, "w", encoding="utf-8") as f:
        f.write(finishing_protocol(c["card"], root, c["branch"]))
    args = [claude_exe(), "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits",
            "--allowedTools", *ALLOWED, "--add-dir", root, "--append-system-prompt-file", proto]
    if c.get("agent"):
        args += ["--agent", c["agent"]]
    args += ["--session-id", c["session_id"]] if first else ["--resume", c["session_id"]]
    err = ""
    try:
        p = subprocess.Popen(args, cwd=c["cwd"] or c["repo"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                             creationflags=CREATE_NO_WINDOW)
        PROCS[c["id"]] = p
        p.stdin.write(prompt)
        p.stdin.close()
        last_save = 0.0
        for line in p.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "assistant" and not ev.get("parent_tool_use_id"):
                for b in ev.get("message", {}).get("content", []):
                    if b.get("type") == "text" and b.get("text", "").strip():
                        c["messages"].append({"role": "assistant", "text": b["text"].strip(), "at": _now()})
                    elif b.get("type") == "tool_use":
                        c["messages"].append({"role": "tool", "text": _tool_line(b), "at": _now()})
            elif ev.get("type") == "result":
                for d in ev.get("permission_denials") or []:
                    c["messages"].append({"role": "note", "text": f"Skipped a blocked command (Claude used another way): "
                                          f"{_tool_line({'name': d.get('tool_name'), 'input': d.get('tool_input')})}",
                                          "at": _now()})
                if ev.get("is_error"):
                    err = str(ev.get("result") or ev.get("subtype"))
            if time.time() - last_save > 0.4:
                save(root, c)
                last_save = time.time()
        p.wait()
        if p.returncode not in (0, None) and not err:
            err = (p.stderr.read() or "")[-400:].strip() or f"exit code {p.returncode}"
    except Exception as e:  # noqa: BLE001
        err = str(e)
    finally:
        PROCS.pop(c["id"], None)
    c["turns"] = c.get("turns", 0) + 1
    if c["id"] in STOPPED:
        STOPPED.discard(c["id"])
        c["messages"].append({"role": "note", "text": "Stopped.", "at": _now()})
    elif err:
        c["messages"].append({"role": "note", "text": f"Error: {err}", "at": _now()})
    marker = os.path.join(c["cwd"] or c["repo"], ".session-done")
    if os.path.exists(marker):
        c["state"] = "done"
        c["messages"].append({"role": "note", "text": "Chat finished - decisions recorded." + _cleanup(c), "at": _now()})
    else:
        c["state"] = "idle"
    save(root, c)
    ACTIVE.discard(c["id"])


def _cleanup(c: dict) -> str:
    """Remove the worktree when its work is merged or nothing is left in it (like launch-task.ps1)."""
    wt, repo, branch = c["cwd"], c["repo"], c["branch"]
    marker = os.path.join(wt or repo, ".session-done")
    if not branch or not wt or os.path.normcase(wt) == os.path.normcase(repo):
        try:
            os.remove(marker)
        except OSError:
            pass
        return ""
    dirty = [ln for ln in _git(wt, "status", "--porcelain").stdout.splitlines() if ".session-done" not in ln]
    # Commits on the branch that are not in main yet (after the PR merge, origin/main contains them).
    _git(wt, "fetch", "--quiet", "origin", "main")
    bases = [b for b in ("origin/main", "main") if _git(wt, "rev-parse", "--verify", "--quiet", b).returncode == 0]
    r = _git(wt, "rev-list", "--count", "HEAD", "--not", *bases) if bases else None
    unpushed = r is None or r.returncode != 0 or r.stdout.strip() != "0"
    if dirty or unpushed:
        return f" Unmerged work is kept in {wt} (branch {branch}); the orchestrator merges it."
    _git(repo, "worktree", "remove", "--force", wt)
    _git(repo, "branch", "-D", branch)
    return " Workspace cleaned up."
