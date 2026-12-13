"""Orchestrator desktop app: local HTTP server + Edge app window.

  pythonw server.py            start (or focus the running app) and open the window
  pythonw server.py --dry-run  Good night never shuts the PC down
  python  server.py --no-window  server only (http://127.0.0.1:8765)

The window is Microsoft Edge in app mode with its own profile. Closing it keeps the app running in the
background (reachable from your other devices through `tailscale serve`); "Quit app" stops it.
"""
from __future__ import annotations

import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import boardstore as bs  # noqa: E402
import core  # noqa: E402
import chats  # noqa: E402
import designs  # noqa: E402
import uploads  # noqa: E402
import gallery  # noqa: E402
import builds  # noqa: E402
import usage_guard  # noqa: E402
import locks  # noqa: E402
import projects  # noqa: E402
from sessions_ctl import SessionControl  # noqa: E402

PORT = 8765
WEB = os.path.join(HERE, "web")
EDGE_PATHS = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]

SC: SessionControl | None = None
GUARD: usage_guard.UsageGuard | None = None
LOCKS: locks.LockKeeper | None = None
JOBS: dict[str, dict] = {}


def _job(name: str, fn):
    JOBS[name] = {"state": "running", "log": [], "started": time.time()}

    def log(msg):
        JOBS[name]["log"].append(msg)

    def run():
        try:
            JOBS[name]["result"] = fn(log)
            JOBS[name]["state"] = "done"
        except Exception as e:  # noqa: BLE001 - shown to the user
            JOBS[name]["state"] = "failed"
            JOBS[name]["log"].append(f"failed: {e}")
    threading.Thread(target=run, daemon=True).start()


def _project_for(cwd: str, plist: list[dict]) -> str | None:
    c = os.path.normcase(os.path.normpath(cwd or ""))
    for p in plist:
        r = os.path.normcase(os.path.normpath(p["repo"] or "~none~"))
        if c == r or c.startswith(r + os.sep) or c.startswith(r + "_"):
            return p["id"]
    return None


