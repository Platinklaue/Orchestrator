"""T70: end a Claude session's process (and the terminal tab it runs in) safely, Windows only.

Used by SessionControl.close (Charles: "close the virt assist session"). Pure ctypes, no psutil:
- `snapshot()`  pid -> Proc(pid, ppid, name) for all processes (CreateToolhelp32Snapshot).
- `creation_time(pid)` the process's creation FILETIME, used to tell a real parent/child from a
  reused pid (a parent must be older than its child; a stale ppid can point at a newer process).
- `plan_close(pid, snap, ctime, ...)` decides WHAT to end, without ending anything:
  the claude process, its descendants, and - when asked - the shell(s) of its terminal tab.
- `end(plan)` ends exactly those processes, each re-checked against its creation time inside the
  same handle, so a pid reused in between is never touched.

Terminal tab rule: walk up from claude while the parent is a shell (powershell, pwsh, cmd, bash, wsl;
at most 3 levels, e.g. pwsh -> cmd (claude.cmd shim) -> claude). Only if the topmost shell's own
parent is a terminal host (WindowsTerminal.exe, OpenConsole.exe, conhost.exe) are those shells ended,
so the tab closes. WindowsTerminal.exe itself (other tabs) and anything else is never ended.
claude and the shells are ended with exit code 0, so Windows Terminal treats it as a normal exit and
closes the tab (closeOnExit "graceful"/"automatic"). A session the app started as `wt ... claude`
has no shell: its tab closes when claude exits.
"""
from __future__ import annotations

import ctypes
import os
from collections.abc import Callable
from dataclasses import dataclass, field

SHELLS = {"powershell.exe", "pwsh.exe", "cmd.exe", "bash.exe", "wsl.exe"}
TERMINAL_HOSTS = {"windowsterminal.exe", "openconsole.exe", "conhost.exe"}
NEVER_END = TERMINAL_HOSTS | {"explorer.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
                              "services.exe", "lsass.exe", "svchost.exe", "system"}
MAX_SHELL_LEVELS = 3


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    name: str


@dataclass
class ClosePlan:
    root: int                                   # the claude process
    root_ctime: int | None
    descendants: list[tuple[int, int | None]] = field(default_factory=list)  # (pid, ctime), leaves first
    shells: list[tuple[int, int | None]] = field(default_factory=list)       # (pid, ctime), innermost first
    terminal_note: str = ""                     # why the terminal stays open / what closes it


# ---------------------------------------------------------------- Windows calls
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", ctypes.c_ulong), ("cntUsage", ctypes.c_ulong),
                ("th32ProcessID", ctypes.c_ulong), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", ctypes.c_ulong), ("cntThreads", ctypes.c_ulong),
                ("th32ParentProcessID", ctypes.c_ulong), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", ctypes.c_ulong), ("szExeFile", ctypes.c_wchar * 260)]


def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.OpenProcess.restype = ctypes.c_void_p
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
    k.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
    k.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.c_void_p] * 4
    k.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    return k


def snapshot() -> dict[int, Proc]:
    k = _k32()
    h = k.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not h or h == ctypes.c_void_p(-1).value:
        return {}
    out: dict[int, Proc] = {}
    try:
        e = _PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k.Process32FirstW(h, ctypes.byref(e))
        while ok:
            out[int(e.th32ProcessID)] = Proc(int(e.th32ProcessID), int(e.th32ParentProcessID), e.szExeFile)
            ok = k.Process32NextW(h, ctypes.byref(e))
    finally:
        k.CloseHandle(h)
    return out


def _ctime_of_handle(k, h) -> int | None:
    from ctypes import wintypes
    t = [wintypes.FILETIME() for _ in range(4)]
    if not k.GetProcessTimes(h, *(ctypes.byref(x) for x in t)):
        return None
    return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime


def creation_time(pid: int) -> int | None:
    k = _k32()
    h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return None
    try:
        return _ctime_of_handle(k, h)
    finally:
        k.CloseHandle(h)


def terminate(pid: int, expected_ctime: int | None, exit_code: int = 0) -> bool:
    """End one process, only if it still is the process we planned for (same creation time)."""
    k = _k32()
    h = k.OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        if expected_ctime is not None and _ctime_of_handle(k, h) != expected_ctime:
            return False  # pid reused - not ours
        return bool(k.TerminateProcess(h, exit_code))
    finally:
        k.CloseHandle(h)


# ---------------------------------------------------------------- planning (pure, testable)
def _older(parent_ct: int | None, child_ct: int | None) -> bool:
    """A real parent was created before its child (else the ppid is stale and the pid reused)."""
    return parent_ct is not None and child_ct is not None and parent_ct <= child_ct


