"""board.py - read and write a project's local board (replaces the Miro calls of miro-orchestrator).

Pick the board with --project <name> (Dungeon_Game, Luna, ...), --root <board folder>, or BOARD_ROOT.

  board.py round                       My status + settings + new ideas + open questions (start of a round)
  board.py summary                     lanes, roadmap, open items
  board.py tables                      table keys, titles, columns and select options
  board.py list <table> [Col=Val ...]  rows (filter), e.g. list kanban Status="Review: playtest"
  board.py get <table> <row>           one row, all columns (row = T38, D04, U01, R12, title or record id)
  board.py set <table> <row> Col=Val [Col=Val ...] [--add-option]
  board.py add <table> Col=Val ...     new row, prints its key
  board.py delete <table> <row>        (only processed ideas - never cards or review rows)
  board.py next <T|R|D|U>              next free number
  board.py apply-outbox [--dry-run]    apply worker outbox/*.json to the kanban and archive them
  board.py json                        the whole board as JSON
  board.py init --name <Project> [--milestones "Setup,M0 ...,M1 ..."] [--areas "A,B"] [--repo <path>]
                                       create a new, empty board (every table) in --root. Put the board folder
                                       next to the repo as .<repo>_board so the app finds it.

Design rounds (the app's "Designs" tab; format in designs.py):
  board.py designs list                       rounds with status and verdict count
  board.py designs get <round-id>             the round and the user's submitted verdicts (--json for raw)
  board.py designs add <folder> [--replace]   publish a round: <folder>/round.json + images
  board.py designs status <round-id> <open|answered|closed>

Art board (the app's "Art" tab; screenshots, GIFs, renders, sprites with permanent IDs - see gallery.py):
  board.py gallery add <file> --folder "Characters/Dragon" --reason "why it was made" [--title ..]
           [--model claude-opus-5-5|PixelLab|Blender..] [--kind sprite|render|screenshot|gif|video|concept|ui|other]
           [--card T330] [--parent 7 [--supersede]] [--prompt ..] [--move]          prints the new #ID
  board.py gallery list [folder] [--all]      current items (--all: also superseded/rejected/archived)
  board.py gallery get <#id>                  full info, lineage and the stored file path (to restore it)
  board.py gallery note <#id> "used as idle sprite in Assets/Art/Dragon"
  board.py gallery set <#id> [--status superseded|rejected|archived|current] [--folder ..] [--title ..]

Builds (the "Current version" panel on the app's Overview):
  board.py build add --version 0.0.3 --path "C:/.../Build/Game.exe" [--notes "what changed"]
           [--image screenshot.png | --preview <#gallery id>] [--card T88] [--commit abc123] [--model ..]
  board.py build list | board.py build current

Tables: kanban, status, settings, ideas, review, design, user_tasks (or a table title).
Add --json to list/get for machine-readable output.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import boardstore as bs  # noqa: E402
import designs  # noqa: E402
import gallery  # noqa: E402
import builds  # noqa: E402


def resolve_root(args) -> str:
    if args.root:
        return args.root
    if args.project:
        import projects
        return projects.get(args.project)["root"]
    if os.environ.get("BOARD_ROOT"):
        return os.environ["BOARD_ROOT"]
    sys.exit("Choose a board: --project <name>, --root <board folder> or set BOARD_ROOT.")


def kv(pairs: list[str]) -> dict:
    out = {}
    for p in pairs:
        if "=" not in p:
            sys.exit(f"Expected Column=Value, got '{p}'")
        k, v = p.split("=", 1)
        out[k.strip()] = v
    return out


def show_row(t: dict, r: dict, full=False) -> str:
    c = r["cells"]
    if not full:
        tc, sc = bs.title_col(t), bs.status_col(t)
        extra = [f"{k}={v}" for k, v in c.items() if k not in (tc, sc) and v not in ("", None)
                 and k not in ("Description",) and len(str(v)) < 40]
        return f"{c.get(tc, '')}  [{c.get(sc, '') if sc else ''}]  " + "  ".join(extra)
    return "\n".join(f"  {k}: {v}" for k, v in c.items())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project")
    ap.add_argument("--root")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--add-option", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--who", default="claude")
    ap.add_argument("--replace", action="store_true")
    for opt in ("folder", "reason", "model", "kind", "card", "parent", "prompt", "status", "tags"):
        ap.add_argument("--" + opt)
    ap.add_argument("--supersede", action="store_true")
    for opt in ("version", "path", "notes", "image", "preview", "commit"):
        ap.add_argument("--" + opt)
    ap.add_argument("--move", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--name")
    ap.add_argument("--title", default="")
    ap.add_argument("--milestones", default="")
    ap.add_argument("--areas", default="")
    ap.add_argument("--repo", default="")
    ap.add_argument("cmd")
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    root = resolve_root(a)
    board = bs.Board(root)
    try:
        run(a, root, board)
    except (bs.BoardError, designs.DesignError, gallery.GalleryError, builds.BuildError) as e:
        sys.exit(f"error: {e}")


def run(a, root, board):
    cmd, rest = a.cmd, a.rest
    if cmd == "init":
        if not a.name:
            sys.exit("init needs --name <Project>")

        def split(v):
            return [x.strip() for x in v.split(",") if x.strip()]
        print("created", bs.init_board(root, a.name, title=a.title, milestones=split(a.milestones),
                                       areas=split(a.areas), repo=a.repo))
        return
    if cmd == "designs":
        return run_designs(a, root, rest)
    if cmd == "gallery":
        return run_gallery(a, root, rest)
    if cmd == "build":
        return run_build(a, root, rest)
    if cmd == "apply-outbox":
        rep = bs.apply_outbox(root, dry_run=a.dry_run, who=a.who)
        print("\n".join(rep) if rep else "outbox empty")
        return
    data = board.load()
    if cmd == "json":
        print(json.dumps(data, indent=1, ensure_ascii=False))
    elif cmd == "tables":
        for t in data["tables"]:
            print(f"{t['key']}  ({t['title']}, {len(t['rows'])} rows)")
            for c in t["columns"]:
                opts = ", ".join(o["value"] for o in c.get("options", []))
                print(f"    {c['name']} [{c['type']}{'/' + c['role'] if c.get('role') else ''}]" + (f": {opts}" if opts else ""))
    elif cmd == "round":
        s = bs.table(data, "status")
        if s["rows"]:
            c = s["rows"][0]["cells"]
            print(f"My status: {c.get('Status')}" + (f"  - note: {list(c.values())[-1]}" if list(c.values())[-1] else ""))
        try:
            print("Settings:")
            for r in bs.table(data, "settings")["rows"]:
                vals = list(r["cells"].values())
                print(f"  {vals[0]}: {vals[1] if len(vals) > 1 else ''}")
        except bs.BoardError:
            pass
        for key, col, val, label in (("ideas", "Status", "New", "New ideas"),
                                     ("design", "Status", "Answered", None),
                                     ("user_tasks", "Status", "Delivered", "Delivered tasks")):
            try:
                t = bs.table(data, key)
            except bs.BoardError:
                continue
            if key == "design":
                rows = [r for r in t["rows"] if r["cells"].get("Your answer") and r["cells"].get("Status") != "Answered"]
                label = "Design questions with a new answer"
            else:
                rows = [r for r in t["rows"] if r["cells"].get(col) == val]
            print(f"{label}: {len(rows)}")
            for r in rows:
                print("  " + show_row(t, r))
                if key == "user_tasks":
                    for ln in str(r["cells"].get("Your result") or "").splitlines():
                        if ln.strip():
                            print("      " + ln)   # incl. "📎 Files in <board-root>\uploads\U03: ..." from the app
        try:
            t = bs.table(data, "review")
            rows = [r for r in t["rows"] if r["cells"].get("Your answer") and not
                    str(r["cells"].get("Your answer")).startswith("[Claude")]
            print(f"Review rows with your answer: {len(rows)}")
            for r in rows:
                print("  " + show_row(t, r))
        except bs.BoardError:
            pass
        print(f"Outbox files waiting: {bs.outbox_count(root)}")
    elif cmd == "summary":
        s = bs.summary(data)
        print(f"{s.get('title')}  (rev {s.get('rev')}, {s.get('backend')})")
        for lane, n in (s.get("lanes") or {}).items():
            print(f"  {lane}: {n}")
        print("Roadmap:")
        for n in bs.roadmap(data):
            print(f"  {n['milestone']}: {n['done']}/{n['total']} done, {n['review']} review, {n['in_progress']} in progress [{n['state']}]")
    elif cmd == "list":
        t = bs.table(data, rest[0])
        flt = kv(rest[1:])
        rows = [r for r in t["rows"] if all(str(r["cells"].get(bs.column(t, k)["name"], "")).lower() == v.lower()
                                            for k, v in flt.items())]
        if a.json:
            print(json.dumps(rows, indent=1, ensure_ascii=False))
        else:
            for r in rows:
                print(show_row(t, r))
            print(f"({len(rows)} rows)")
    elif cmd == "get":
        t = bs.table(data, rest[0])
        r = bs.find_row(t, rest[1])
        print(json.dumps(r, indent=1, ensure_ascii=False) if a.json else show_row(t, r, full=True))
    elif cmd == "set":
        print(board.change(lambda d: bs.set_cells(d, rest[0], rest[1], kv(rest[2:]), a.add_option), who=a.who))
    elif cmd == "add":
        print(board.change(lambda d: bs.add_row(d, rest[0], kv(rest[1:]), a.add_option), who=a.who))
    elif cmd == "delete":
        print(board.change(lambda d: bs.delete_row(d, rest[0], rest[1]), who=a.who))
    elif cmd == "next":
        print(bs.next_number(data, (rest or ["T"])[0]))
    else:
        sys.exit(f"Unknown command {cmd}. See board.py --help")


def _gline(it: dict) -> str:
    st = "" if it["status"] == "current" else f" [{it['status']}]"
    return (f"#{it['id']}{st}  {it['folder']}/  {it['title']}  ({it['kind']}, {it['created'][:10]}"
            + (f", {it['card']}" if it.get("card") else "") + ")")


def run_gallery(a, root, rest):
    sub = rest[0] if rest else "list"
    who = a.who if a.who != "claude" else (os.environ.get("CLAUDE_SESSION_NAME") or "claude")
    if sub == "add":
        if len(rest) < 2 or not a.folder:
            sys.exit('gallery add <file> --folder "A/B" --reason "..." [--title --model --kind --card --parent]')
        it = gallery.add(root, rest[1], folder=a.folder, title=a.title or "", reason=a.reason or "",
                         model=a.model or "", by=who, kind=a.kind or "", card=a.card or "", parent=a.parent,
                         prompt=a.prompt or "", tags=[t.strip() for t in (a.tags or "").split(",") if t.strip()],
                         supersede=a.supersede, move=a.move)
        print(f"#{it['id']}  {it['folder']}/{it['title']}  -> {gallery.file_path(root, it['id'])}")
    elif sub == "list":
        data = gallery.load(root)
        folder = gallery.clean_folder(rest[1]) if len(rest) > 1 else ""
        items = [it for it in data["items"].values() if (a.all or it["status"] == "current")
                 and (not folder or it["folder"] == folder or it["folder"].startswith(folder + "/"))]
        items.sort(key=lambda it: (it["folder"].lower(), it["id"]))
        if a.json:
            print(json.dumps(items, indent=1, ensure_ascii=False))
            return
        for it in items:
            print(_gline(it))
        print(f"({len(items)} items)")
    elif sub == "get":
        data = gallery.load(root)
        it = gallery.get(data, rest[1])
        if a.json:
            print(json.dumps(it | gallery.lineage(data, it["id"]), indent=1, ensure_ascii=False))
            return
        lin = gallery.lineage(data, it["id"])
        print(_gline(it))
        for k in ("model", "by", "reason", "prompt", "card", "tags", "source"):
            if it.get(k):
                print(f"  {k}: {', '.join(it[k]) if isinstance(it[k], list) else it[k]}")
        print(f"  file: {gallery.file_path(root, it['id'])}")
        if lin["ancestors"]:
            print("  derived from: " + " → ".join(f"#{x}" for x in lin["ancestors"]))
        if lin["children"]:
            print("  versions made from it: " + ", ".join(f"#{x}" for x in lin["children"]))
        print("  history:")
        for h in it["history"]:
            print(f"    {h['at'][:16].replace('T', ' ')}  {h['by']}: {h['what']}")
    elif sub == "note":
        gallery.note(root, rest[1], " ".join(rest[2:]), by=who)
        print("noted")
    elif sub == "set":
        it = gallery.set_fields(root, rest[1], by=who, status=a.status, folder=a.folder, title=a.title or None)
        print(_gline(it))
    else:
        sys.exit("gallery: add | list | get | note | set  (see board.py --help)")


def run_build(a, root, rest):
    sub = rest[0] if rest else "current"
    who = a.who if a.who != "claude" else (os.environ.get("CLAUDE_SESSION_NAME") or "claude")
    if sub == "add":
        if not a.version:
            sys.exit('build add --version 0.0.3 --path <exe|zip|apk|folder> [--notes --image|--preview --card --commit]')
        b = builds.add(root, a.version, a.path or "", notes=a.notes or "", by=who, image=a.image or "",
                       preview=a.preview, card=a.card or "", commit=a.commit or "", model=a.model or "")
        print(f"build {b['version']} ({b['kind']})" + (f", preview #{b['preview']}" if b["preview"] else ""))
    elif sub == "list":
        for b in builds.load(root)["builds"]:
            print(f"{b['version']}  {b['created'][:16].replace('T', ' ')}  {b['kind']}  {b['path']}"
                  + (f"  - {b['notes']}" if b["notes"] else ""))
    elif sub == "current":
        b = builds.get(root)
        print(json.dumps(b, indent=1, ensure_ascii=False) if a.json else
              f"{b['version']}  {b['created'][:16].replace('T', ' ')}  {b['path']}  {b['notes']}")
    else:
        sys.exit("build: add | list | current")


def run_designs(a, root, rest):
    sub = rest[0] if rest else "list"
    if sub == "list":
        rounds = designs.list_rounds(root)
        if a.json:
            print(json.dumps(rounds, indent=1, ensure_ascii=False))
            return
        for r in rounds:
            v = r.get("verdicts")
            extra = f", {len(v['items'])} verdict(s) {v['submitted']}" if v else ""
            print(f"{r['id']}  [{r.get('status')}]  {r.get('card', '')} {r.get('title', '')}  "
                  f"({len(r.get('options') or [])} options{extra})")
            for pr in r.get("problems") or []:
                print(f"    problem: {pr}")
        print(f"({len(rounds)} rounds, {sum(r.get('status') == 'open' for r in rounds)} open)")
    elif sub == "get":
        r = designs.load_round(root, rest[1])
        if a.json:
            print(json.dumps(r, indent=1, ensure_ascii=False))
            return
        print(f"{r['id']}  [{r.get('status')}]  {r.get('card', '')} {r.get('title', '')}")
        v = r.get("verdicts")
        if not v:
            print("No verdicts submitted yet." + (" (the user has a draft open)" if r.get("draft") else ""))
            return
        print(f"Submitted {v['submitted']}:")
        for it in v["items"]:
            print(f"  {it['kind'].upper():9} {', '.join(it['options'])}" + (f"  - {it['note']}" if it["note"] else ""))
        if v.get("note"):
            print(f"  Note: {v['note']}")
    elif sub == "add":
        rid = designs.add_round(root, rest[1], replace=a.replace)
        print(f"published {rid} -> {designs.round_dir(root, rid)}")
    elif sub == "status":
        designs.set_status(root, rest[1], rest[2])
        print(f"{rest[1]}: {rest[2]}")
    else:
        sys.exit("designs: list | get <id> | add <folder> | status <id> <status>")


if __name__ == "__main__":
    main()
