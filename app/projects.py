"""Find the projects that have a board folder, and import their Miro boards.

A project = a board folder `.<name>_board` (the miro-orchestrator shared folder) next to the repo.
Overrides (Miro URL, display name, repo, hidden) live in %APPDATA%/SessionOrchestrator/projects.json.
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess

import boardstore
import core

PROJECTS_FILE = os.path.join(core.APP_DIR, "projects.json")
SEARCH_DIRS = [os.path.join(core.HOME, d) for d in ("Unity", "Side_Projects", "Projects", "source", "repos")]
WIDE_SCOPE = {"scope_x": -8000, "scope_y": -3000, "scope_width": 40000, "scope_height": 20000}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def load_overrides() -> dict:
    try:
        with open(PROJECTS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_override(root: str, **kw):
    d = load_overrides()
    d.setdefault(root, {}).update(kw)
    os.makedirs(core.APP_DIR, exist_ok=True)
    with open(PROJECTS_FILE, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2)


def _config(root: str) -> dict:
    try:
        with open(os.path.join(root, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def discover(extra_dirs: list[str] = ()) -> list[dict]:
    dirs = list(dict.fromkeys([*SEARCH_DIRS, *extra_dirs]))
    roots = []
    for d in dirs:
        roots += [p for p in glob.glob(os.path.join(d, ".*_board")) if os.path.isdir(p)]
    over = load_overrides()
    roots += [r for r in over if os.path.isdir(r)]
    out, seen = [], set()
    for root in roots:
        root = os.path.normpath(root)
        if root.lower() in seen:
            continue
        seen.add(root.lower())
        cfg, ov = _config(root), over.get(root, {})
        if ov.get("hidden"):
            continue
        base = re.sub(r"^\.|_board$", "", os.path.basename(root))
        parent = os.path.dirname(root)
        repo = ov.get("repo") or cfg.get("repo")
        if not repo:
            for d in os.listdir(parent):
                if _norm(d) == _norm(base) and os.path.isdir(os.path.join(parent, d)):
                    repo = os.path.join(parent, d)
                    break
        name = ov.get("name") or (os.path.basename(repo) if repo else base)
        url = ov.get("miro_url") or cfg.get("board_url") or cfg.get("miro_url") or ""
        b = boardstore.Board(root)
        out.append({"id": _norm(name), "name": name, "root": root, "repo": repo or "", "miro_url": url,
                    "has_board": b.exists(), "mtime": b.mtime(), "outbox": boardstore.outbox_count(root),
                    "backend": cfg.get("backend", "miro")})
    out.sort(key=lambda p: p["name"].lower())
    return out


def get(project_id: str) -> dict:
    for p in discover():
        if p["id"] == project_id or p["name"].lower() == project_id.lower():
            return p
    raise boardstore.BoardError(f"Unknown project '{project_id}'")


# ------------------------------------------------------------------ Miro import (one headless read)
def _miro_read(url: str, args: dict, cfg: dict) -> str:
    """Run one headless Claude call that does a single canvas_read_as_svg; return the SVG."""
    call = {"miro_url": url, **args, "invocation_source": "skill", "is_repository": False}
    prompt = ("Call the tool mcp__plugin_miro_miro__canvas_read_as_svg exactly once with exactly these "
              f"arguments, then reply with the single word done:\n{json.dumps(call)}")
    os.makedirs(core.RELAY_DIR, exist_ok=True)
    cmd = [core._claude_exe(), "-p", "--model", cfg.get("relay_model", "haiku"), "--output-format", "stream-json",
           "--verbose", "--allowedTools", "mcp__plugin_miro_miro__canvas_read_as_svg"]
    r = subprocess.run(cmd, cwd=core.RELAY_DIR, input=prompt, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300, creationflags=core.CREATE_NO_WINDOW)
    read_ids = set()
    for line in (r.stdout or "").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        blocks = [b for b in (ev.get("message") or {}).get("content") or [] if isinstance(b, dict)]
        if ev.get("type") == "assistant":
            read_ids |= {b.get("id") for b in blocks
                         if b.get("type") == "tool_use" and b.get("name", "").endswith("canvas_read_as_svg")}
            continue
        if ev.get("type") != "user":
            continue
        for block in blocks:
            if block.get("type") != "tool_result" or block.get("tool_use_id") not in read_ids:
                continue
            content = block.get("content")
            text = content if isinstance(content, str) else "".join(
                c.get("text", "") for c in content or [] if isinstance(c, dict))
            m = re.search(r"saved to (.+?\.txt)", text)
            if m:
                with open(m.group(1).strip(), encoding="utf-8") as f:
                    text = f.read()
            try:
                data = json.loads(text)
            except ValueError:
                raise boardstore.BoardError("Miro read failed: " + text[:300])
            if not data.get("success", True):
                raise boardstore.BoardError("Miro read failed: " + str(data.get("message"))[:300])
            return data.get("svg", "")
    raise boardstore.BoardError("No Miro result. Is the Miro plugin connected? " + (r.stderr or r.stdout)[-300:])


def _known_widget_ids(root: str) -> list[str]:
    ids = []
    cfg = _config(root)
    for k in ("kanban_id", "ideas_id"):
        if cfg.get(k):
            ids.append(str(cfg[k]))
    try:
        with open(os.path.join(root, "design_table.json"), encoding="utf-8") as f:
            dt = json.load(f)
        for k, v in dt.items():
            if k in ("widget", "review_table") and isinstance(v, str):
                ids.append(v)
            elif isinstance(v, dict) and isinstance(v.get("widget"), str):
                ids.append(v["widget"])
    except (OSError, ValueError):
        pass
    return list(dict.fromkeys(ids))


def import_from_miro(p: dict, cfg: dict, log=print) -> dict:
    url = p["miro_url"]
    if not url:
        raise boardstore.BoardError(f"No Miro URL known for {p['name']} - set one first.")
    log(f"{p['name']}: reading the Miro board…")
    svg = _miro_read(url, WIDE_SCOPE, cfg)
    if '"kanban"' not in svg:
        # Big boards: the project area may lie elsewhere. Find it from the known widgets, then read around it.
        ids = _known_widget_ids(p["root"])
        if ids:
            log(f"{p['name']}: kanban not in the wide read - locating the project area…")
            part = _miro_read(url, {"widget_ids": ids}, cfg)
            boxes = [tuple(map(float, b.split())) for b in re.findall(r'data-rendered-bounds="([^"]+)"', part)]
            if boxes:
                x0 = min(b[0] for b in boxes) - 12000
                y0 = min(b[1] for b in boxes) - 5000
                x1 = max(b[0] + b[2] for b in boxes) + 4000
                y1 = max(b[1] + b[3] for b in boxes) + 3000
                svg = _miro_read(url, {"scope_x": int(x0), "scope_y": int(y0), "scope_width": int(x1 - x0),
                                       "scope_height": int(y1 - y0)}, cfg)
                if '"kanban"' not in svg:
                    svg = part
    os.makedirs(os.path.join(p["root"], "archive"), exist_ok=True)
    with open(os.path.join(p["root"], "archive", "miro_import.svg"), "w", encoding="utf-8") as f:
        f.write(svg)
    data = boardstore.parse_svg(svg, p["name"], url)
    boardstore.ensure_core_tables(data)
    data["repo"] = p["repo"]
    boardstore.Board(p["root"]).save_new(data)
    s = boardstore.summary(data)
    log(f"{p['name']}: imported {s.get('cards', 0)} cards, {len(data['tables'])} tables, {len(data['frames'])} frames")
    return s


def set_backend(p: dict, backend: str):
    """'local' = the app board is the source of truth (Claude uses board.py); 'miro' = the old way."""
    path = os.path.join(p["root"], "config.json")
    cfg = _config(p["root"])
    cfg["backend"] = backend
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1, ensure_ascii=False)

    def mark(data):
        data["backend"] = backend
        return f"backend={backend}"
    boardstore.Board(p["root"]).change(mark, who="app")
