"""Art board: screenshots, GIFs, renders, sprites and concept art that sessions produce, in folders, each with a
permanent ID and its full story (who made it, when, with which model, why, where it was used later) so the user
can say "go back to the sprite #12".

  <board-root>/gallery/index.json                 {"next": 13, "items": {"12": {...}}}
  <board-root>/gallery/files/<folder>/0012_name.png the files (folder = e.g. "Characters/Dragon")

Item:
  {"id": 12, "title": "Dragon idle - fire variant", "folder": "Characters/Dragon", "file": "files/Characters/Dragon/0012_dragon_idle.png",
   "kind": "sprite|render|screenshot|gif|video|concept|ui|other", "created": iso, "by": "session name",
   "model": "claude-opus-5-5 / PixelLab / Blender ...", "reason": "why it was made", "prompt": "", "card": "T330",
   "parent": 7, "status": "current|superseded|rejected|archived", "tags": [],
   "source": "repo path it was copied from", "history": [{"at": iso, "by": "...", "what": "used as ... in Assets/..."}]}
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from datetime import datetime

KINDS = ("sprite", "render", "screenshot", "gif", "video", "concept", "ui", "other")
STATUSES = ("current", "superseded", "rejected", "archived")
MEDIA_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".mp4", ".webm")
LOCK_STALE_S = 30


class GalleryError(Exception):
    pass


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def gdir(root: str) -> str:
    return os.path.join(root, "gallery")


def _index_path(root: str) -> str:
    return os.path.join(gdir(root), "index.json")


def clean_folder(folder: str) -> str:
    parts = [re.sub(r'[<>:"\\|?*\x00-\x1f#]', "_", p).strip(" .") for p in re.split(r"[\\/]+", folder or "")]
    parts = [p for p in parts if p and p != ".."]
    return "/".join(parts) or "Unsorted"


def parse_id(v) -> int:
    m = re.match(r"^\s*#?\s*(\d+)\s*$", str(v))
    if not m:
        raise GalleryError(f"bad id '{v}' (use 12 or #12)")
    return int(m.group(1))


def load(root: str) -> dict:
    try:
        with open(_index_path(root), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"next": 1, "items": {}}


class _Lock:
    def __init__(self, root: str):
        self.d = os.path.join(gdir(root), ".lock")

    def __enter__(self):
        os.makedirs(os.path.dirname(self.d), exist_ok=True)
        for _ in range(100):
            try:
                os.mkdir(self.d)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.d) > LOCK_STALE_S:
                        os.rmdir(self.d)
                        continue
                except OSError:
                    pass
                time.sleep(0.1)
        raise GalleryError("gallery is locked by another writer (try again)")

    def __exit__(self, *a):
        try:
            os.rmdir(self.d)
        except OSError:
            pass


def _save(root: str, data: dict) -> None:
    p = _index_path(root)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, p)


def change(root: str, fn):
    with _Lock(root):
        data = load(root)
        res = fn(data)
        _save(root, data)
        return res


def get(data: dict, item_id) -> dict:
    it = data["items"].get(str(parse_id(item_id)))
    if not it:
        raise GalleryError(f"no gallery item #{parse_id(item_id)}")
    return it


def _kind_for(path: str, kind: str) -> str:
    if kind:
        if kind not in KINDS:
            raise GalleryError(f"kind must be one of {', '.join(KINDS)}")
        return kind
    ext = os.path.splitext(path)[1].lower()
    return {".gif": "gif", ".mp4": "video", ".webm": "video"}.get(ext, "other")


def add(root: str, src: str, *, folder: str, title: str = "", reason: str = "", model: str = "", by: str = "",
        kind: str = "", card: str = "", parent=None, prompt: str = "", tags=(), supersede: bool = False,
        move: bool = False) -> dict:
    """Copy (or move) a media file into the gallery and register it. Returns the new item."""
    src = os.path.abspath(src)
    if not os.path.isfile(src):
        raise GalleryError(f"file not found: {src}")
    if not src.lower().endswith(MEDIA_EXT):
        raise GalleryError(f"not a picture/GIF/video ({', '.join(MEDIA_EXT)})")
    if not reason.strip():
        raise GalleryError("give a reason (why this was made) - it is what the user sees under 'More info'")
    folder = clean_folder(folder)
    kind = _kind_for(src, kind)
    pid = parse_id(parent) if parent not in (None, "") else None

    def fn(data):
        if pid is not None and str(pid) not in data["items"]:
            raise GalleryError(f"parent #{pid} does not exist")
        n = data["next"]
        data["next"] = n + 1
        base = re.sub(r'[<>:"/\\|?*\x00-\x1f#]', "_", os.path.basename(src))
        rel = f"files/{folder}/{n:04d}_{base}"
        dest = os.path.join(gdir(root), *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        (shutil.move if move else shutil.copy2)(src, dest)
        it = {"id": n, "title": title.strip() or os.path.splitext(base)[0], "folder": folder, "file": rel,
              "kind": kind, "created": now_iso(), "by": by, "model": model, "reason": reason.strip(),
              "prompt": prompt, "card": card, "parent": pid, "status": "current", "tags": list(tags),
              "source": src, "history": [{"at": now_iso(), "by": by or "?", "what": "created"}]}
        data["items"][str(n)] = it
        if pid is not None and supersede:
            p = data["items"][str(pid)]
            p["status"] = "superseded"
            p["history"].append({"at": now_iso(), "by": by or "?", "what": f"superseded by #{n}"})
        return it
    return change(root, fn)


def note(root: str, item_id, what: str, by: str = "") -> dict:
    if not what.strip():
        raise GalleryError("empty note")

    def fn(data):
        it = get(data, item_id)
        it["history"].append({"at": now_iso(), "by": by or "?", "what": what.strip()})
        return it
    return change(root, fn)


def set_fields(root: str, item_id, by: str = "", **fields) -> dict:
    def fn(data):
        it = get(data, item_id)
        for k, v in fields.items():
            if v is None:
                continue
            if k == "status" and v not in STATUSES:
                raise GalleryError(f"status must be one of {', '.join(STATUSES)}")
            if k == "folder":
                v = clean_folder(v)
                old = os.path.join(gdir(root), *it["file"].split("/"))
                rel = f"files/{v}/{os.path.basename(old)}"
                new = os.path.join(gdir(root), *rel.split("/"))
                os.makedirs(os.path.dirname(new), exist_ok=True)
                os.replace(old, new)
                it["file"] = rel
            if it.get(k) != v:
                it["history"].append({"at": now_iso(), "by": by or "?", "what": f"{k}: {it.get(k) or '-'} → {v}"})
                it[k] = v
        return it
    return change(root, fn)


def file_path(root: str, item_id) -> str:
    it = get(load(root), item_id)
    base = os.path.realpath(gdir(root))
    p = os.path.realpath(os.path.join(base, *it["file"].split("/")))
    if not p.startswith(base + os.sep) or not os.path.isfile(p):
        raise GalleryError("file missing")
    return p


def lineage(data: dict, item_id) -> dict:
    """Ancestors (oldest first) and direct children of an item."""
    it = get(data, item_id)
    anc, seen, p = [], {it["id"]}, it.get("parent")
    while p is not None and str(p) in data["items"] and p not in seen:
        seen.add(p)
        anc.insert(0, p)
        p = data["items"][str(p)].get("parent")
    kids = [int(k) for k, v in data["items"].items() if v.get("parent") == it["id"]]
    return {"ancestors": anc, "children": sorted(kids)}


def mtime(root: str) -> float:
    p = _index_path(root)
    return os.path.getmtime(p) if os.path.exists(p) else 0
