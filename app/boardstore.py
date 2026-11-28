"""Local project board - replaces the Miro board of the miro-orchestrator skill.

One file per project: <board-root>/board.json (board-root = the existing shared board folder, e.g.
C:/Users/<you>/Projects/.dungeon_game_board). It holds every table of the old Miro board with its
columns, colour-coded select options and rows, plus the text frames (vision, systems, tutorial, ...).
The roadmap is computed from the kanban cards, so it is always current.

Writers: the desktop app (the user), `board.py` (Claude sessions) and `apply_outbox` (worker JSON
files, same format as board_batch.py). Every write takes a short mkdir lock, re-reads the file,
applies the change, bumps `rev` and replaces the file atomically.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import time
import uuid
from datetime import datetime

SCHEMA = 1
LOCK_STALE_S = 30

# Canonical keys for the tables the skill knows. Matched against the Miro table title.
TABLE_KEYS = [
    ("kanban", lambda t, kind: kind == "kanban" or t.lower() in ("todo and done",)),
    ("ideas", lambda t, kind: "idea" in t.lower()),
    ("design", lambda t, kind: "design question" in t.lower()),
    ("review", lambda t, kind: "review" in t.lower()),
    ("status", lambda t, kind: t.lower() == "my status"),
    ("settings", lambda t, kind: "setting" in t.lower()),
    ("user_tasks", lambda t, kind: "tasks for you" in t.lower()),
]
TABLE_ORDER = ["kanban", "status", "settings", "ideas", "review", "design", "user_tasks"]

DEFAULT_LANES = [("Todo: needs your input", "#ffbd83"), ("Todo: Claude can do", "#f8d3af"),
                 ("In progress: working", "#fff6b6"), ("In progress: needs input", "#ffc6c6"),
                 ("Review: playtest", "#c6dcff"), ("Done", "#adf0c7")]


class BoardError(Exception):
    pass


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") or "table"


# ------------------------------------------------------------------ file access
class Board:
    def __init__(self, root: str):
        self.root = root
        self.path = os.path.join(root, "board.json")
        self.lock_dir = os.path.join(root, ".board.lock")

    def exists(self) -> bool:
        return os.path.exists(self.path)

    def load(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            raise BoardError(f"No board.json in {self.root} - import it from Miro first.")

    def mtime(self) -> float:
        try:
            return os.path.getmtime(self.path)
        except OSError:
            return 0

    def _lock(self):
        deadline = time.time() + 10
        while True:
            try:
                os.mkdir(self.lock_dir)
                return
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.lock_dir) > LOCK_STALE_S:
                        os.rmdir(self.lock_dir)
                        continue
                except OSError:
                    pass
                if time.time() > deadline:
                    raise BoardError("board.json is locked by another writer (try again)")
                time.sleep(0.05)

    def _unlock(self):
        try:
            os.rmdir(self.lock_dir)
        except OSError:
            pass

    def write(self, data: dict):
        data["rev"] = int(data.get("rev", 0)) + 1
        data["updated"] = now_iso()
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
        os.replace(tmp, self.path)

    def change(self, fn, who: str = "app"):
        """Run fn(data) under the lock on the freshest data, then save. Returns fn's result."""
        self._lock()
        try:
            data = self.load()
            result = fn(data)
            data.setdefault("log", []).append({"at": now_iso(), "by": who, "what": str(result)[:200]})
            data["log"] = data["log"][-300:]
            self.write(data)
            return result
        finally:
            self._unlock()

    def save_new(self, data: dict):
        self._lock()
        try:
            if self.exists():
                backup = self.path.replace(".json", time.strftime("-%Y%m%d-%H%M%S.bak.json"))
                shutil.copy2(self.path, backup)
                data["rev"] = int(self.load().get("rev", 0))
            self.write(data)
        finally:
            self._unlock()


# ------------------------------------------------------------------ table helpers
def table(data: dict, key: str) -> dict:
    for t in data["tables"]:
        if t["key"] == key or t["title"].lower() == key.lower():
            return t
    raise BoardError(f"No table '{key}'. Tables: " + ", ".join(t["key"] for t in data["tables"]))