def api(method: str, path: str, q: dict, body: dict):
    if path == "/api/ping":
        return {"ok": True, "app": "orchestrator"}
    if path == "/api/projects":
        plist = projects.discover()
        out = []
        for p in plist:
            item = dict(p)
            if p["has_board"]:
                try:
                    data = bs.Board(p["root"]).load()
                    item["summary"] = bs.summary(data)
                    item["summary"]["designs_open"] = designs.open_count(p["root"])
                    item["rev"] = data.get("rev", 0)
                except (bs.BoardError, ValueError):
                    pass
            out.append(item)
        return out
    if path == "/api/revs":
        return {p["id"]: max(p["mtime"], designs.mtime(p["root"]), gallery.mtime(p["root"]), builds.mtime(p["root"])) for p in projects.discover()}
    if path == "/api/board":
        p = projects.get(q["p"])
        data = bs.Board(p["root"]).load()
        return {"project": p, "board": data, "roadmap": bs.roadmap(data), "summary": bs.summary(data),
                "designs": designs.list_rounds(p["root"]), "chats": chats.list_chats(p["root"]),
                "uploads": uploads.listing(p["root"]), "gallery": gallery.load(p["root"]),
                "builds": builds.load(p["root"])["builds"],
                "next": {k: bs.next_number(data, k) for k in "TRDU"}}
    if path == "/api/op" and method == "POST":
        p = projects.get(body["p"])
        b = bs.Board(p["root"])
        op, key = body["op"], body["table"]
        if op == "set":
            msg = b.change(lambda d: bs.set_cells(d, key, body["row"], body["cells"], body.get("add_option")), who="you")
        elif op == "add":
            msg = b.change(lambda d: bs.add_row(d, key, body["cells"], body.get("add_option")), who="you")
        elif op == "delete":
            msg = b.change(lambda d: bs.delete_row(d, key, body["row"]), who="you")
        else:
            raise bs.BoardError(f"unknown op {op}")
        return {"ok": True, "msg": msg}
    if path == "/api/import" and method == "POST":
        p = projects.get(body["p"])
        if body.get("miro_url"):
            projects.save_override(p["root"], miro_url=body["miro_url"])
            p = projects.get(body["p"])
        _job("import:" + p["id"], lambda log: projects.import_from_miro(p, SC.cfg, log))
        return {"ok": True}
    if path == "/api/backend" and method == "POST":
        p = projects.get(body["p"])
        projects.set_backend(p, body["backend"])
        told = []
        if body.get("notify") and body["backend"] == "local":
            names = [c["name"] for c in SC.snapshot()["cards"]
                     if c["running"] and _project_for(c["cwd"], [p]) == p["id"]]
            if names:
                res = core.relay(names, "board moved", SC.cfg)
                told = [n for n, r in res.items() if r == "ok"]
        return {"ok": True, "told": told}
    if path == "/api/outbox" and method == "POST":
        p = projects.get(body["p"])
        return {"ok": True, "report": bs.apply_outbox(p["root"], who="you (app)")}
    if path == "/api/designs/draft" and method == "POST":
        p = projects.get(body["p"])
        designs.save_draft(p["root"], body["round"], body.get("items") or [], body.get("note") or "")
        return {"ok": True}
    if path == "/api/designs/submit" and method == "POST":
        p = projects.get(body["p"])
        return {"ok": True, "verdicts": designs.submit(p["root"], body["round"], body.get("items") or [],
                                                       body.get("note") or "")}
    if path == "/api/designs/status" and method == "POST":
        p = projects.get(body["p"])
        designs.set_status(p["root"], body["round"], body["status"])
        return {"ok": True}
    if path == "/api/chats":
        return chats.list_chats(projects.get(q["p"])["root"])
    if path == "/api/chat":
        return chats.load(projects.get(q["p"])["root"], q["id"])
    if path == "/api/chat/start" and method == "POST":
        p = projects.get(body["p"])
        data = bs.Board(p["root"]).load()
        k = bs.table(data, "kanban")
        r = bs.find_row(k, body["card"])
        title = str(r["cells"].get(bs.title_col(k), ""))
        key = bs.row_key(k, r)
        return chats.start(p["root"], p, key, title, str(r["cells"].get("Description", "")))
    if path == "/api/chat/send" and method == "POST":
        return chats.send(projects.get(body["p"])["root"], body["id"], body.get("text", ""))
    if path == "/api/chat/stop" and method == "POST":
        chats.stop(projects.get(body["p"])["root"], body["id"])
        return {"ok": True}
    if path == "/api/chat/terminal" and method == "POST":
        c = chats.load(projects.get(body["p"])["root"], body["id"])
        if c["state"] in ("running", "preparing"):
            raise chats.ChatError("Claude is answering - open the terminal when it is done")
        core.open_in_terminal(c["session_id"], f"{c['card']} {c['title']}"[:60], c["cwd"] or c["repo"], SC.cfg, prompt=None)
        return {"ok": True}
    if path == "/api/usage/config" and method == "POST":
        return GUARD.set_config(**{k: body.get(k) for k in usage_guard.DEFAULTS})
    if path == "/api/locks/drop" and method == "POST":
        return {"msg": LOCKS.drop(str(body["kind"]), str(body["sid"]))}
    if path == "/api/locks/free" and method == "POST":
        return {"msg": LOCKS.force_free(str(body["kind"]), str(body["path"]))}
    if path == "/api/usage/wake" and method == "POST":
        return {"msg": GUARD.wake_now()}
    if path == "/api/build/run" and method == "POST":
        return {"ok": True, "path": builds.run(projects.get(body["p"])["root"], body.get("version", ""))}
    if path == "/api/build/open" and method == "POST":
        builds.open_folder(projects.get(body["p"])["root"], body.get("version", ""))
        return {"ok": True}
    if path == "/api/gallery/set" and method == "POST":
        p = projects.get(body["p"])
        return gallery.set_fields(p["root"], body["id"], by="you (app)",
                                  **{k: body.get(k) for k in ("status", "folder", "title")})
    if path == "/api/gallery/note" and method == "POST":
        return gallery.note(projects.get(body["p"])["root"], body["id"], body.get("text", ""), by="you (app)")
    if path == "/api/uploads/delete" and method == "POST":
        uploads.delete(projects.get(body["p"])["root"], body["task"], body["name"])
        return {"ok": True}
    if path == "/api/jobs":
        return JOBS
    if path == "/api/sessions":
        snap = SC.snapshot()
        plist = projects.discover()
        for c in snap["cards"]:
            c["project"] = _project_for(c["cwd"], plist)
        snap["usage"] = GUARD.snapshot()
        snap["locks"] = LOCKS.snapshot()
        return snap
    if path == "/api/session" and method == "POST":
        return {"msg": SC.action(body["id"], body["action"])}
    if path == "/api/session/new" and method == "POST":
        p = projects.get(body["p"])
        SC.open_new(p["repo"], p["name"])
        return {"ok": True}
    # T68 (Charles): free-text message, start a new session with a first prompt, resume a closed one with one
    if path == "/api/session/message" and method == "POST":
        return {"msg": SC.message(body["id"], body["text"])}
    if path == "/api/session/start" and method == "POST":
        if body.get("p"):
            p = projects.get(body["p"])
            cwd, label = p["repo"], p["name"]
        else:
            cwd = body.get("cwd") or ""
            label = os.path.basename(os.path.normpath(cwd)) if cwd else ""
        if not cwd or not os.path.isdir(cwd):
            raise ValueError(f"folder not found: {cwd or '(none)'}")
        SC.open_new(cwd, body.get("name") or label, prompt=body.get("prompt"),
                    remote_control=body.get("remote_control"), session_name=body.get("name"))
        return {"msg": "started", "cwd": cwd}
    if path == "/api/session/resume" and method == "POST":
        return {"msg": SC.resume_with(body["id"], body.get("prompt"), body.get("remote_control"))}
    # T70 (Charles): close a running session (its claude process tree) and, with "terminal", its terminal tab
    if path == "/api/session/close" and method == "POST":
        return {"msg": SC.close(body["id"], bool(body.get("terminal", True)))}
    if path == "/api/goodnight" and method == "POST":
        return {"msg": SC.goodnight()}
    if path == "/api/goodmorning" and method == "POST":
        return {"msg": SC.goodmorning()}
    if path == "/api/cancel-shutdown" and method == "POST":
        return {"msg": SC.cancel_shutdown()}
    if path == "/api/quit" and method == "POST":
        if SC.goodnight_running or SC.shutdown_at:
            return {"msg": "Good night is running - quit later"}
        threading.Timer(0.5, lambda: os._exit(0)).start()
        return {"msg": "bye"}
    if path == "/api/open-folder" and method == "POST":
        target = body.get("path")
        if target and os.path.isdir(target):
            os.startfile(target)  # noqa: S606 - local folder of a known project
        return {"ok": True}
    raise KeyError(path)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self, method: str) -> bool:
        # Only this PC (127.0.0.1 / localhost) or the Tailscale name (tailscale serve proxies to localhost).
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        if host not in ("127.0.0.1", "localhost") and not host.endswith(".ts.net"):
            return False
        # Writes must be JSON: a cross-site page cannot send that without a CORS preflight, which we never allow.
        ctype = self.headers.get("Content-Type") or ""
        if method == "POST" and not ctype.startswith("application/json") and not (
                urlparse(self.path).path == "/api/upload" and ctype.startswith("application/octet-stream")):
            return False
        return True

    def _handle(self, method: str):
        u = urlparse(self.path)
        if not self._allowed(method):
            self._send(403, b"forbidden", "text/plain")
            return
        if u.path == "/api/designs/file":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                full = designs.file_path(projects.get(q["p"])["root"], q["r"], q["f"])
            except (designs.DesignError, KeyError):
                self._send(404, b"not found", "text/plain")
                return
            with open(full, "rb") as f:
                # URLs carry ?v=<mtime>, so a changed image gets a new URL
                self._send(200, f.read(), mimetypes.guess_type(full)[0] or "application/octet-stream",
                           "private, max-age=86400")
            return
        if u.path == "/api/upload" and method == "POST":
            # raw file body (octet-stream is not a "simple" CORS type, so other sites cannot send it either)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                root = projects.get(q["p"])["root"]
                name = uploads.save_stream(root, q["task"], q["name"], self.rfile, int(self.headers.get("Content-Length") or 0))
                self._send(200, json.dumps({"ok": True, "name": name, "path": uploads.file_path(root, q["task"], name)}).encode(), "application/json")
            except (uploads.UploadError, bs.BoardError, KeyError, ValueError) as e:
                self.close_connection = True
                self._send(400, json.dumps({"error": str(e)}).encode(), "application/json")
            return
        if u.path == "/api/build/download":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                full = builds.download_path(projects.get(q["p"])["root"], q["v"])
            except (builds.BuildError, bs.BoardError, KeyError):
                self._send(404, b"not found", "text/plain")
                return
            size = os.path.getsize(full)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(full)}"')
            self.end_headers()
            with open(full, "rb") as f:
                while chunk := f.read(1 << 20):
                    self.wfile.write(chunk)
            return
        if u.path == "/api/gallery/file":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                full = gallery.file_path(projects.get(q["p"])["root"], q["id"])
            except (gallery.GalleryError, bs.BoardError, KeyError):
                self._send(404, b"not found", "text/plain")
                return
            with open(full, "rb") as f:
                self._send(200, f.read(), mimetypes.guess_type(full)[0] or "application/octet-stream", "private, max-age=86400")
            return
        if u.path == "/api/uploads/file":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                full = uploads.file_path(projects.get(q["p"])["root"], q["task"], q["name"])
            except (uploads.UploadError, bs.BoardError, KeyError):
                self._send(404, b"not found", "text/plain")
                return
            with open(full, "rb") as f:
                self._send(200, f.read(), mimetypes.guess_type(full)[0] or "application/octet-stream")
            return
        if u.path.startswith("/api/"):
            body = {}
            if method == "POST":
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                res = api(method, u.path, q, body)
                self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json")
            except (bs.BoardError, designs.DesignError, chats.ChatError, uploads.UploadError, gallery.GalleryError, builds.BuildError, KeyError, ValueError) as e:
                self._send(400, json.dumps({"error": str(e)}).encode(), "application/json")
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self._send(500, json.dumps({"error": repr(e)}).encode(), "application/json")
            return
        rel = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
        full = os.path.normpath(os.path.join(WEB, rel))
        if not full.startswith(WEB) or not os.path.isfile(full):
            self._send(404, b"not found", "text/plain")
            return
        with open(full, "rb") as f:
            self._send(200, f.read(), (mimetypes.guess_type(full)[0] or "application/octet-stream") +
                       ("; charset=utf-8" if full.endswith((".html", ".js", ".css")) else ""))

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


def already_running() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/ping", timeout=1) as r:
            return b"orchestrator" in r.read()
    except OSError:
        return False


def open_window() -> subprocess.Popen | None:
    edge = next((p for p in EDGE_PATHS if os.path.exists(p)), None)
    url = f"http://127.0.0.1:{PORT}/"
    if not edge:
        os.startfile(url)  # noqa: S606
        return None
    profile = os.path.join(core.APP_DIR, "window")
    return subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1440,920",
                             "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"])


def main():
    global SC
    if already_running():
        open_window()
        return
    SC = SessionControl(dry_run="--dry-run" in sys.argv)
    global GUARD
    GUARD = usage_guard.UsageGuard(SC)
    GUARD.start()
    global LOCKS
    LOCKS = locks.LockKeeper(SC)
    LOCKS.start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if "--no-window" in sys.argv:
        print(f"Serving on http://127.0.0.1:{PORT}/")
        while True:
            time.sleep(3600)
    # The window is just one view: the app keeps running after it closes, so phones and laptops can reach it
    # through Tailscale. "Quit app" in the sidebar stops it.
    open_window()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
