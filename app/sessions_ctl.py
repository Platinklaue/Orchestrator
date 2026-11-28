"""Session control without UI: session cards, sleep / wake, good night, good morning.

Same behaviour as the first tkinter app (core.py does the low-level work); the web UI polls `snapshot()`.
"""
from __future__ import annotations

import threading
import time

import core


class SessionControl:
    def __init__(self, dry_run: bool = False):
        self.cfg = core.load_config()
        if dry_run:
            self.cfg["dry_run"] = True
        self.state = core.State()
        self.busy: dict[str, str] = {}
        self.goodnight_running = False
        self.shutdown_at: float | None = None
        self.messages: list[str] = []
        self.lock = threading.RLock()
        self.cards: list[core.Card] = []
        self.refresh()

    # ------------------------------------------------------------ state
    def log(self, text: str):
        with self.lock:
            self.messages.append(time.strftime("%H:%M:%S ") + text)
            self.messages = self.messages[-50:]

    def refresh(self):
        with self.lock:
            live = core.read_live_sessions()
            self.cards = core.sync(self.state, live)
            self.state.save()
            if self.shutdown_at and time.time() > self.shutdown_at + 30:
                self.shutdown_at = None

    def snapshot(self) -> dict:
        self.refresh()
        with self.lock:
            return {
                "cards": [{"id": c.session_id, "name": c.name, "cwd": c.cwd, "running": c.running,
                           "status": c.status, "sleep": c.sleep, "mode": c.mode,
                           "busy": self.busy.get(c.session_id)} for c in self.cards],
                "any_open": any(c.running for c in self.cards),
                "goodnight_running": self.goodnight_running,
                "goodnight_saved": [s["name"] for s in self.state.goodnight],
                "shutdown_in": max(0, int(self.shutdown_at - time.time())) if self.shutdown_at else None,
                "dry_run": bool(self.cfg.get("dry_run")),
                "messages": self.messages[-8:],
            }

    def _card(self, sid: str) -> core.Card:
        for c in self.cards:
            if c.session_id == sid:
                return c
        raise KeyError(sid)

    # ------------------------------------------------------------ actions
    def action(self, sid: str, what: str) -> str:
        if self.goodnight_running:
            return "Good night is running"
        c = self._card(sid)
        if what == "hide":
            if c.running:
                return "Running sessions always show"
            self.state.known[sid]["hidden"] = True
            self.state.save()
            return "hidden"
        if what in ("soft sleep", "hard sleep") and c.mode == "active":
            self._start_send(c, what)
            return "sending"
        if what == "wake up":
            if c.running:
                self._start_send(c, "wake up")
            else:
                self._launch(c.session_id, c.name, c.cwd)
                self.log(f"{c.name}: opened in a terminal with 'wake up'")
            return "ok"
        return f"'{what}' does not fit a {c.mode} session"

    def send_text(self, names: list[str], word: str) -> dict:
        return core.relay(names, word, self.cfg)

    def _start_send(self, c: core.Card, word: str):
        self.busy[c.session_id] = f"sending {word}…"
        threading.Thread(target=self._send, args=(c, word), daemon=True).start()

    def message(self, sid: str, text: str) -> str:
        """T68: relay free text from Charles (on the user's request) to a running session. Plain text
        only: a /command in it is not run by the receiver (cross-session messages never run commands)."""
        if self.goodnight_running:
            return "Good night is running"
        text = (text or "").strip()
        if not text:
            raise ValueError("empty message")
        c = self._card(sid)
        if not c.running:
            return f"'message' does not fit a {c.mode} session"
        self.busy[c.session_id] = "sending a message…"
        threading.Thread(target=self._send, args=(c, "message", core.charles_message(text)),
                         daemon=True).start()
        return "sending"

    def resume_with(self, sid: str, prompt: str | None = None, remote_control: str | bool | None = None) -> str:
        """T68: reopen a closed session in a terminal with a given first prompt (e.g. a slash command)."""
        if self.goodnight_running:
            return "Good night is running"
        c = self._card(sid)
        if c.running:
            return f"'resume' does not fit a {c.mode} session (it is still running)"
        self._launch(c.session_id, c.name, c.cwd, prompt=(prompt or "").strip() or None,
                     remote_control=remote_control)
        what = "with " + repr(prompt) if prompt else "without a prompt"
        self.log(f"{c.name}: opened in a terminal {what}" + (" + remote control" if remote_control else ""))
        return "ok"

    def close(self, sid: str, terminal: bool = True) -> str:
        """T70 (Charles, on the user's request): end a running session's claude process (process tree) and,
        with terminal=True, the shell of the terminal tab it runs in so the tab closes (see proctree.py).
        The pid comes from the live registry row and is checked with its procStart, so a reused pid is never
        touched. Relay sessions and the app itself are never closed. The transcript stays on disk, so the
        session can be reopened later (wake up)."""
        import os
        import proctree
        if self.goodnight_running:
            return "Good night is running"
        c = self._card(sid)
        if not c.running:
            return "'close' does not fit a closed session (it is not running)"
        if core._norm(c.cwd).startswith(core._norm(core.RELAY_DIR)):
            return "relay sessions are never closed"
        pid, start = int(c.row.get("pid") or 0), c.row.get("procStart")
        if not pid or not core.pid_alive(pid, start):
            return "'close' does not fit this session: its process is not running any more"
        try:
            plan, res = proctree.close_process(pid, start, terminal=bool(terminal), protect={os.getpid()},
                                               keep_names=set(self.cfg.get("heavy_processes") or []))
        except (ValueError, OSError) as e:
            self.log(f"{c.name}: could not close - {e}")
            return f"could not close: {e}"
        if not res["claude"]:
            self.log(f"{c.name}: could not close - claude did not end")
            return "could not close: claude did not end"
        extra = f", {len(res['descendants'])} child process(es)" if res["descendants"] else ""
        self.log(f"{c.name}: closed on request (claude ended{extra}; {plan.terminal_note})")
        with self.lock:
            k = self.state.known.get(c.session_id)
            if k is not None:
                k["sleep"] = None
            self.state.save()
        self.busy.pop(c.session_id, None)
        return "closing"

    def _send(self, c: core.Card, word: str, text: str | None = None):
        if text is not None:  # T68 free-text message: no sleep-state change
            res = core.relay([c.name], word, self.cfg, text=text).get(c.name)
            with self.lock:
                self.log(f"{c.name}: message sent" if res == "ok" else f"{c.name}: message failed - {res}")
                self.busy.pop(c.session_id, None)
            return
        res = core.relay([c.name], word, self.cfg).get(c.name)
        with self.lock:
            k = self.state.known.get(c.session_id, {})
            if res == "ok":
                k["sleep"] = None if word == "wake up" else word.split()[0]
                self.log(f"{c.name}: {word} sent")
            else:
                self.log(f"{c.name}: {word} failed - {res}")
            self.busy.pop(c.session_id, None)
            self.state.save()

    def _launch(self, sid, name, cwd, prompt="wake up", remote_control=None):
        with self.lock:
            self.state.pending_launch.append({"sessionId": sid, "cwd": cwd, "at": time.time()})
            if sid in self.state.known:
                self.state.known[sid]["sleep"] = None
            self.state.save()
        try:
            if prompt == "wake up" and not remote_control:
                core.open_in_terminal(sid, name, cwd, self.cfg)
            else:  # T68
                core.open_in_terminal(sid, name, cwd, self.cfg, prompt=prompt, remote_control=remote_control)
        except OSError as e:
            self.log(f"{name}: could not open a terminal - {e}")

    def open_new(self, cwd: str, name: str, prompt: str | None = None,
                 remote_control: str | bool | None = None, session_name: str | None = None):
        """Start a fresh Claude session in a repo (for projects with no session yet).
        T68: optional first prompt (claude's positional prompt, so a /command runs), --remote-control,
        and a display name (--name) for the new session."""
        import os
        import shutil
        import subprocess
        claude = core._claude_exe()
        prompt = (prompt or "").strip() or None
        rc = (remote_control if isinstance(remote_control, str) else (session_name or name)) if remote_control else None
        args = core.claude_args(prompt, rc, name=session_name)  # no T68 options -> [] as before
        wt = shutil.which("wt") if self.cfg.get("terminal", "wt") == "wt" else None
        if wt:
            subprocess.Popen([wt, "-w", "new", "--title", name, "-d", cwd, claude, *core.wt_safe(args)], cwd=cwd,
                             creationflags=core.CREATE_NO_WINDOW)
        else:
            subprocess.Popen([claude, *args], cwd=cwd if os.path.isdir(cwd) else None, creationflags=core.CREATE_NEW_CONSOLE)
        extra = (f" with {prompt!r}" if prompt else "") + (" + remote control" if remote_control else "")
        self.log(f"{name}: new Claude session opened{extra}")

    # ------------------------------------------------------------ good night / morning
    def goodnight(self) -> str:
        if self.goodnight_running:
            return "already running"
        if not any(c.running for c in self.cards):
            return "no open session"
        self.goodnight_running = True
        threading.Thread(target=self._goodnight, daemon=True).start()
        return "started"

    def _goodnight(self):
        try:
            self._goodnight_inner()
        finally:
            self.goodnight_running = False

    def _goodnight_inner(self):
        running = [c for c in self.cards if c.running]
        with self.lock:
            self.state.goodnight = [{"sessionId": c.session_id, "name": c.name, "cwd": c.cwd} for c in running]
            self.state.save()
        targets = [c for c in running if c.mode == "active"]
        sent_at = time.time()
        if targets:
            self.log(f"Good night: sending soft sleep to {len(targets)} session(s)…")
            for c in targets:
                self.busy[c.session_id] = "good night: soft sleep…"
            res = core.relay([c.name for c in targets], "good night", self.cfg)
            failed = {n: r for n, r in res.items() if r != "ok"}
            with self.lock:
                for c in targets:
                    self.state.known[c.session_id]["sleep"] = "soft"
                self.state.save()
            if failed:
                self._abort(targets, "could not reach " + "; ".join(f"{n} ({r})" for n, r in failed.items()))
                return
        deadline = sent_at + self.cfg["goodnight_wait_min"] * 60
        pending = {c.session_id: c.name for c in targets}
        while pending and time.time() < deadline:
            time.sleep(5)
            live = core.read_live_sessions()
            for sid, name in list(pending.items()):
                reason = core.said_cannot_sleep(sid, sent_at)
                if reason:
                    self._abort(targets, f"{name} cannot sleep: {reason}")
                    return
                row = live.get(sid)
                done = row is None or (row.get("statusUpdatedAt", 0) / 1000 > sent_at and row.get("status") == "idle"
                                       and time.time() - sent_at > 20)
                if done:
                    pending.pop(sid)
                    self.busy[sid] = "soft sleep done ✓"
                    self.log(f"Good night: {name} is done ({len(pending)} left)")
        if pending:
            self._abort(targets, f"no answer within {self.cfg['goodnight_wait_min']} min from " + ", ".join(pending.values()))
            return
        # Every session reported soft sleep and none named a program to wait for ('cannot sleep'),
        # so the PC shuts down whatever is still open (forced). Open heavy programs are only logged.
        heavy = core.heavy_running(self.cfg)
        if heavy:
            self.log("Good night: still open, will be closed by the shutdown: " + ", ".join(heavy))
        for c in targets:
            self.busy.pop(c.session_id, None)
        r = core.shutdown_pc(self.cfg)
        if r == "ok":
            self.shutdown_at = time.time() + self.cfg["shutdown_delay_s"]
            self.log("All sessions sleep. The PC shuts down in 2 minutes - Cancel shutdown stops it.")
        else:
            self.log(f"All sessions sleep. Shutdown: {r}")

    def _abort(self, targets, why: str):
        for c in targets:
            self.busy.pop(c.session_id, None)
        self.log(f"Good night: no shutdown - {why}. Every other session stays in soft sleep.")

    def cancel_shutdown(self) -> str:
        r = core.cancel_shutdown()
        self.shutdown_at = None
        self.log("Shutdown cancelled." if r == "ok" else f"Cancel shutdown: {r}")
        return r

    def goodmorning(self) -> str:
        rem = list(self.state.goodnight)
        if not rem:
            return "nothing to wake"
        for s in rem:
            self._launch(s["sessionId"], s["name"], s["cwd"])
            time.sleep(0.4)
        with self.lock:
            self.state.goodnight = []
            self.state.save()
        self.log(f"Good morning: reopened {len(rem)} session(s) with 'wake up'.")
        return "ok"