def column(t: dict, name: str) -> dict:
    for c in t["columns"]:
        if c["name"].lower() == name.lower():
            return c
    raise BoardError(f"Table '{t['title']}' has no column '{name}'. Columns: " +
                     ", ".join(c["name"] for c in t["columns"]))


def title_col(t: dict) -> str:
    for c in t["columns"]:
        if c.get("role") == "title":
            return c["name"]
    return t["columns"][0]["name"]


def status_col(t: dict) -> str | None:
    for c in t["columns"]:
        if c.get("role") == "status":
            return c["name"]
    return None


def row_key(t: dict, row: dict) -> str:
    """Short handle: the first word of the title when it looks like an id (T38, D04, U01, R12)."""
    title = str(row["cells"].get(title_col(t), ""))
    m = re.match(r"([A-Z]{1,3}\d+[a-z]?)\b", title)
    return m.group(1) if m else title


def find_row(t: dict, ref: str) -> dict:
    ref_l = ref.strip().lower()
    for r in t["rows"]:
        if r["id"] == ref:
            return r
    for r in t["rows"]:
        if row_key(t, r).lower() == ref_l:
            return r
    for r in t["rows"]:
        if str(r["cells"].get(title_col(t), "")).strip().lower() == ref_l:
            return r
    hits = [r for r in t["rows"] if str(r["cells"].get(title_col(t), "")).lower().startswith(ref_l)]
    if len(hits) == 1:
        return hits[0]
    raise BoardError(f"No single row '{ref}' in '{t['title']}'" + (f" ({len(hits)} match)" if hits else ""))


def coerce(t: dict, name: str, value, add_option: bool = False):
    c = column(t, name)
    if value is None:
        value = ""
    if c["type"] == "number":
        if value == "":
            return ""
        try:
            v = float(str(value).strip().rstrip("%"))
        except ValueError:
            raise BoardError(f"{c['name']} needs a number, got '{value}'")
        return int(v) if v.is_integer() else v
    if c["type"] == "select" and value != "":
        opts = [o["value"] for o in c.get("options", [])]
        for o in opts:
            if o.lower() == str(value).lower():
                return o
        if add_option:
            c.setdefault("options", []).append({"value": str(value), "color": "#e7e7e7"})
            return str(value)
        raise BoardError(f"'{value}' is not an option of {c['name']}: " + ", ".join(opts))
    return str(value)


def set_cells(data: dict, key: str, ref: str, cells: dict, add_option=False) -> str:
    t = table(data, key)
    r = find_row(t, ref)
    for k, v in cells.items():
        r["cells"][column(t, k)["name"]] = coerce(t, k, v, add_option)
    r["updated"] = now_iso()
    return f"set {t['key']} {row_key(t, r)}: " + ", ".join(cells)


def add_row(data: dict, key: str, cells: dict, add_option=False) -> str:
    t = table(data, key)
    row = {"id": "local-" + uuid.uuid4().hex[:12], "cells": {c["name"]: "" for c in t["columns"]},
           "created": now_iso()}
    for k, v in cells.items():
        row["cells"][column(t, k)["name"]] = coerce(t, k, v, add_option)
    t["rows"].append(row)
    return f"add {t['key']} {row_key(t, row)}"


def delete_row(data: dict, key: str, ref: str) -> str:
    t = table(data, key)
    r = find_row(t, ref)
    t["rows"].remove(r)
    data.setdefault("deleted", []).append({"table": t["key"], "row": r, "at": now_iso()})
    data["deleted"] = data["deleted"][-200:]
    return f"delete {t['key']} {row_key(t, r)}"


def next_number(data: dict, prefix: str = "T") -> str:
    best = 0
    for t in data["tables"]:
        for r in t["rows"]:
            for v in r["cells"].values():
                for m in re.finditer(rf"\b{prefix}(\d+)\b", str(v)):
                    best = max(best, int(m.group(1)))
    width = 2 if best < 99 else len(str(best + 1))
    return f"{prefix}{best + 1:0{width}d}"


