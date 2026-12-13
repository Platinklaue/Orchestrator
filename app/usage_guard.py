"""Usage guard: watch the 5-hour usage limit and pause / resume the Claude sessions around it.

Source of the numbers: usage_status.py (the Claude Code status line) writes
%APPDATA%/SessionOrchestrator/usage.json with rate_limits.five_hour / seven_day {used_percentage, resets_at}
every time a terminal session gets a reply - i.e. whenever usage changes.

At `usage_pause_pct` (default 90 %) the guard soft-sleeps every active session (like Good night, without the
shutdown) and remembers them; `usage_wake_delay_min` after the window resets it sends them "wake up" (closed
ones are reopened in a terminal). The same happens at `usage_week_stop_pct` (default 98 %) of the weekly limit:
the sessions are paused until the weekly reset. A 5-hour pause is not woken while the week is at that limit.
UI-free (no web code here) so it can move into another host app later.
"""
from __future__ import annotations

import json
import os
import threading
import time

import core

USAGE_FILE = os.path.join(core.APP_DIR, "usage.json")
STATE_FILE = os.path.join(core.APP_DIR, "usage_guard.json")
DEFAULTS = {"usage_auto_pause": True, "usage_pause_pct": 90, "usage_wake_delay_min": 3, "usage_week_stop_pct": 98}

PAUSE_TEXT = ("Usage pause - sent by {tag}: the 5-hour usage limit is at {pct:.0f}% (resets {reset}). Please go "
              "into soft sleep now as the miro-orchestrator skill describes, but keep it short to save usage: finish "
              "only what takes 5 minutes or less, WIP-commit the rest, write SLEEP_STATE.md (first line: 'usage "
              "pause'), then stop. Keep your programs open (no shutdown follows). The app sends you 'wake up' "
              "after the reset. Do not reply with SendMessage.")
WEEK_PAUSE_TEXT = ("Usage pause - sent by {tag}: the WEEKLY usage limit is at {pct:.0f}% (resets {reset}). Please go "
                   "into soft sleep now as the miro-orchestrator skill describes, but keep it short to save usage: "
                   "finish only what takes 5 minutes or less, WIP-commit the rest, write SLEEP_STATE.md (first line: "
                   "'usage pause'), then stop. Keep your programs open (no shutdown follows). The app sends you "
                   "'wake up' after the weekly reset. Do not reply with SendMessage.")


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return default


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def read_usage() -> dict:
    """The newest numbers, with windows whose reset time has passed dropped (they are 0 % again)."""
    u = _read(USAGE_FILE, {})
    now = time.time()
    for k in ("five_hour", "seven_day"):
        w = u.get(k)
        if w and w.get("resets_at") and w["resets_at"] <= now:
            u[k] = {"used_percentage": 0, "resets_at": None, "reset_passed": True}
    return u