def ancestors(pid: int, snap: dict[int, Proc], ctime: Callable[[int], int | None], limit: int = 12) -> list[int]:
    out, cur = [], pid
    for _ in range(limit):
        p = snap.get(cur)
        if p is None or p.ppid in (0, cur) or p.ppid not in snap or not _older(ctime(p.ppid), ctime(cur)):
            break
        out.append(p.ppid)
        cur = p.ppid
    return out


def descendants(pid: int, snap: dict[int, Proc], ctime: Callable[[int], int | None]) -> list[int]:
    """All real descendants, leaves first."""
    kids: dict[int, list[int]] = {}
    for p in snap.values():
        if p.pid != p.ppid:
            kids.setdefault(p.ppid, []).append(p.pid)
    out: list[int] = []

    def walk(parent: int, depth: int):
        if depth > 20:
            return
        pct = ctime(parent)
        for child in kids.get(parent, []):
            if child in out or not _older(pct, ctime(child)):
                continue
            walk(child, depth + 1)
            out.append(child)
    walk(pid, 0)
    return out


def plan_close(pid: int, snap: dict[int, Proc], ctime: Callable[[int], int | None], *,
               terminal: bool = True, protect: set[int] = frozenset(),
               keep_names: set[str] = frozenset()) -> ClosePlan:
    """Decide what to end for the claude process `pid`. Never includes a protected pid (the app and its
    ancestors), a terminal host, a system process or a program named in `keep_names` (the config's
    heavy programs such as the Unity editor: they may hold unsaved work, so they are left running)."""
    keep = {n.lower() for n in keep_names} | NEVER_END
    protected = set(protect)
    for p in list(protect):
        protected.update(ancestors(p, snap, ctime))
    if pid in protected:
        raise ValueError("refusing to end the app itself")
    plan = ClosePlan(pid, ctime(pid))
    for d in descendants(pid, snap, ctime):
        proc = snap.get(d)
        if d in protected or (proc and proc.name.lower() in keep):
            continue
        plan.descendants.append((d, ctime(d)))
    if not terminal:
        plan.terminal_note = "terminal left open (not asked to close it)"
        return plan
    chain: list[int] = []
    cur = pid
    for _ in range(MAX_SHELL_LEVELS):
        up = ancestors(cur, snap, ctime, limit=1)
        if not up or snap[up[0]].name.lower() not in SHELLS:
            break
        chain.append(up[0])
        cur = up[0]
    if not chain:
        host = ancestors(pid, snap, ctime, limit=1)
        hn = snap[host[0]].name if host else "none"
        plan.terminal_note = (f"no shell between claude and its terminal ({hn}): the tab closes with claude"
                              if hn.lower() in TERMINAL_HOSTS else
                              f"terminal not found (parent {hn}); only claude was ended")
        return plan
    top_parent = ancestors(chain[-1], snap, ctime, limit=1)
    host = snap[top_parent[0]].name if top_parent else "none"
    if host.lower() not in TERMINAL_HOSTS:
        plan.terminal_note = f"terminal left open: its shell runs inside {host}, not a terminal tab"
        return plan
    if any(s in protected for s in chain):
        plan.terminal_note = "terminal left open: the app itself runs in that terminal"
        return plan
    plan.shells = [(s, ctime(s)) for s in chain]
    plan.terminal_note = f"terminal tab closed ({snap[chain[-1]].name} in {host})"
    return plan


def end(plan: ClosePlan, kill: Callable[[int, int | None, int], bool] = terminate) -> dict:
    """Run a plan: descendants (leaves first), then claude, then the tab's shells (innermost first)."""
    ended = [d for d, ct in plan.descendants if kill(d, ct, 1)]
    root = kill(plan.root, plan.root_ctime, 0)
    shells = [s for s, ct in plan.shells if kill(s, ct, 0)] if root else []
    return {"claude": root, "descendants": ended, "shells": shells}


def close_process(pid: int, proc_start: str | int | None, *, terminal: bool = True,
                  protect: set[int] | None = None, keep_names: set[str] = frozenset()) -> tuple[ClosePlan, dict]:
    """Plan and end. `proc_start` (registry FILETIME) must match the live process, else nothing happens."""
    ct = creation_time(pid)
    if ct is None or (proc_start is not None and abs(ct - int(proc_start)) >= 10_000_000):
        raise ValueError("the session's process is not running any more")
    plan = plan_close(pid, snapshot(), creation_time, terminal=terminal,
                      protect=protect if protect is not None else {os.getpid()}, keep_names=keep_names)
    plan.root_ctime = ct
    return plan, end(plan)
