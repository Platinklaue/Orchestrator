"""Session Orchestrator - logic (no UI).

Reads Claude Code's live session registry (~/.claude/sessions/<pid>.json), remembers every session it
has seen, sends the miro-orchestrator sleep words (soft sleep / hard sleep / wake up) to running sessions
through a short headless `claude -p` relay that uses ListAgents + SendMessage, reopens closed sessions in
a terminal with `claude --resume <id> "wake up"`, and runs the good night / good morning flow.
"""
from __future__ import annotations

import ctypes
import glob
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field

HOME = os.path.expanduser("~")
CLAUDE_DIR = os.path.join(HOME, ".claude")
SESSIONS_DIR = os.path.join(CLAUDE_DIR, "sessions")
PROJECTS_DIR = os.path.join(CLAUDE_DIR, "projects")
APP_DIR = os.path.join(os.environ.get("APPDATA", HOME), "SessionOrchestrator")
RELAY_DIR = os.path.join(APP_DIR, "relay")          # cwd of the relay; its sessions are hidden
STATE_FILE = os.path.join(APP_DIR, "state.json")
CONFIG_FILE = os.path.join(APP_DIR, "config.json")

DEFAULT_CONFIG = {
    "relay_model": "haiku",
    "relay_timeout_s": 180,
    "goodnight_wait_min": 20,          # skill: wait at most 20 minutes for every session
    "goodnight_check_min": 10,         # watchdog: check every 10 min; after goodnight_wait_min shut down anyway
    "shutdown_delay_s": 120,           # skill: 2-minute cancel window
    "heavy_processes": ["Unity.exe", "UnityHub.exe", "Unity Hub.exe"],
    "dry_run": False,                  # true = never actually shut the PC down
    "terminal": "wt",                  # "wt" (Windows Terminal) or "console"
}

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010


# ---------------------------------------------------------------- persistence
def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(_load_json(CONFIG_FILE, {}))
    if not os.path.exists(CONFIG_FILE):
        _save_json(CONFIG_FILE, cfg)
    return cfg


class State:
    """known: sessionId -> {name, cwd, lastSeen, sleep: None|'soft'|'hard', hidden}
    goodnight: list of {sessionId, name, cwd} closed by the last good night."""

    def __init__(self):
        d = _load_json(STATE_FILE, {})
        self.known: dict = d.get("known", {})
        self.goodnight: list = d.get("goodnight", [])
        self.pending_launch: list = d.get("pending_launch", [])

    def save(self):
        _save_json(STATE_FILE, {"known": self.known, "goodnight": self.goodnight,
                                "pending_launch": self.pending_launch})


# ---------------------------------------------------------------- live sessions
def pid_alive(pid: int, proc_start: str | None = None) -> bool:
    """True if pid runs and - when proc_start (FILETIME of process creation, from the registry) is
    given - it is still the same process. After a reboot Windows reuses pids, so a stale registry
    file can point at an unrelated program."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    from ctypes import wintypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return False
        if proc_start:
            t = [wintypes.FILETIME() for _ in range(4)]
            if not k32.GetProcessTimes(h, *(ctypes.byref(x) for x in t)):
                return False
            created = (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
            try:
                return abs(created - int(proc_start)) < 10_000_000  # within 1 s
            except ValueError:
                return True
        return True
    finally:
        k32.CloseHandle(h)


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p or ""))


def read_live_sessions() -> dict:
    """sessionId -> registry row, for running interactive/background sessions (relay sessions excluded)."""
    out = {}
    for path in glob.glob(os.path.join(SESSIONS_DIR, "*.json")):
        row = _load_json(path, None)
        if not isinstance(row, dict) or "sessionId" not in row:
            continue
        if row.get("kind") not in ("interactive", "background"):
            continue
        if _norm(row.get("cwd")).startswith(_norm(RELAY_DIR)):
            continue
        if not pid_alive(row.get("pid", 0), row.get("procStart")):
            continue
        prev = out.get(row["sessionId"])
        if prev is None or row.get("startedAt", 0) > prev.get("startedAt", 0):
            out[row["sessionId"]] = row
    return out


@dataclass
class Card:
    session_id: str
    name: str
    cwd: str
    running: bool
    status: str          # busy | idle | closed
    sleep: str | None    # None | soft | hard
    row: dict = field(default_factory=dict)

    @property
    def mode(self) -> str:
        """closed | sleeping | active - decides the card's buttons."""
        if not self.running:
            return "closed"
        return "sleeping" if self.sleep else "active"