class UsageGuard:
    def __init__(self, sc):
        self.sc = sc            # SessionControl
        self.state = _read(STATE_FILE, {"paused": None, "handled_window": None, "note": ""})
        self.lock = threading.Lock()

    def cfg(self) -> dict:
        return {k: self.sc.cfg.get(k, v) for k, v in DEFAULTS.items()}

    def snapshot(self) -> dict:
        u = read_usage()
        return {"five_hour": u.get("five_hour"), "seven_day": u.get("seven_day"), "updated": u.get("updated"),
                "paused": self.state.get("paused"), "note": self.state.get("note", ""), **self.cfg()}

    def set_config(self, **kw) -> dict:
        cfg = dict(self.sc.cfg)
        for k, v in kw.items():
            if k in DEFAULTS and v is not None:
                cfg[k] = type(DEFAULTS[k])(v)
        self.sc.cfg.update(cfg)
        core._save_json(core.CONFIG_FILE, self.sc.cfg)
        return self.cfg()

    def _save(self):
        _write(STATE_FILE, self.state)

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001 - keep watching
                self.sc.log(f"Usage guard: {e}")
            time.sleep(20)

    def tick(self):
        with self.lock:
            c, now = self.cfg(), time.time()
            u = _read(USAGE_FILE, {})
            fh = u.get("five_hour") or {}
            paused = self.state.get("paused")
            if paused:
                if now >= (paused.get("resets_at") or 0) + c["usage_wake_delay_min"] * 60:
                    self._resume(paused, u, c)
                return
            if not c["usage_auto_pause"] or self.sc.goodnight_running or self.sc.shutdown_at:
                return
            wk = u.get("seven_day") or {}
            wpct, wres = wk.get("used_percentage"), wk.get("resets_at")
            if (wpct is not None and wres and wres > now and wpct >= c["usage_week_stop_pct"]
                    and self.state.get("handled_week") != wres):
                self.state["handled_week"] = wres     # once per week window (the user can wake them early)
                self.pause(wpct, wres, week=True)
                return
            pct, resets = fh.get("used_percentage"), fh.get("resets_at")
            if pct is None or not resets or resets <= now or pct < c["usage_pause_pct"]:
                return
            if self.state.get("handled_window") == resets:
                return      # already paused (or the user woke them) in this window
            self.state["handled_window"] = resets
            self.pause(pct, resets)

    def pause(self, pct: float, resets: float, week: bool = False) -> str:
        self.sc.refresh()
        targets = [c for c in self.sc.cards if c.running and c.mode == "active"]
        reset_txt = time.strftime("%a %H:%M" if week else "%H:%M", time.localtime(resets))
        label = "Weekly usage" if week else "5h usage"
        if not targets:
            self.state["note"] = f"{label} at {pct:.0f}% - no active session to pause"
            self._save()
            return self.state["note"]
        names = [c.name for c in targets]
        self.state["paused"] = {"at": time.time(), "pct": pct, "resets_at": resets, "week": week,
                                "sessions": [{"id": c.session_id, "name": c.name} for c in targets]}
        self.state["note"] = f"{label} at {pct:.0f}%: paused {len(names)} session(s) - wake-up after {reset_txt}"
        self._save()
        self.sc.log(f"{label} {pct:.0f}%: soft-sleeping {', '.join(names)} until {reset_txt}")
        threading.Thread(target=self._send_pause, args=(targets, pct, reset_txt, week), daemon=True).start()
        return self.state["note"]

    def _send_pause(self, targets, pct, reset_txt, week=False):
        text = (WEEK_PAUSE_TEXT if week else PAUSE_TEXT).format(
            tag="the user's Session Orchestrator app (automatic usage pause the user set up)", pct=pct, reset=reset_txt)
        res = core.relay([c.name for c in targets], "usage pause", self.sc.cfg, text=text)
        with self.sc.lock:
            for c in targets:
                if res.get(c.name) == "ok" and c.session_id in self.sc.state.known:
                    self.sc.state.known[c.session_id]["sleep"] = "soft"
            self.sc.state.save()
        failed = [f"{n} ({r})" for n, r in res.items() if r != "ok"]
        if failed:
            self.sc.log("Usage pause: could not reach " + "; ".join(failed))

    def _resume(self, paused, u, c):
        wk = (u.get("seven_day") or {})
        wk_pct = wk.get("used_percentage") if (wk.get("resets_at") or 0) > time.time() else 0
        if wk_pct is not None and wk_pct >= c["usage_week_stop_pct"]:
            when = time.strftime("%a %H:%M", time.localtime(wk["resets_at"]))
            self.state["note"] = f"Weekly limit at {wk_pct:.0f}% - sessions stay asleep (week resets {when})"
            # try again after the weekly reset
            paused["resets_at"] = wk["resets_at"]
            paused["week"] = True
            self._save()
            return
        self.state["paused"] = None
        woke, running = [], []
        self.sc.refresh()
        cards = {c.session_id: c for c in self.sc.cards}
        for s in paused["sessions"]:
            c = cards.get(s["id"])
            if c is None:
                continue
            if c.running:
                running.append(c)          # open sessions: one relay with an honest "automatic" wake text
            elif self.sc.action(s["id"], "wake up") == "ok":
                woke.append(s["name"])     # closed meanwhile: reopened in a terminal with "wake up"
        if running:
            woke += [c.name for c in running]
            threading.Thread(target=self._send_wake, args=(running, paused.get("week")), daemon=True).start()
        self.state["note"] = f"Usage reset - woke {', '.join(woke) or 'no session'} at {time.strftime('%H:%M')}"
        self._save()
        self.sc.log(self.state["note"])

    def _send_wake(self, cards, week=False):
        text = ("wake up - sent by the user's Session Orchestrator app (automatic: the "
                + ("weekly" if week else "5-hour") + " usage limit has "
                "reset). Please wake up as the miro-orchestrator skill describes (read SLEEP_STATE.md, the status "
                "and settings, resume the saved workers, continue).")
        res = core.relay([c.name for c in cards], "wake up", self.sc.cfg, text=text)
        with self.sc.lock:
            for c in cards:
                if res.get(c.name) == "ok" and c.session_id in self.sc.state.known:
                    self.sc.state.known[c.session_id]["sleep"] = None
            self.sc.state.save()
        failed = [f"{n} ({r})" for n, r in res.items() if r != "ok"]
        if failed:
            self.sc.log("Usage wake-up: could not reach " + "; ".join(failed))

    def wake_now(self) -> str:
        with self.lock:
            paused = self.state.get("paused")
            if not paused:
                return "nothing paused"
            self._resume(paused, {}, {**self.cfg(), "usage_week_stop_pct": 101})
            return self.state["note"]
