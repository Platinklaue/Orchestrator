"""Design rounds: character/asset design options the user picks from in the app's "Designs" tab.

Layout (inside a board root, e.g. C:/Users/<you>/Projects/.dungeon_game_board):

  designs/<round-id>/round.json      written by the project orchestrator (board.py designs add)
  designs/<round-id>/*.png           the option images (and an optional full sheet)
  designs/<round-id>/draft.json      the user's verdicts while editing (written by the app)
  designs/<round-id>/verdicts.json   the submitted verdicts (written by the app on Submit)

round.json:
  {"id": "T330-r6", "card": "T330", "title": "Dragon element types", "created": "2026-11-20",
   "status": "open", "note": "...", "sheet": "sheet.png",
   "options": [{"id": "Fire", "label": "Fire (Sword Fighter line)", "desc": "...",
                "images": ["fire_idle.png", "fire_attack.png"]}, ...]}
  status: open (waits for the user) | answered (verdicts submitted) | closed (orchestrator is done with it)

verdicts.json:
  {"round": "T330-r6", "submitted": "<iso time>",
   "items": [{"kind": "finished", "options": ["A1"], "note": ""},
             {"kind": "merge", "options": ["S3", "S4", "S5"], "note": "head from S5 but red candles, ..."},
             {"kind": "rework", "options": ["Fire"], "note": "..."}],
   "note": "<optional general note for the whole round>"}
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time

KINDS = ("finished", "rework", "merge")
STATUSES = ("open", "answered", "closed")
IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,80}$")


class DesignError(Exception):
    pass


def ddir(root: str) -> str:
    return os.path.join(root, "designs")


def _read(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except ValueError as e:
        raise DesignError(f"{path}: invalid JSON ({e})") from e


def _write(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def check_id(rid: str) -> str:
    if not _ID_RE.match(rid or "") or ".." in rid:
        raise DesignError(f"bad round id '{rid}' (letters, digits, - _ . only)")
    return rid


def round_dir(root: str, rid: str) -> str:
    return os.path.join(ddir(root), check_id(rid))


def validate(r: dict, folder: str) -> list[str]:
    """Problems with a round.json (empty list = fine)."""
    probs = []
    for k in ("id", "title", "options"):
        if not r.get(k):
            probs.append(f"missing '{k}'")
    if r.get("id"):
        try:
            check_id(r["id"])
        except DesignError as e:
            probs.append(str(e))
    if r.get("status", "open") not in STATUSES:
        probs.append(f"status must be one of {STATUSES}")
    seen = set()
    for i, o in enumerate(r.get("options") or []):
        oid = o.get("id")
        if not oid:
            probs.append(f"option {i + 1} has no id")
        elif oid in seen:
            probs.append(f"duplicate option id '{oid}'")
        seen.add(oid)
        for img in o.get("images") or []:
            if not os.path.isfile(os.path.join(folder, img)):
                probs.append(f"option {oid}: image not found: {img}")
    if r.get("sheet") and not os.path.isfile(os.path.join(folder, r["sheet"])):
        probs.append(f"sheet not found: {r['sheet']}")
    return probs


def load_round(root: str, rid: str) -> dict:
    d = round_dir(root, rid)
    r = _read(os.path.join(d, "round.json"))
    if r is None:
        raise DesignError(f"no round '{rid}'")
    r.setdefault("id", rid)
    r.setdefault("status", "open")
    r["verdicts"] = _read(os.path.join(d, "verdicts.json"))
    r["draft"] = _read(os.path.join(d, "draft.json"))
    r["problems"] = validate(r, d)
    r["mtime"] = int(os.path.getmtime(os.path.join(d, "round.json")))
    return r


def list_rounds(root: str) -> list[dict]:
    base = ddir(root)
    if not os.path.isdir(base):
        return []
    out = []
    for name in os.listdir(base):
        if os.path.isfile(os.path.join(base, name, "round.json")):
            try:
                out.append(load_round(root, name))
            except DesignError as e:
                out.append({"id": name, "title": name, "status": "open", "options": [], "problems": [str(e)]})
    order = {"open": 0, "answered": 1, "closed": 2}
    # open rounds first, newest first inside each status group
    out.sort(key=lambda r: str(r.get("created", "")), reverse=True)
    out.sort(key=lambda r: order.get(r.get("status"), 0))
    return out


def mtime(root: str) -> float:
    base = ddir(root)
    if not os.path.isdir(base):
        return 0
    m = os.path.getmtime(base)
    for name in os.listdir(base):
        d = os.path.join(base, name)
        if os.path.isdir(d):
            m = max(m, os.path.getmtime(d))
            for f in ("round.json", "verdicts.json", "draft.json"):
                p = os.path.join(d, f)
                if os.path.exists(p):
                    m = max(m, os.path.getmtime(p))
    return m


def open_count(root: str) -> int:
    base = ddir(root)
    if not os.path.isdir(base):
        return 0
    n = 0
    for name in os.listdir(base):
        r = _read(os.path.join(base, name, "round.json"), None) if os.path.isdir(os.path.join(base, name)) else None
        if r and r.get("status", "open") == "open":
            n += 1
    return n


def _clean_items(r: dict, items: list) -> list[dict]:
    ids = {o["id"] for o in r.get("options") or []}
    out = []
    for it in items or []:
        kind = it.get("kind")
        opts = [o for o in it.get("options") or [] if o in ids]
        if kind not in KINDS:
            raise DesignError(f"unknown verdict kind '{kind}'")
        if not opts:
            raise DesignError(f"{kind}: no option selected")
        if kind == "merge" and len(opts) < 2:
            raise DesignError("merge needs at least two options")
        if kind in ("merge", "rework") and not str(it.get("note", "")).strip():
            raise DesignError(f"{kind} of {', '.join(opts)} needs a note")
        out.append({"kind": kind, "options": opts, "note": str(it.get("note", "")).strip()})
    return out


def save_draft(root: str, rid: str, items: list, note: str = "") -> None:
    d = round_dir(root, rid)
    if not os.path.isdir(d):
        raise DesignError(f"no round '{rid}'")
    _write(os.path.join(d, "draft.json"), {"round": rid, "saved": _now(), "items": items, "note": note})


def submit(root: str, rid: str, items: list, note: str = "") -> dict:
    d = round_dir(root, rid)
    r = _read(os.path.join(d, "round.json"))
    if r is None:
        raise DesignError(f"no round '{rid}'")
    clean = _clean_items(r, items)
    if not clean and not note.strip():
        raise DesignError("nothing to submit - mark at least one option or write a note")
    v = {"round": rid, "card": r.get("card", ""), "submitted": _now(), "items": clean, "note": note.strip()}
    _write(os.path.join(d, "verdicts.json"), v)
    r["status"] = "answered"
    r["answered"] = v["submitted"]
    _write(os.path.join(d, "round.json"), r)
    return v


def set_status(root: str, rid: str, status: str) -> None:
    if status not in STATUSES:
        raise DesignError(f"status must be one of {STATUSES}")
    p = os.path.join(round_dir(root, rid), "round.json")
    r = _read(p)
    if r is None:
        raise DesignError(f"no round '{rid}'")
    r["status"] = status
    _write(p, r)


def add_round(root: str, folder: str, replace: bool = False) -> str:
    """Publish a round: copy <folder> (round.json + images) to designs/<id>/. Returns the id."""
    folder = os.path.abspath(folder)
    src = os.path.join(folder, "round.json")
    r = _read(src)
    if r is None:
        raise DesignError(f"{src} not found")
    probs = validate(r, folder)
    if probs:
        raise DesignError("round.json: " + "; ".join(probs))
    rid = r["id"]
    dest = round_dir(root, rid)
    r.setdefault("status", "open")
    r.setdefault("created", time.strftime("%Y-%m-%d"))
    if os.path.normcase(dest) == os.path.normcase(folder):
        _write(src, r)
        return rid
    if os.path.exists(dest):
        if not replace:
            raise DesignError(f"round '{rid}' exists - use a new id for the next round, or --replace")
        shutil.rmtree(dest)
    os.makedirs(ddir(root), exist_ok=True)
    shutil.copytree(folder, dest, ignore=shutil.ignore_patterns("verdicts.json", "draft.json", "*.tmp"))
    _write(os.path.join(dest, "round.json"), r)
    return rid


def file_path(root: str, rid: str, name: str) -> str:
    """Safe path of an image inside a round folder."""
    d = os.path.realpath(round_dir(root, rid))
    full = os.path.realpath(os.path.join(d, name))
    if not full.startswith(d + os.sep) or not full.lower().endswith(IMG_EXT) or not os.path.isfile(full):
        raise DesignError("not found")
    return full