def sync(state: State, live: dict) -> list[Card]:
    """Merge the live registry into the remembered sessions and return the cards."""
    now = time.time()
    # A resumed session may come back under a new id: match it to the launch we started.
    for sid, row in live.items():
        if sid in state.known:
            continue
        for p in list(state.pending_launch):
            started = row.get("startedAt", 0) / 1000
            if _norm(p["cwd"]) == _norm(row.get("cwd")) and started >= p["at"] - 5:
                old = state.known.pop(p["sessionId"], None)
                if old:
                    state.known[sid] = old
                state.pending_launch.remove(p)
                break
    state.pending_launch = [p for p in state.pending_launch if now - p["at"] < 300]

    for sid, row in live.items():
        k = state.known.setdefault(sid, {"sleep": None})
        k.update(name=row.get("name") or sid[:8], cwd=row.get("cwd", ""), lastSeen=now)
        k["hidden"] = False

    cards = []
    for sid, k in state.known.items():
        if k.get("hidden"):
            continue
        row = live.get(sid)
        cards.append(Card(sid, k.get("name", sid[:8]), k.get("cwd", ""), row is not None,
                          (row or {}).get("status", "closed"), k.get("sleep"), row or {}))
    order = {"active": 0, "sleeping": 1, "closed": 2}
    cards.sort(key=lambda c: (order[c.mode], c.name.lower()))
    return cards


# ---------------------------------------------------------------- commands
APP_TAG = "the user's Session Orchestrator desktop app (the user clicked the button)"

MESSAGES = {
    "soft sleep": "soft sleep - sent by {tag}. Please go into soft sleep now as the miro-orchestrator "
                  "skill describes (finish only what takes 10 minutes or less, WIP-commit the rest, write "
                  "SLEEP_STATE.md, save and close every program you started or used: Unity editor, Unity Hub, "
                  "game builds, emulators, dev servers, test browsers). No reply needed.",
    "hard sleep": "hard sleep - sent by {tag}. Please go into hard sleep now as the miro-orchestrator skill "
                  "describes (stop workers at once, WIP-commit every worktree, write SLEEP_STATE.md, merge "
                  "nothing). No reply needed.",
    "wake up": "wake up - sent by {tag}. Please wake up as the miro-orchestrator skill describes (read "
               "SLEEP_STATE.md, the status and settings, resume the saved workers, continue).",
    "board moved": "Board moved - sent by {tag}. This project's board now lives in the local Orchestrator app "
                   "instead of Miro (config.json says \"backend\": \"local\"). From your next round on, make no "
                   "Miro calls: read and write the board with board.py as described in the miro-orchestrator "
                   "skill's references/local-board.md (start each round with `board.py round`, apply worker "
                   "outbox files with `board.py apply-outbox`). Finish your current step first. No reply needed.",
    "good night":"Good night from {tag}: please go into hard sleep now, the PC shuts down after every "
                  "session is done. Stop all workers at once, finish nothing first, WIP-commit every worktree, "
                  "merge nothing, save your state file (SLEEP_STATE.md), release your locks, then close every program you started "
                  "or used in this session so the PC can shut down: save first (Unity: save scenes and the "
                  "project), then close the Unity editor and Unity Hub, game builds and players, emulators, "
                  "dev servers, watchers, Gradle/Node processes, test browsers and extra terminal windows you opened (not your own). Check "
                  "with tasklist that they are really gone; leave programs alone that the user opened "
                  "for themselves. Once every session is done the PC shuts down and force-closes whatever "
                  "is still open, so if a program must not be closed (unsaved work, a running build or "
                  "export), name it. Then stop. If you cannot sleep or the PC must wait for a program, end your final message with the line "
                  "'cannot sleep: <reason or program to wait for>' - the app shows it to the user and waits, but 20 "
                  "minutes after Good night started the PC shuts down anyway, so save everything before that. Do not reply "
                  "with SendMessage: the relay that sent this has already exited, and the app sees you are "
                  "done when you go idle.",
}


CHARLES_TAG = "[Message from Charles, the user's assistant, on the user's request]"


def charles_message(text: str) -> str:
    """Free text Charles relays for the user (T68), tagged so the receiver knows where it comes from.
    Note: it arrives as plain message text; a leading /command is NOT run by the receiving session."""
    return f"{CHARLES_TAG} {text.strip()}"


def _claude_exe() -> str:
    return shutil.which("claude") or shutil.which("claude.exe") or "claude"


