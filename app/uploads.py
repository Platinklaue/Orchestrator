"""Files the user delivers for "Tasks for you" rows (dropped into the app instead of copied into folders).

  <board-root>/uploads/<task-key>/<file>      task-key = U03 (or the row id when the task has no number)

The app writes the files and the row's "Your result" cell; Claude moves them where the task says they go.
"""
from __future__ import annotations

import os
import re

MAX_BYTES = 4 * 1024 ** 3   # 4 GB per file
_KEY = re.compile(r"^[A-Za-z0-9_\-]{1,60}$")


class UploadError(Exception):
    pass


def task_dir(root: str, key: str) -> str:
    if not _KEY.match(key or ""):
        raise UploadError("bad task key")
    return os.path.join(root, "uploads", key)


def safe_name(name: str) -> str:
    name = os.path.basename(str(name).replace("\\", "/"))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not name:
        raise UploadError("bad file name")
    return name[:180]


def listing(root: str) -> dict[str, list[dict]]:
    base = os.path.join(root, "uploads")
    out: dict[str, list[dict]] = {}
    if not os.path.isdir(base):
        return out
    for key in os.listdir(base):
        d = os.path.join(base, key)
        if os.path.isdir(d):
            files = [{"name": f, "size": os.path.getsize(os.path.join(d, f))}
                     for f in sorted(os.listdir(d)) if os.path.isfile(os.path.join(d, f)) and not f.endswith(".part")]
            if files:
                out[key] = files
    return out


def save_stream(root: str, key: str, name: str, stream, length: int) -> str:
    """Write <length> bytes from <stream>; returns the stored file name (a suffix avoids overwriting)."""
    if length <= 0:
        raise UploadError("empty file")
    if length > MAX_BYTES:
        raise UploadError("file too large (max 4 GB)")
    d = task_dir(root, key)
    os.makedirs(d, exist_ok=True)
    name = safe_name(name)
    stem, ext = os.path.splitext(name)
    final, n = name, 2
    while os.path.exists(os.path.join(d, final)):
        final, n = f"{stem} ({n}){ext}", n + 1
    part = os.path.join(d, final + ".part")
    left = length
    try:
        with open(part, "wb") as f:
            while left > 0:
                chunk = stream.read(min(1 << 20, left))
                if not chunk:
                    raise UploadError("upload interrupted")
                f.write(chunk)
                left -= len(chunk)
        os.replace(part, os.path.join(d, final))
    finally:
        if os.path.exists(part):
            os.remove(part)
    return final


def delete(root: str, key: str, name: str) -> None:
    p = os.path.join(task_dir(root, key), safe_name(name))
    if os.path.isfile(p):
        os.remove(p)


def file_path(root: str, key: str, name: str) -> str:
    p = os.path.join(task_dir(root, key), safe_name(name))
    if not os.path.isfile(p):
        raise UploadError("not found")
    return p
