"""Machine-wide tool locks with a queue: heavy (one heavy job on the PC) and light (a small pool of slots).

A lock slot is a folder (the same folders the project scripts already use, so old scripts keep working):
  heavy: C:/Users/<you>/Side_Projects/.heavy_lock               (1 slot)
  light: C:/Users/<you>/Unity/.unity_shared_slots/slot-1..N     (N slots, default 2)
A slot is held while its folder exists; owner.txt says who holds it.

Sessions never poll. They run
  python locks.py take heavy --what "PlayMode tests"
which either takes a free slot (TAKEN) or puts the session in the queue (QUEUED) and returns at once; the session
then ends its turn or does other work. The app's LockKeeper watches the folders: when a slot becomes free it
reserves it for the next session in the queue and sends that session a "lock free" message (one relay, no
listener in the session). The reserved session then runs `take` again (TAKEN) or starts a script that takes the
folder itself (`ask` mode). A reservation that is not used within `lock_grace_min` passes to the next session.

CLI: take | ask | release | leave | status   (see `python locks.py -h`)
The session is identified by CLAUDE_CODE_SESSION_ID, which Claude Code sets in every session's shell.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
import urllib.request

import core

STATE_FILE = os.path.join(core.APP_DIR, "locks.json")
MUTEX = os.path.join(core.APP_DIR, "locks.mutex")
HOME = os.path.expanduser("~").replace("\\", "/")
DEFAULT_LOCKS = {
    "heavy": {"paths": [f"{HOME}/Side_Projects/.heavy_lock"],
              "about": "one heavy job on the whole PC (Unity test runs, builds, playtests)"},
    "light": {"paths": [f"{HOME}/Unity/.unity_shared_slots/slot-{i}" for i in (1, 2)],
              "about": "slot pool for lighter tool instances (an extra Unity editor, emulator)"},
}
DEFAULT_GRACE_MIN = 15
APP_URL = "http://127.0.0.1:8765"


# ---------- shared state (CLI and app) ----------

def lock_defs(cfg: dict | None = None) -> dict:
    cfg = cfg if cfg is not None else core.load_config()
    defs = {k: dict(v) for k, v in DEFAULT_LOCKS.items()}
    for k, v in (cfg.get("locks") or {}).items():
        defs[k] = {**defs.get(k, {}), **v}
    return defs


class _Mutex:
    """Cross-process mutex for locks.json (mkdir is atomic on Windows too)."""
    def __enter__(self):
        os.makedirs(core.APP_DIR, exist_ok=True)
        t0 = time.time()
        while True:
            try:
                os.mkdir(MUTEX)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(MUTEX) > 30:   # a crashed holder
                        os.rmdir(MUTEX)
                        continue
                except OSError:
                    pass
                if time.time() - t0 > 10:
                    raise RuntimeError("locks.json is busy")
                time.sleep(0.05)

    def __exit__(self, *a):
        try:
            os.rmdir(MUTEX)
        except OSError:
            pass


def _load() -> dict:
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            st = json.load(f)
    except (FileNotFoundError, ValueError):
        st = {}
    st.setdefault("queues", {})
    st.setdefault("reserved", {})
    st.setdefault("held", {})
    st.setdefault("log", [])
    return st


def _save(st: dict):
    st["log"] = st["log"][-60:]
    core._save_json(STATE_FILE, st)


def _log(st: dict, text: str):
    st["log"].append({"at": time.time(), "text": text})


def owner_of(path: str) -> str:
    try:
        with open(os.path.join(path, "owner.txt"), encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return "(no owner.txt)"


def _held(defs: dict, kind: str) -> list[str]:
    return [p for p in defs[kind]["paths"] if os.path.isdir(p)]


def _free_count(st, defs, kind, now, except_sid=None) -> int:
    res = [r for r in st["reserved"].get(kind, []) if r["until"] > now and r["sid"] != except_sid]
    return len(defs[kind]["paths"]) - len(_held(defs, kind)) - len(res)


def _app_running() -> bool:
    try:
        with urllib.request.urlopen(APP_URL + "/api/ping", timeout=1):
            return True
    except Exception:  # noqa: BLE001
        return False


# ---------- CLI ----------

def _me(a) -> str:
    sid = a.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        sys.exit("No session id: run this inside a Claude Code session (CLAUDE_CODE_SESSION_ID) or pass --session.")
    return sid


def _queue_entry(a, sid, mode):
    return {"sid": sid, "what": a.what or "", "project": os.path.basename(os.getcwd()), "mode": mode,
            "at": time.time()}


def cmd_take(a, mode="take"):
    sid, kind, now = _me(a), a.kind, time.time()
    defs = lock_defs()
    if kind not in defs:
        sys.exit(f"Unknown lock '{kind}'. Locks: {', '.join(defs)}")
    with _Mutex():
        st = _load()
        q = st["queues"].setdefault(kind, [])
        res = st["reserved"].setdefault(kind, [])
        mine = next((r for r in res if r["sid"] == sid and r["until"] > now), None)
        queued = next((e for e in q if e["sid"] == sid), None)
        a.what = a.what or (mine or queued or {}).get("what", "")
        for p in _held(defs, kind):
            if sid in owner_of(p):
                print(f"TAKEN {kind}: you already hold {p}")
                return 0
        ahead = [e for e in q if e["sid"] != sid]
        # A free slot is yours if it is reserved for you, or nobody waits (or the app is not there to hand it on).
        can = mine is not None or (_free_count(st, defs, kind, now) > 0 and (not ahead or not _app_running()))
        if can:
            if mode == "ask":
                # the session's own script creates the folder; keep a reservation until it appears
                if not mine:
                    res.append({**_queue_entry(a, sid, "ask"), "until": now + 60 * _grace()})
                st["queues"][kind] = [e for e in q if e["sid"] != sid]
                _log(st, f"{kind}: free for {a.what or sid[:8]} (script takes it)")
                _save(st)
                print(f"FREE {kind}: start your script now - it takes the lock folder itself. "
                      f"Release = your script's cleanup.")
                return 0
            free = [p for p in defs[kind]["paths"] if not os.path.isdir(p)]
            for p in free:
                try:
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    os.mkdir(p)
                except FileExistsError:
                    continue
                with open(os.path.join(p, "owner.txt"), "w", encoding="utf-8") as f:
                    f.write(f"{os.path.basename(os.getcwd())} - {a.what or 'work'} - "
                            f"{time.strftime('%Y-%m-%d %H:%M:%S')} [session {sid}]\n")
                st["reserved"][kind] = [r for r in res if r["sid"] != sid]
                st["queues"][kind] = [e for e in q if e["sid"] != sid]
                st["held"].setdefault(kind, [])
                _log(st, f"{kind}: taken by {os.path.basename(os.getcwd())} ({a.what or 'work'})")
                _save(st)
                print(f"TAKEN {kind}: {p}\nRelease it as soon as the job is done: "
                      f"python {os.path.abspath(__file__)} release {kind}")
                return 0
        # queue (once)
        if not any(e["sid"] == sid for e in q):
            q.append(_queue_entry(a, sid, mode))
            _log(st, f"{kind}: {os.path.basename(os.getcwd())} queued ({a.what or 'work'})")
        else:
            for e in q:
                if e["sid"] == sid:
                    e["mode"], e["what"] = mode, a.what or e["what"]
        pos = next(i for i, e in enumerate(q) if e["sid"] == sid) + 1
        _save(st)
    holders = "; ".join(owner_of(p) for p in _held(defs, kind)) or "reserved for the session ahead of you"
    print(f"QUEUED {kind}: position {pos} (held by: {holders}).\n"
          f"Do not wait or poll. End your turn or do other work: the Orchestrator app sends you a "
          f"'lock free: {kind}' message when it is your turn.")
    if not _app_running():
        print("WARNING: the Orchestrator app is not running, so nobody will notify you. Start it, or try again later.")
    return 3


def cmd_release(a):
    sid, kind = _me(a), a.kind
    defs = lock_defs()
    released = []
    with _Mutex():
        st = _load()
        for p in _held(defs, kind):
            if sid in owner_of(p):
                shutil.rmtree(p, ignore_errors=True)
                released.append(p)
        st["reserved"][kind] = [r for r in st["reserved"].get(kind, []) if r["sid"] != sid]
        if released:
            _log(st, f"{kind}: released by {os.path.basename(os.getcwd())}")
        _save(st)
    if released:
        print(f"RELEASED {kind}: {', '.join(released)} (the app hands it to the next session in the queue)")
    else:
        print(f"You hold no {kind} slot taken with locks.py (a script that took the folder itself removes it).")
    return 0


def cmd_leave(a):
    sid, kind = _me(a), a.kind
    with _Mutex():
        st = _load()
        st["queues"][kind] = [e for e in st["queues"].get(kind, []) if e["sid"] != sid]
        st["reserved"][kind] = [r for r in st["reserved"].get(kind, []) if r["sid"] != sid]
        _save(st)
    print(f"Left the {kind} queue.")
    return 0


def snapshot(cfg: dict | None = None, names: dict | None = None) -> dict:
    defs, now, names = lock_defs(cfg), time.time(), names or {}
    st = _load()
    out = {}
    for kind, d in defs.items():
        out[kind] = {
            "about": d.get("about", ""),
            "slots": [{"path": p, "held": os.path.isdir(p), "owner": owner_of(p) if os.path.isdir(p) else ""}
                      for p in d["paths"]],
            "reserved": [{**r, "name": names.get(r["sid"], r.get("project", "")), "left_s": int(r["until"] - now)}
                         for r in st["reserved"].get(kind, []) if r["until"] > now],
            "queue": [{**e, "name": names.get(e["sid"], e.get("project", ""))} for e in st["queues"].get(kind, [])],
        }
    return {"locks": out, "log": st["log"][-15:]}


def cmd_status(a):
    snap = snapshot()
    for kind, k in snap["locks"].items():
        print(f"{kind} - {k['about']}")
        for s in k["slots"]:
            print(f"  {'HELD' if s['held'] else 'free'}  {s['path']}" + (f"  <- {s['owner']}" if s["held"] else ""))
        for r in k["reserved"]:
            print(f"  reserved for {r['name']} ({r['what']}), {r['left_s'] // 60} min left")
        for i, e in enumerate(k["queue"], 1):
            print(f"  queue {i}: {e['name']} ({e['what']}) since {time.strftime('%H:%M', time.localtime(e['at']))}")
    return 0


def _grace() -> float:
    return float(core.load_config().get("lock_grace_min", DEFAULT_GRACE_MIN))


def main(argv=None):
    p = argparse.ArgumentParser(prog="locks.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, hlp in (("take", "take a free slot now, or join the queue (returns at once)"),
                      ("ask", "like take, but your own script creates the lock folder: only reserves it"),
                      ("release", "give back the slot you took with take"),
                      ("leave", "leave the queue / drop your reservation")):
        s = sub.add_parser(name, help=hlp)
        s.add_argument("kind", help="heavy | light")
        s.add_argument("--what", default="", help="what you will run (shown to the user and the others)")
        s.add_argument("--session", default=None, help=argparse.SUPPRESS)
    sub.add_parser("status", help="slots, holders, reservations and queues")
    a = p.parse_args(argv)
    return {"take": cmd_take, "ask": lambda x: cmd_take(x, "ask"), "release": cmd_release,
            "leave": cmd_leave, "status": cmd_status}[a.cmd](a)


# ---------- app side: hand free slots to the queue ----------

GRANT_TEXT = ("lock free: {kind} - sent by the user's Session Orchestrator app. The {kind} lock you queued for "
              "({what}) is free and reserved for you for {grace:.0f} minutes. Start that job now: run "
              "`python {cli} {take} {kind} --what \"{what}\"` first ({how}). Release it right after the job. "
              "If you no longer need it: `python {cli} leave {kind}`. Do not reply with SendMessage.")


class LockKeeper:
    def __init__(self, sc):
        self.sc = sc

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001 - keep watching
                self.sc.log(f"Locks: {e}")
            time.sleep(3)

    def names(self) -> dict:
        return {c.session_id: c.name for c in self.sc.cards}

    def snapshot(self) -> dict:
        return snapshot(self.sc.cfg, self.names())

    def tick(self):
        defs, now, grants = lock_defs(self.sc.cfg), time.time(), []
        grace = float(self.sc.cfg.get("lock_grace_min", DEFAULT_GRACE_MIN))
        cards = {c.session_id: c for c in self.sc.cards}
        with _Mutex():
            st = _load()
            before = json.dumps(st, sort_keys=True)
            for kind in defs:
                held = _held(defs, kind)
                prev = st["held"].get(kind, [])
                res = st["reserved"].setdefault(kind, [])
                # a new folder used up a reservation: its owner's, else the oldest script ("ask") one
                for p in [p for p in held if p not in prev]:
                    o = owner_of(p)
                    r = next((r for r in res if r["sid"] in o), None) or next((r for r in res if r["mode"] == "ask"), None)
                    if r:
                        res.remove(r)
                for r in [r for r in res if r["until"] <= now]:
                    res.remove(r)
                    _log(st, f"{kind}: reservation for {cards[r['sid']].name if r['sid'] in cards else r['project']} "
                             f"expired unused")
                st["held"][kind], st["reserved"][kind] = held, res
                q = st["queues"].setdefault(kind, [])
                free = len(defs[kind]["paths"]) - len(held) - len(res)
                while free > 0 and q:
                    e = q.pop(0)
                    c = cards.get(e["sid"])
                    sleep = (self.sc.state.known.get(e["sid"]) or {}).get("sleep")
                    if c is None or not c.running or sleep:
                        why = "closed" if c is None or not c.running else f"in {sleep} sleep"
                        _log(st, f"{kind}: skipped {c.name if c else e['project']} ({why}), removed from the queue")
                        continue
                    res.append({**e, "until": now + 60 * grace})
                    grants.append((kind, e, c))
                    _log(st, f"{kind}: free - reserved for {c.name} ({e['what'] or 'work'}), notifying")
                    free -= 1
            if json.dumps(st, sort_keys=True) != before:
                _save(st)
        for kind, e, c in grants:
            threading.Thread(target=self._notify, args=(kind, e, c, grace), daemon=True).start()

    def _notify(self, kind, e, c, grace):
        how = ("your script then takes the lock folder itself" if e["mode"] == "ask"
               else "it answers TAKEN; then run the job")
        text = GRANT_TEXT.format(kind=kind, what=(e["what"] or "your job").replace('"', "'"), grace=grace,
                                 cli=os.path.abspath(__file__).replace("\\", "/"),
                                 take="ask" if e["mode"] == "ask" else "take", how=how)
        r = core.relay([c.name], f"lock free: {kind}", self.sc.cfg, text=text).get(c.name)
        self.sc.log(f"Lock {kind} free - told {c.name}" if r == "ok" else f"Lock {kind}: could not tell {c.name} ({r})")
        if r != "ok":
            with _Mutex():
                st = _load()
                st["reserved"][kind] = [x for x in st["reserved"].get(kind, []) if x["sid"] != e["sid"]]
                _log(st, f"{kind}: {c.name} not reachable ({r}) - passed on")
                _save(st)

    # user actions from the app
    def drop(self, kind: str, sid: str) -> str:
        with _Mutex():
            st = _load()
            st["queues"][kind] = [e for e in st["queues"].get(kind, []) if e["sid"] != sid]
            st["reserved"][kind] = [r for r in st["reserved"].get(kind, []) if r["sid"] != sid]
            _log(st, f"{kind}: the user removed {self.names().get(sid, sid[:8])} from the queue")
            _save(st)
        return "removed"

    def force_free(self, kind: str, path: str) -> str:
        defs = lock_defs(self.sc.cfg)
        if kind not in defs or path not in defs[kind]["paths"]:
            raise ValueError("unknown lock slot")
        who = owner_of(path)
        shutil.rmtree(path, ignore_errors=True)
        with _Mutex():
            st = _load()
            _log(st, f"{kind}: the user freed {os.path.basename(path)} (was: {who})")
            _save(st)
        self.sc.log(f"Lock {kind}: you freed {path} (was: {who})")
        return "freed"


if __name__ == "__main__":
    sys.exit(main())