def relay(names: list[str], word: str, cfg: dict, text: str | None = None) -> dict:
    """Send the message for `word` to each named running session. Returns name -> 'ok' | error text.
    `text` (T68) sends that exact text instead of a fixed MESSAGES entry (`word` is then only a label)."""
    os.makedirs(RELAY_DIR, exist_ok=True)
    msg = text if text is not None else MESSAGES[word].format(tag=APP_TAG)
    targets = "\n".join(f"- {n}" for n in names)
    prompt = (
        "You are a message relay for the user's Session Orchestrator app. Do exactly this and nothing else:\n"
        "1. Call ListAgents once.\n"
        "2. For each session below, call SendMessage with `to` set to that session's name exactly as the "
        "ListAgents row prints it and `message` set to the MESSAGE text verbatim.\n"
        "3. Print one line per session: `SENT <name>` or `FAILED <name>: <reason>`. No other text.\n\n"
        f"Sessions:\n{targets}\n\nMESSAGE:\n{msg}\n"
    )
    # Prompt goes over stdin: newlines in argv get cut by the claude.cmd shim on Windows.
    cmd = [_claude_exe(), "-p", "--model", cfg["relay_model"],
           "--allowedTools", "ListAgents", "SendMessage", "ToolSearch"]
    try:
        r = subprocess.run(cmd, cwd=RELAY_DIR, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=cfg["relay_timeout_s"], creationflags=CREATE_NO_WINDOW,
                           input=prompt)
        text = (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return {n: "relay timed out" for n in names}
    except OSError as e:
        return {n: f"could not start claude: {e}" for n in names}
    return parse_relay_output(names, text)


def parse_relay_output(names: list[str], text: str) -> dict:
    res = {}
    for n in names:
        if re.search(r"^\W*SENT\s+" + re.escape(n) + r"\W*$", text, re.M):
            res[n] = "ok"
        else:
            m = re.search(r"^\W*FAILED\s+" + re.escape(n) + r"\s*:?\s*(.*)$", text, re.M)
            res[n] = m.group(1).strip() if m else ("no confirmation from relay: " + text.strip()[-200:])
    return res


def claude_args(prompt: str | None = None, remote_control: str | bool | None = None,
                resume: str | None = None, name: str | None = None) -> list[str]:
    """argv after the claude executable (T68). `--remote-control [name]` takes an optional value, so it
    always gets an explicit name and comes first; the positional prompt comes last."""
    args: list[str] = []
    if remote_control:
        args += ["--remote-control", remote_control if isinstance(remote_control, str) else (name or "Claude")]
    if resume:
        args += ["--resume", resume]
    elif name:
        args += ["--name", name]
    if prompt:
        args.append(" ".join(prompt.split()))  # newlines get cut by the claude.cmd shim on Windows
    return args


def wt_safe(args: list[str]) -> list[str]:
    """Windows Terminal splits its command line at ';' - escape it (a no-op for the fixed old prompts)."""
    return [a.replace(";", r"\;") for a in args]


def open_in_terminal(session_id: str, name: str, cwd: str, cfg: dict, prompt: str | None = "wake up",
                     remote_control: str | bool | None = None):
    """Open a new terminal in cwd and resume the session with an initial prompt
    (T68: prompt may be None; remote_control adds --remote-control)."""
    claude = _claude_exe()
    cwd = cwd if os.path.isdir(cwd) else HOME
    args = claude_args(prompt, remote_control, resume=session_id, name=name)
    wt = shutil.which("wt") if cfg.get("terminal", "wt") == "wt" else None
    if wt:
        subprocess.Popen([wt, "-w", "new", "--title", name, "-d", cwd, claude, *wt_safe(args)],
                         cwd=cwd, creationflags=CREATE_NO_WINDOW)
    else:
        subprocess.Popen([claude, *args], cwd=cwd, creationflags=CREATE_NEW_CONSOLE)


def transcript_path(session_id: str) -> str | None:
    hits = glob.glob(os.path.join(PROJECTS_DIR, "*", session_id + ".jsonl"))
    return max(hits, key=os.path.getmtime) if hits else None


def said_cannot_sleep(session_id: str, since_epoch: float) -> str | None:
    """Return the reason if the session's assistant wrote 'cannot sleep: ...' after since_epoch."""
    path = transcript_path(session_id)
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 400_000))
            tail = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in tail:
        if "cannot sleep" not in line.lower():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("type") != "assistant":
            continue
        ts = row.get("timestamp", "")
        try:
            t = time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
        except ValueError:
            t = 0
        if t < since_epoch - 5:
            continue
        content = (row.get("message") or {}).get("content") or []
        texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
        for t in texts:
            m = re.search(r"^\W{0,3}cannot sleep\s*:\s*(.{0,160})$", t, re.I | re.M)
            if m:
                return m.group(1).strip() or "no reason given"
    return None


def heavy_running(cfg: dict) -> list[str]:
    try:
        out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                             creationflags=CREATE_NO_WINDOW).stdout.lower()
    except OSError:
        return []
    return [p for p in cfg["heavy_processes"] if f'"{p.lower()}"' in out]


def shutdown_pc(cfg: dict) -> str:
    if cfg.get("dry_run"):
        return "dry run: shutdown skipped"
    r = subprocess.run(["shutdown", "/s", "/f", "/t", str(cfg["shutdown_delay_s"]), "/c",
                        "Good night: all Claude sessions are asleep"],
                       capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    return "ok" if r.returncode == 0 else (r.stderr or r.stdout).strip()


def shutdown_aborted_since(epoch: float) -> bool:
    """True if a scheduled shutdown was aborted (`shutdown /a`, System log event 1075) since `epoch`."""
    ms = int((time.time() - epoch) * 1000)
    q = f"*[System[Provider[@Name='User32'] and (EventID=1075) and TimeCreated[timediff(@SystemTime) <= {ms}]]]"
    try:
        r = subprocess.run(["wevtutil", "qe", "System", "/q:" + q, "/c:1", "/f:text"], capture_output=True,
                           text=True, errors="replace", timeout=20, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "1075" in (r.stdout or "")


def cancel_shutdown() -> str:
    r = subprocess.run(["shutdown", "/a"], capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    return "ok" if r.returncode == 0 else (r.stderr or r.stdout).strip()
