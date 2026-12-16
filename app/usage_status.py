"""Claude Code status line: shows the 5-hour / weekly usage and records it for the Orchestrator app.

Configured in ~/.claude/settings.json as "statusLine": {"type": "command", "command": "python <this file>"}.
Claude Code passes the session JSON on stdin; `rate_limits` (Pro/Max) holds five_hour / seven_day
{used_percentage, resets_at (unix seconds)}. Every session writes the newest numbers to
%APPDATA%/SessionOrchestrator/usage.json, which the app reads for the usage bar and the auto-pause.
Must stay fast and never fail: the line is drawn under the input box of every session.
"""
import json
import os
import sys
import time

OUT = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "SessionOrchestrator", "usage.json")


def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
    except ValueError:
        data = {}
    rl = data.get("rate_limits") or {}
    parts = []
    model = (data.get("model") or {}).get("display_name")
    if model:
        parts.append(model)
    rec = {}
    for key, label in (("five_hour", "5h"), ("seven_day", "week")):
        w = rl.get(key) or {}
        pct, resets = w.get("used_percentage"), w.get("resets_at")
        if pct is None:
            continue
        rec[key] = {"used_percentage": pct, "resets_at": resets}
        txt = f"{label} {pct:.0f}%"
        if resets and key == "five_hour":
            txt += " · resets " + time.strftime("%H:%M", time.localtime(resets))
        parts.append(txt)
    if rec:
        rec.update(updated=time.time(), session_id=data.get("session_id"), cwd=data.get("cwd"))
        try:
            # An idle session redraws with old numbers: never replace newer ones (the app also polls /usage).
            try:
                with open(OUT, encoding="utf-8") as f:
                    old = json.load(f)
            except (OSError, ValueError):
                old = {}
            for key in ("five_hour", "seven_day"):
                o, n = old.get(key) or {}, rec.get(key) or {}
                o_res, n_res = o.get("resets_at") or 0, n.get("resets_at") or 0
                if o and (not n or o_res > n_res + 600 or (abs(o_res - n_res) <= 600 and
                          (o.get("used_percentage") or 0) > (n.get("used_percentage") or 0))):
                    rec[key] = o
            os.makedirs(os.path.dirname(OUT), exist_ok=True)
            tmp = f"{OUT}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rec, f)
            os.replace(tmp, OUT)
        except OSError:
            pass
    sys.stdout.buffer.write("  ·  ".join(parts).encode("utf-8"))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - a status line must never break the session
        pass