# ------------------------------------------------------------------ roadmap
def roadmap(data: dict) -> list[dict]:
    """One node per milestone option (board order): counts per lane and a done/wip/todo state."""
    try:
        k = table(data, "kanban")
    except BoardError:
        return []
    try:
        mcol = column(k, "Milestone")
    except BoardError:
        return []
    scol = status_col(k) or "Status"
    nodes = []
    for opt in mcol.get("options", []):
        rows = [r for r in k["rows"] if r["cells"].get(mcol["name"]) == opt["value"]]
        counts = {}
        for r in rows:
            s = r["cells"].get(scol, "")
            counts[s] = counts.get(s, 0) + 1
        done = counts.get("Done", 0)
        review = sum(v for s, v in counts.items() if s.startswith("Review"))
        prog = sum(v for s, v in counts.items() if s.startswith("In progress"))
        total = len(rows)
        pct = 0
        if total:
            vals = []
            for r in rows:
                try:
                    vals.append(float(r["cells"].get("Progress") or 0))
                except ValueError:
                    vals.append(0)
            pct = round(sum(vals) / total)
        state = "todo"
        if total and done == total:
            state = "done"
        elif done or review or prog:
            state = "wip"
        nodes.append({"milestone": opt["value"], "color": opt.get("color", "#e7e7e7"), "total": total,
                      "done": done, "review": review, "in_progress": prog,
                      "todo": total - done - review - prog, "percent": pct, "state": state})
    return nodes


