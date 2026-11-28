"""Builds: the project's versions (0.0.1, 0.0.2, ...) shown as "Current version" on the app's Overview.

  <board-root>/builds/index.json   {"builds": [{...newest last}]}

Build:
  {"version": "0.0.3", "created": iso, "by": "session", "notes": "what changed", "path": "C:/.../Build/Game.exe",
   "kind": "exe|apk|zip|folder|web|other", "preview": 12 (gallery #ID or null), "card": "T88", "commit": "abc123"}
The build files stay where they are (path); the app can start an .exe on the PC, open its folder, and
offer single files (zip, apk, exe) for download.
"""
from __future__ import annotations

import json
import os
import re
import subprocess

import gallery

VERSION_RE = re.compile(r"^v?\d+(\.\d+){1,3}([-+][0-9A-Za-z.\-]+)?$")


class BuildError(Exception):
    pass


def _path(root: str) -> str:
    return os.path.join(root, "builds", "index.json")


def load(root: str) -> dict:
    try:
        with open(_path(root), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"builds": []}


def _save(root: str, data: dict) -> None:
    os.makedirs(os.path.dirname(_path(root)), exist_ok=True)
    tmp = _path(root) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, _path(root))


def _kind(path: str) -> str:
    if os.path.isdir(path):
        return "folder"
    ext = os.path.splitext(path)[1].lower()
    return {".exe": "exe", ".apk": "apk", ".aab": "apk", ".zip": "zip", ".7z": "zip", ".html": "web"}.get(ext, "other")


def _vkey(v: str):
    return [int(x) for x in re.findall(r"\d+", v.split("-")[0].split("+")[0])]


def add(root: str, version: str, path: str, *, notes: str = "", by: str = "", image: str = "", preview=None,
        card: str = "", commit: str = "", model: str = "") -> dict:
    version = version.strip()
    if not VERSION_RE.match(version):
        raise BuildError(f"version '{version}' should look like 0.0.1 (optionally v0.0.1, 0.1.0-beta)")
    version = version.lstrip("v")
    path = os.path.abspath(path) if path else ""
    if path and not os.path.exists(path):
        raise BuildError(f"build not found: {path}")
    pid = gallery.parse_id(preview) if preview not in (None, "") else None
    if image:
        it = gallery.add(root, image, folder=f"Builds/{version}", title=f"Build {version}", kind="screenshot",
                         reason=f"Preview of build {version}" + (f": {notes}" if notes else ""), by=by, card=card,
                         model=model)
        pid = it["id"]
    elif pid is not None:
        gallery.get(gallery.load(root), pid)
    data = load(root)
    if any(b["version"] == version for b in data["builds"]):
        raise BuildError(f"version {version} exists - use the next number")
    b = {"version": version, "created": gallery.now_iso(), "by": by, "notes": notes.strip(), "path": path,
         "kind": _kind(path) if path else "other", "preview": pid, "card": card, "commit": commit}
    data["builds"].append(b)
    data["builds"].sort(key=lambda x: (_vkey(x["version"]), x["created"]))
    _save(root, data)
    return b


def get(root: str, version: str = "") -> dict:
    data = load(root)
    if not data["builds"]:
        raise BuildError("no builds yet")
    if not version:
        return data["builds"][-1]
    for b in data["builds"]:
        if b["version"] == version.lstrip("v"):
            return b
    raise BuildError(f"no build {version}")


def run(root: str, version: str = "") -> str:
    b = get(root, version)
    if b["kind"] != "exe" or not os.path.isfile(b["path"]):
        raise BuildError("this build is not a runnable .exe on this PC")
    subprocess.Popen([b["path"]], cwd=os.path.dirname(b["path"]))
    return b["path"]


def open_folder(root: str, version: str = "") -> None:
    b = get(root, version)
    p = b["path"] if os.path.isdir(b["path"]) else os.path.dirname(b["path"])
    if not os.path.isdir(p):
        raise BuildError("build folder not found")
    os.startfile(p)  # noqa: S606 - a registered build folder


def download_path(root: str, version: str) -> str:
    b = get(root, version)
    if not os.path.isfile(b["path"]):
        raise BuildError("only single-file builds (zip, apk, exe) can be downloaded")
    return b["path"]


def mtime(root: str) -> float:
    p = _path(root)
    return os.path.getmtime(p) if os.path.exists(p) else 0
