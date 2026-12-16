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
            if self.shutdown_at and not self.goodnight_running and time.time() > self.shutdown_at + 30:
                self.shutdown_at = None     # during Good night the watchdog handles this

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
        running = [c for c in self.cards if c.running]
        with self.lock:
            self.state.goodnight = [{"sessionId": c.session_id, "name": c.name, "cwd": c.cwd} for c in running]
            self.state.save()
            self._gn_targets = [c for c in running if c.mode == "active"]
            self._gn_pending = {c.session_id: c.name for c in self._gn_targets}   # not asleep yet
            self._gn_reached = set()
            self._gn_started = time.time()
            self.gn_stop = threading.Event()
            self.goodnight_running = True
        threading.Thread(target=self._goodnight_watch, args=(self.gn_stop,), daemon=True).start()
        threading.Thread(target=self._goodnight_run, args=(self.gn_stop,), daemon=True).start()
        return "started"

    # Two threads: _goodnight_run sends the hard sleep and starts the shutdown timer once every session is
    # done; _goodnight_watch checks every goodnight_check_min and, after goodnight_wait_min, starts the timer
    # no matter what went wrong. Only the user stops it (gn_stop: the Stop / Cancel button, or `shutdown /a`).
    def _goodnight_run(self, stop: threading.Event):
        try:
            self._goodnight_inner(stop)
        except Exception as e:  # noqa: BLE001 - the watchdog still shuts the PC down
            self.log(f"Good night: error - {e}")

    def _goodnight_inner(self, stop: threading.Event):
        targets, sent_at = self._gn_targets, self._gn_started
        if targets:
            self.log(f"Good night: sending hard sleep to {len(targets)} session(s)…")
            for c in targets:
                self.busy[c.session_id] = "good night: hard sleep…"
            self._gn_send(targets)
        announced = set()
        while not stop.is_set():
            live = core.read_live_sessions()
            for c in targets:
                sid = c.session_id
                if sid not in self._gn_pending:
                    continue
                reason = core.said_cannot_sleep(sid, sent_at)
                if reason:
                    if sid not in announced:
                        announced.add(sid)
                        self.log(f"Good night: {c.name} cannot sleep: {reason}. {self._gn_deadline_txt()}")
                    continue
                row = live.get(sid)
                done = row is None or (sid in self._gn_reached and row.get("status") == "idle"
                                       and row.get("statusUpdatedAt", 0) / 1000 > sent_at
                                       and time.time() - sent_at > 20)
                if done:
                    self._gn_pending.pop(sid, None)
                    self.busy[sid] = "hard sleep done ✓"
                    self.log(f"Good night: {c.name} is done ({len(self._gn_pending)} left)")
            if not self._gn_pending:
                self._start_shutdown(stop, "All sessions sleep.")
                return
            stop.wait(5)

    def _gn_deadline_txt(self) -> str:
        at = time.strftime("%H:%M", time.localtime(self._gn_started + self.cfg["goodnight_wait_min"] * 60))
        return f"The PC shuts down at {at} anyway unless you stop it"

    def _gn_send(self, targets):
        res = core.relay([c.name for c in targets], "good night", self.cfg)
        with self.lock:
            for c in targets:
                if res.get(c.name) == "ok":
                    self._gn_reached.add(c.session_id)
                    if c.session_id in self.state.known:
                        self.state.known[c.session_id]["sleep"] = "hard"
            self.state.save()
        failed = [f"{n} ({r})" for n, r in res.items() if r != "ok"]
        if failed:
            self.log("Good night: could not reach " + "; ".join(failed) + f". {self._gn_deadline_txt()}")

    def _start_shutdown(self, stop: threading.Event, why: str) -> bool:
        """Start the 2-minute shutdown timer once. False = it did not start (the watchdog tries again)."""
        with self.lock:
            if stop.is_set() or self.shutdown_at:
                return True
            heavy = core.heavy_running(self.cfg)
            if heavy:
                self.log("Good night: still open, will be closed by the shutdown: " + ", ".join(heavy))
            r = core.shutdown_pc(self.cfg)
            if r == "ok" or "1190" in r:    # 1190: a shutdown is already scheduled
                self.shutdown_at = time.time() + self.cfg["shutdown_delay_s"]
                self.log(f"{why} The PC shuts down in {round(self.cfg['shutdown_delay_s'] / 60)} minutes"
                         " - Cancel shutdown stops it.")
                return True
            self.log(f"{why} Shutdown: {r}")
            if self.cfg.get("dry_run"):
                self._gn_finish(stop)
                return True
            return False

    def _goodnight_watch(self, stop: threading.Event):
        step, limit = self.cfg["goodnight_check_min"] * 60, self.cfg["goodnight_wait_min"] * 60
        next_check, timer_at = self._gn_started + min(step, limit), None
        while not stop.wait(1):
            now = time.time()
            timer_at = self.shutdown_at or timer_at
            if timer_at:
                if now < timer_at + 60:
                    continue
                # the timer ran out but the PC is still on: stopped outside the app, or the shutdown failed
                if core.shutdown_aborted_since(self._gn_started):
                    self.log("Good night: the shutdown was cancelled outside the app.")
                    self._gn_finish(stop)
                    return
                self.log("Good night: the timer ran out but the PC is still on - trying again.")
                with self.lock:
                    self.shutdown_at = None
                timer_at, next_check = None, now
            if now < next_check:
                continue
            try:
                if now - self._gn_started >= limit:
                    next_check = now + 60      # if the command fails: again every minute
                    awake = ", ".join(self._gn_pending.values())
                    self._start_shutdown(stop, f"Good night: {self.cfg['goodnight_wait_min']} minutes are over"
                                         + (f", not asleep: {awake}." if awake else "."))
                else:
                    next_check = min(next_check + step, self._gn_started + limit)
                    awake = ", ".join(self._gn_pending.values())
                    if not awake:
                        self._start_shutdown(stop, "All sessions sleep.")
                        continue
                    self.log(f"Good night check: not asleep yet: {awake}. {self._gn_deadline_txt()}")
                    missed = [c for c in self._gn_targets
                              if c.session_id in self._gn_pending and c.session_id not in self._gn_reached]
                    if missed:   # never got the message: send it once more, without blocking the watchdog
                        threading.Thread(target=self._gn_send, args=(missed,), daemon=True).start()
            except Exception as e:  # noqa: BLE001 - the watchdog must survive
                self.log(f"Good night check: {e}")

    def _gn_finish(self, stop: threading.Event):
        stop.set()
        with self.lock:
            for c in self._gn_targets:
                self.busy.pop(c.session_id, None)
            self.shutdown_at = None
            self.goodnight_running = False

    def cancel_shutdown(self) -> str:
        """The user's stop: ends the timer, or a Good night whose timer has not started yet."""
        with self.lock:
            had_timer, running = self.shutdown_at is not None, self.goodnight_running
            if running:
                self._gn_finish(self.gn_stop)
            r = "ok" if running and not had_timer else core.cancel_shutdown()
            self.shutdown_at = None
        if running and not had_timer:
            self.log("Good night stopped - the PC stays on. Sessions that got the message stay in hard sleep.")
        else:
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