# ------------------------------------------------------------------ outbox (worker JSON files)
def apply_outbox(root: str, dry_run=False, who="outbox") -> list[str]:
    """Apply <root>/outbox/*.json (board_batch.py format) to the kanban; archive the files."""
    outbox = os.path.join(root, "outbox")
    files = sorted(f for f in os.listdir(outbox) if f.endswith(".json")) if os.path.isdir(outbox) else []
    if not files:
        return []
    board = Board(root)
    report = []

    def run(data):
        k = table(data, "kanban")
        for name in files:
            try:
                with open(os.path.join(outbox, name), encoding="utf-8") as f:
                    ch = json.load(f)
            except (OSError, ValueError) as e:
                report.append(f"{name}: unreadable ({e})")
                continue
            task = ch.get("task", "")
            try:
                if "create" in ch:
                    try:
                        find_row(k, task)
                        report.append(f"{name}: {task} exists, applied as set")
                        set_cells(data, "kanban", task, ch["create"], add_option=True)
                    except BoardError:
                        add_row(data, "kanban", ch["create"], add_option=True)
                        report.append(f"{name}: created {task}")
                elif "set" in ch:
                    set_cells(data, "kanban", task, ch["set"], add_option=True)
                    report.append(f"{name}: {task} " + ", ".join(f"{a}={str(b)[:30]}" for a, b in ch["set"].items()
                                                                if a != "Description"))
            except BoardError as e:
                report.append(f"{name}: FAILED {e}")
        return f"outbox: {len(files)} file(s)"

    if dry_run:
        data = board.load()
        run(data)
        return report
    board.change(run, who=who)
    arch = os.path.join(root, "archive", "outbox-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(arch, exist_ok=True)
    for name in files:
        if not any(r.startswith(name + ": FAILED") for r in report):
            shutil.move(os.path.join(outbox, name), os.path.join(arch, name))
    return report


def outbox_count(root: str) -> int:
    d = os.path.join(root, "outbox")
    return len([f for f in os.listdir(d) if f.endswith(".json")]) if os.path.isdir(d) else 0


# ------------------------------------------------------------------ import from a Miro SVG read
def _text(s: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", s or "", flags=re.I)
    s = re.sub(r"</p>\s*<p>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return undelta(html.unescape(s).strip())


def undelta(s):
    """Miro stores some rich-text cells as Quill delta JSON: {"format":"delta","ops":[{"insert":...}]}."""
    if isinstance(s, str) and s.startswith('{"format":"delta"'):
        try:
            return "".join(op.get("insert", "") for op in json.loads(s).get("ops", [])
                           if isinstance(op.get("insert"), str)).strip()
        except ValueError:
            return s
    return s


def _rich(content: str) -> tuple[str, str]:
    """data-content HTML -> (bold first line as title, rest as text)."""
    raw = html.unescape(content or "")
    m = re.match(r"\s*<(b|strong)>(.*?)</\1>\s*(<br\s*/?>)?(.*)$", raw, re.S | re.I)
    if m:
        return _text(m.group(2)), _text(m.group(4))
    return "", _text(raw)


def _attr(attrs: str, name: str, default=None):
    m = re.search(rf'\b{name}="([^"]*)"', attrs) or re.search(rf"\b{name}='([^']*)'", attrs)
    return html.unescape(m.group(1)) if m else default


def _num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def parse_options(s: str) -> list[dict]:
    return [{"value": m.group(1).strip(), "color": m.group(2)}
            for m in re.finditer(r"\s*(.+?):(#[0-9a-fA-F]{3,8})\s*(?:,|$)", html.unescape(s or ""))]


PASTELS = ["#c6dcff", "#adf0c7", "#fff6b6", "#ffc6c6", "#c4f0f0", "#f8d3af", "#dedaff", "#ffbd83", "#d5f692",
           "#f5d0fe", "#e7e7e7"]


def _natural(v: str):
    """Setup first, then M0, M1, ... M10 in number order, then the rest (Design, P2, ...)."""
    m = re.match(r"M(\d+)\b", v)
    if v.lower().startswith("setup"):
        return (0, 0, v)
    if m:
        return (1, int(m.group(1)), v)
    return (2, 0, v)


def parse_tables(svg: str) -> list[dict]:
    out = []
    for m in re.finditer(r"<foreignObject\b([^>]*)>(.*?)</foreignObject>", svg, re.S):
        attrs, body = m.group(1), m.group(2)
        kind = _attr(attrs, "data-type")
        if kind not in ("table", "kanban") or "<table" not in body:
            continue
        title = _attr(attrs, "data-title", "Table")
        cols = []
        for th in re.finditer(r"<th\b([^>]*)>(.*?)</th>", body, re.S):
            a = th.group(1)
            ctype = _attr(a, "data-type", "text")
            col = {"name": _text(th.group(2)), "type": ctype if ctype in ("select", "number") else "text",
                   "role": _attr(a, "data-role")}
            if ctype == "select":
                col["options"] = parse_options(_attr(a, "data-options", ""))
            if ctype == "number":
                col["percent"] = _attr(a, "data-percentage") == "true"
            cols.append(col)
        rows = []
        for tr in re.finditer(r'<tr\b([^>]*)>(.*?)</tr>', body, re.S):
            rid = _attr(tr.group(1), "data-record-id")
            if not rid:
                continue
            cells = [_text(td.group(1) or "") for td in re.finditer(r"<td\s*/>|<td\b[^>]*>(.*?)</td>", tr.group(2), re.S)]
            row = {"id": rid, "cells": {}}
            for i, c in enumerate(cols):
                v = cells[i] if i < len(cells) else ""
                if c["type"] == "number" and v != "":
                    try:
                        f = float(v.rstrip("%"))
                        v = int(f) if f.is_integer() else f
                    except ValueError:
                        pass
                row["cells"][c["name"]] = v
            rows.append(row)
        for c in cols:  # some boards carry no option list: build it from the values in use
            if c["type"] == "select" and not c.get("options"):
                seen = []
                for r in rows:
                    v = r["cells"].get(c["name"], "")
                    if v and v not in seen:
                        seen.append(v)
                seen.sort(key=_natural)
                c["options"] = [{"value": v, "color": PASTELS[i % len(PASTELS)]} for i, v in enumerate(seen)]
        key = next((k for k, test in TABLE_KEYS if test(title, kind)), slug(title))
        out.append({"key": key, "title": title, "kind": kind, "miro_id": _attr(attrs, "data-miro-id"),
                    "x": _num(_attr(attrs, "x")), "y": _num(_attr(attrs, "y")),
                    "intro": "", "columns": cols, "rows": rows})
    return out


def _items(chunk: str) -> list[dict]:
    items = []
    for m in re.finditer(r"<textArea\b([^>]*)>(.*?)</textArea>", chunk, re.S):
        a = m.group(1)
        items.append({"type": "heading" if _num(_attr(a, "font-size"), 0) >= 30 or _attr(a, "font-weight") == "bold"
                      else "text", "text": _text(m.group(2)), "x": _num(_attr(a, "x")), "y": _num(_attr(a, "y")),
                      "size": _num(_attr(a, "font-size"), 20)})
    for m in re.finditer(r"<rect\b([^>]*?)/?>", chunk, re.S):
        a = m.group(1)
        if _attr(a, "data-type") == "frame" or _attr(a, "data-content") is None:
            continue
        t, body = _rich(_attr(a, "data-content", ""))
        sticky = _attr(a, "data-type") == "sticky"
        items.append({"type": "sticky" if sticky else "note", "title": t, "text": body,
                      "color": _attr(a, "data-color") if sticky else _attr(a, "stroke", "#c6dcff"),
                      "fill": None if sticky else _attr(a, "fill"),
                      "x": _num(_attr(a, "x")), "y": _num(_attr(a, "y")),
                      "w": _num(_attr(a, "width")), "h": _num(_attr(a, "height"))})
    for m in re.finditer(r"<foreignObject\b([^>]*)>(.*?)</foreignObject>", chunk, re.S):
        a = m.group(1)
        if _attr(a, "data-type") == "diagram":
            items.append({"type": "diagram", "title": _attr(a, "data-title", ""), "text": html.unescape(m.group(2)).strip(),
                          "x": _num(_attr(a, "x")), "y": _num(_attr(a, "y"))})
    for m in re.finditer(r"<image\b([^>]*)/?>", chunk, re.S):
        a = m.group(1)
        items.append({"type": "image", "title": _attr(a, "data-title", "image"), "href": _attr(a, "href", ""),
                      "x": _num(_attr(a, "x")), "y": _num(_attr(a, "y"))})
    items.sort(key=lambda i: (round(i["y"] / 40), i["x"]))
    return items


def parse_svg(svg: str, project: str, miro_url: str = "") -> dict:
    tables = parse_tables(svg)
    frames = []
    for m in re.finditer(r'<g\b([^>]*data-frame="([^"]*)"[^>]*)>(.*?)</g>', svg, re.S):
        title = html.unescape(m.group(2))
        frames.append({"title": re.sub(r"^\d+[a-z]?\s+", "", title), "order": title,
                       "items": _items(m.group(3))})
    frames.sort(key=lambda f: (0 if f["order"][:1] == "0" else 1, f["order"]))
    # Text outside frames: board title, subtitle and the one-line intros above each table.
    outside = re.sub(r'<g\b[^>]*data-frame="[^"]*"[^>]*>.*?</g>', "", svg, flags=re.S)
    outside = re.sub(r"<foreignObject\b.*?</foreignObject>", "", outside, flags=re.S)
    loose = _items(outside)
    board_title, subtitle = project, ""
    big = sorted((i for i in loose if i["type"] == "heading" and i["size"] >= 50), key=lambda i: -i["size"])
    if big:
        board_title = big[0]["text"]
        below = [i for i in loose if i is not big[0] and 0 < i["y"] - big[0]["y"] < 400
                 and abs(i["x"] - big[0]["x"]) < 400 and i["size"] < big[0]["size"]]
        if below:
            subtitle = min(below, key=lambda i: i["y"])["text"]
    for t in tables:  # the text just above a table is its instruction line
        near = [i for i in loose if abs(i["x"] - t["x"]) < 700 and 0 < t["y"] - i["y"] < 450
                and i["text"] != board_title and i["text"] != subtitle]
        parts = []
        for i in sorted(near, key=lambda i: i["y"]):
            first, _, rest = i["text"].partition("\n")
            if first.strip().lower() == t["title"].lower():
                if rest.strip():
                    parts.append(rest.strip())
            elif i["type"] == "text":
                parts.append(i["text"])
        t["intro"] = "\n".join(parts)
    # My status legend (three lines starting with Present / Reachable / AFK)
    legend = next((i["text"] for i in loose if i["text"].startswith("Present:")), "")
    for t in tables:
        if t["key"] == "status" and legend:
            t["legend"] = legend
    tables.sort(key=lambda t: (TABLE_ORDER.index(t["key"]) if t["key"] in TABLE_ORDER else 99, t["title"]))
    return {"schema": SCHEMA, "rev": 0, "project": project, "title": board_title, "subtitle": subtitle,
            "miro_url": miro_url, "imported_at": now_iso(), "backend": "preview",
            "tables": tables, "frames": [f for f in frames if f["items"]], "log": []}


def ensure_core_tables(data: dict):
    """Add any table the workflow needs but the imported board lacks (empty, default columns)."""
    have = {t["key"] for t in data["tables"]}
    defaults = {
        "kanban": ("Todo and Done", "kanban", [("Title", "text", "title"), ("Status", "select", "status"),
                   ("Milestone", "select", None), ("Description", "text", "description"), ("Owner", "select", None),
                   ("Ready", "select", None), ("Progress", "number", None), ("Session", "text", None)]),
        "status": ("My status", "table", [("Who", "text", "title"), ("Status", "select", "status"),
                   ("Note for Claude (optional)", "text", None)]),
        "ideas": ("Ideas inbox", "table", [("Idea", "text", "title"), ("Details", "text", None),
                  ("Status", "select", "status"), ("Created todos", "text", None), ("Worker note", "text", None)]),
    }
    opts = {"Status@kanban": DEFAULT_LANES,
            "Status@status": [("Present", "#adf0c7"), ("Reachable - on the move", "#fff6b6"), ("AFK", "#c6dcff")],
            "Status@ideas": [("New", "#fff6b6"), ("Read", "#c6dcff"), ("Needs clarification", "#f8d3af"),
                             ("Rejected", "#e7e7e7")],
            "Owner@kanban": [("Claude", "#c6dcff"), ("You", "#ffbd83"), ("Claude and you", "#dedaff")],
            "Ready@kanban": [("Ready", "#adf0c7"), ("Blocked", "#ffc6c6")]}
    for key, (title, kind, cols) in defaults.items():
        if key in have:
            continue
        columns = []
        for name, ctype, role in cols:
            c = {"name": name, "type": ctype, "role": role}
            if ctype == "select":
                c["options"] = [{"value": v, "color": col} for v, col in opts.get(f"{name}@{key}", [])]
            if ctype == "number":
                c["percent"] = True
            columns.append(c)
        rows = []
        if key == "status":
            rows = [{"id": "local-me", "cells": {"Who": "Me", "Status": "Present", "Note for Claude (optional)": ""}}]
        data["tables"].append({"key": key, "title": title, "kind": kind, "intro": "", "columns": columns, "rows": rows})
    data["tables"].sort(key=lambda t: (TABLE_ORDER.index(t["key"]) if t["key"] in TABLE_ORDER else 99, t["title"]))


def summary(data: dict) -> dict:
    out = {"title": data.get("title"), "rev": data.get("rev"), "updated": data.get("updated"),
           "backend": data.get("backend")}
    try:
        k = table(data, "kanban")
        sc = status_col(k) or "Status"
        lanes = {}
        for r in k["rows"]:
            lanes[r["cells"].get(sc, "")] = lanes.get(r["cells"].get(sc, ""), 0) + 1
        out["lanes"] = lanes
        out["cards"] = len(k["rows"])
    except BoardError:
        pass
    try:
        s = table(data, "status")
        if s["rows"]:
            out["my_status"] = s["rows"][0]["cells"].get(status_col(s) or "Status", "")
    except BoardError:
        pass
    for key, col, val in (("ideas", "Status", "New"), ("design", "Status", "Waiting for you"),
                          ("user_tasks", "Status", "Open")):
        try:
            t = table(data, key)
            out[f"{key}_open"] = sum(1 for r in t["rows"] if r["cells"].get(col) == val)
        except BoardError:
            pass
    return out


# ------------------------------------------------------------------ new board (no Miro)
SETTINGS_DEFAULTS = [
    ("Max workers at the same time", "3", "Never runs more parallel worker subagents than this."),
    ("Max heavy tool instances", "2", "Machine-wide slots for heavy tools (game engine editors, emulators)."),
    ("Rounds", "Continuous", "Continuous / One round then wait / Paused."),
    ("Usage pause at", "80%", "Soft-sleep when the 5-hour usage window reaches this share."),
    ("Weekly limit", "Use it fully", "Use it fully / Spread over the week."),
    ("Push to main", "After all tests pass", "After all tests pass / Never (I merge myself)."),
    ("Build after each round", "Yes", "Build the deliverable after a verified merge."),
    ("Close unneeded apps when AFK", "No", "Only while AFK: close RAM-heavy apps the work does not need."),
    ("Own todos when the board runs dry", "Yes", "Invent cards from playtest findings, test gaps and polish."),
    ("Self-playtest", "Bot + screenshots", "Bot + screenshots / Tests only."),
    ("Usage tracking", "Off", "Off / ccusage."),
    ("Report language", "Same as the user", "Language of reports and card texts."),
    ("Report detail", "Normal", "Short / Normal / Detailed."),
]


def _col(name, ctype, role=None, options=()):
    c = {"name": name, "type": ctype, "role": role}
    if ctype == "select":
        c["options"] = [{"value": v, "color": col} for v, col in options]
    if ctype == "number" and name == "Progress":
        c["percent"] = True
    return c


def _pastel(values):
    return [(v, PASTELS[i % len(PASTELS)]) for i, v in enumerate(values)]


def new_board(project: str, title: str = "", subtitle: str = "", milestones=(), areas=(), repo: str = "") -> dict:
    """A complete empty board with every table the workflow uses (the app replaces Miro)."""
    milestones = list(milestones) or ["Setup", "M0 Prototype", "M1 Core", "M2 Content", "M3 Polish"]
    areas = list(areas) or ["General"]
    tables = [
        {"key": "kanban", "title": "Todo and Done", "kind": "kanban", "intro": "", "rows": [], "columns": [
            _col("Title", "text", "title"), _col("Status", "select", "status", DEFAULT_LANES),
            _col("Milestone", "select", None, _pastel(milestones)), _col("Description", "text", "description"),
            _col("Owner", "select", None, [("Claude", "#c6dcff"), ("You", "#ffbd83"), ("Claude and you", "#dedaff")]),
            _col("Ready", "select", None, [("Ready", "#adf0c7"), ("Blocked", "#ffc6c6")]),
            _col("Progress", "number"), _col("Session", "text")]},
        {"key": "status", "title": "My status", "kind": "table",
         "intro": "Present = you test and decide. Reachable = Claude tests, you decide design questions. "
                  "AFK = Claude tests and decides (reversibly).",
         "columns": [_col("Who", "text", "title"), _col("Status", "select", "status", [
             ("Present", "#adf0c7"), ("Reachable - on the move", "#fff6b6"), ("AFK", "#c6dcff")]),
             _col("Note for Claude (optional)", "text")],
         "rows": [{"id": "local-me", "cells": {"Who": "Me", "Status": "Present", "Note for Claude (optional)": ""}}]},
        {"key": "settings", "title": "Claude Session Settings", "kind": "table",
         "intro": "Claude reads this table at the start of every round.",
         "columns": [_col("Setting", "text", "title"), _col("Value", "text"), _col("What it does", "text")],
         "rows": [{"id": f"local-set{i:02d}", "cells": {"Setting": s, "Value": v, "What it does": w}}
                  for i, (s, v, w) in enumerate(SETTINGS_DEFAULTS)]},
        {"key": "ideas", "title": "Ideas inbox", "kind": "table",
         "intro": "Drop ideas here. Claude turns them into cards and marks them Read.", "rows": [],
         "columns": [_col("Idea", "text", "title"), _col("Details", "text"), _col("Status", "select", "status", [
             ("New", "#fff6b6"), ("Read", "#c6dcff"), ("Needs clarification", "#f8d3af"), ("Rejected", "#e7e7e7")]),
             _col("Created todos", "text"), _col("Worker note", "text")]},
        {"key": "review", "title": "Review questions", "kind": "table",
         "intro": "One row per Review card: test it, rate it, give a verdict.", "rows": [],
         "columns": [_col("Title", "text", "title"), _col("Area", "select", None, _pastel(areas)),
                     _col("How to test", "text"), _col("Current value", "text"), _col("Rating", "number"),
                     _col("Verdict", "select", "status", [("Keep", "#adf0c7"), ("Tweak", "#fff6b6"),
                                                          ("Rework", "#ffc6c6"), ("Not tested", "#e7e7e7")]),
                     _col("Your answer", "text")]},
        {"key": "design", "title": "Design questions", "kind": "table",
         "intro": "Decisions Claude needs or made. Answer the ones waiting for you.", "rows": [],
         "columns": [_col("Question", "text", "title"), _col("Area", "select", None, _pastel(areas)),
                     _col("Context", "text"), _col("Decision", "text"),
                     _col("Reversible", "select", None, [("Yes - config flag", "#adf0c7"),
                                                         ("Yes - documented default", "#c4f0f0"),
                                                         ("No - on hold", "#ffc6c6")]),
                     _col("Status", "select", "status", [("Waiting for you", "#ffbd83"), ("Decided by Claude", "#c6dcff"),
                                                         ("On hold", "#e7e7e7"), ("Answered", "#adf0c7")]),
                     _col("Your answer", "text")]},
        {"key": "user_tasks", "title": "Tasks for you", "kind": "table",
         "intro": "Things only you can deliver (sounds, art, texts, licences).", "rows": [],
         "columns": [_col("Task", "text", "title"),
                     _col("Type", "select", None, _pastel(["Sound", "Music", "Sprite / Art", "Voice line",
                                                           "Text / Writing", "Licence / Research", "Other"])),
                     _col("Status", "select", "status", [("Open", "#ffbd83"), ("In progress", "#fff6b6"),
                                                         ("Delivered", "#c6dcff"), ("Done", "#adf0c7"),
                                                         ("Not needed", "#e7e7e7")]),
                     _col("Priority", "select", None, [("High", "#ffc6c6"), ("Medium", "#fff6b6"), ("Low", "#e7e7e7")]),
                     _col("What I need", "text"), _col("Where it goes in the app", "text"),
                     _col("Format / specs", "text"), _col("Your result", "text"), _col("Card", "text")]},
    ]
    return {"schema": 1, "rev": 0, "project": project, "title": title or f"{project}: Spec and Plan",
            "subtitle": subtitle or "Source of truth: Docs/SPEC.md and Docs/PLAN.md in the repo.",
            "miro_url": "", "backend": "local", "repo": repo, "tables": tables, "frames": [],
            "log": [{"at": now_iso(), "by": "claude", "what": "board created"}], "updated": now_iso()}


def init_board(root: str, project: str, **kw) -> str:
    """Create <root>/board.json, config.json (backend local), outbox/, designs/, archive/, claims/."""
    b = Board(root)
    if b.exists():
        raise BoardError(f"{b.path} exists already - nothing changed")
    for d in ("outbox", "designs", "archive", "claims"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    cfg_path = os.path.join(root, "config.json")
    cfg = {}
    if os.path.exists(cfg_path):
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
    cfg.update({"backend": "local", "project": project})
    if kw.get("repo"):
        cfg["repo"] = kw["repo"]
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1, ensure_ascii=False)
    b.save_new(new_board(project, **kw))
    return b.path
