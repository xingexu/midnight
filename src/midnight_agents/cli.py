"""The `midnight` command."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import sqlite3
import sys
import time
from pathlib import Path

from . import __version__, diagnostics, install, store, usage
from .snapshots import SnapshotError, Snapshots, data_dir, find_root, is_too_broad

COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
MARKS = {"prompt": ("›", 36), "outside": ("✎", 33), "rewind": ("↺", 35)}
STATES = {"ok": ("•", 32), "failed": ("✗", 31), "stopped": ("–", 90), "running": ("…", 36)}


def paint(text: str, code: int) -> str:
    return f"\033[{code}m{text}\033[0m" if COLOR else text


def printable(text: str) -> str:
    return "".join(c if c.isprintable() else " " for c in text)


def dollars(value: float | None) -> str:
    return "" if value is None else f"${value:.2f}" if value >= 0.1 else f"${value:.3f}"


def deadline(signum, frame):
    raise TimeoutError("Recording deadline exceeded")


def hook() -> int:
    """Fail open before Claude's outer timeout, even on a stalled Git or lock."""
    previous = signal.signal(signal.SIGALRM, deadline)
    signal.setitimer(signal.ITIMER_REAL, 2)
    try:
        from .recorder import record
        response = record(json.load(sys.stdin))
        if response:
            print(json.dumps(response))
        return 0
    except TimeoutError:
        category = "timeout"
    except sqlite3.Error:
        category = "database"
    except SnapshotError:
        category = "snapshot"
    except (ValueError, KeyError, TypeError):
        category = "input"
    except BaseException:
        category = "internal"
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    with contextlib.suppress(OSError):
        data_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
        flags = os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(data_dir() / "errors.log", flags, 0o600), "a") as log:
            log.write(time.strftime("%F %T ") + category + "\n")
    return 0


def pick(prefix: str | None):
    with store.connect() as db:
        if prefix:
            return store.session(db, prefix)
        with contextlib.suppress(LookupError):
            return store.session(db, root=str(find_root(os.getcwd())))
        raise LookupError("No session recorded for this project yet. Try `midnight sessions`.")


def describe(row) -> str:
    if row["kind"] == "outside":
        return f"Edited outside the agent: {row['summary']}"
    if row["kind"] == "rewind":
        return f"Rewound {row['summary']}"
    return f"{row['tool']} {row['summary']}" if row["tool"] else row["summary"]


def cmd_install(args) -> int:
    root = find_root(os.getcwd())
    path = install.settings_path(args.everywhere, root)
    install.install(path)
    if not args.everywhere and not is_too_broad(root):
        # Hooks only get two seconds, which a large project's first snapshot can exceed.
        print("Taking the first snapshot…", flush=True)
        try:
            snaps = Snapshots(root)
            with store.storage_lock(), snaps.lock():
                snaps.take()
        except (SnapshotError, RuntimeError, OSError) as error:
            print(f"Could not take it yet, so the first session will try again: {error}", file=sys.stderr)
    print(f"Recording is on. Hooks added to {path}\nStart a new Claude Code session, then run: midnight open")
    return 0


def cmd_uninstall(args) -> int:
    path = install.settings_path(args.everywhere, find_root(os.getcwd()))
    print(f"Hooks removed from {path}" if install.uninstall(path) else f"No midnight hooks in {path}")
    return 0


def cmd_sessions(args) -> int:
    with store.connect() as db:
        rows = db.execute("""SELECT s.*, (SELECT COUNT(*) FROM steps WHERE session_id = s.id AND kind = 'tool') AS n
                             FROM sessions s ORDER BY started_at DESC LIMIT 30""").fetchall()
    for row in rows:
        when = time.strftime("%b %d %H:%M", time.localtime(row["started_at"]))
        print(f"{printable(row['id'])}  {when}  {row['n']:>4} steps  {Path(row['root']).name}  {printable(row['title'] or '')[:60]}")
    if not rows:
        print("Nothing recorded yet. Run `midnight install` in a project first.")
    return 0


def cmd_log(args) -> int:
    session = pick(args.session)
    spent = usage.read(session["transcript"])
    with store.connect() as db:
        rows = store.steps(db, session["id"])
        lines = {r[0]: r[1:] for r in db.execute(
            "SELECT step_id, COUNT(*), SUM(added), SUM(removed) FROM files GROUP BY step_id")}
    for row in rows:
        mark, color = MARKS.get(row["kind"]) or STATES[row["state"]]
        files = lines.get(row["id"])
        change = f"  {paint(f'+{files[1]}', 32)} {paint(f'-{files[2]}', 31)}" if files else ""
        price = dollars((spent["steps"].get(row["tool_use_id"]) or {}).get("cost"))
        number = "now" if row["state"] == "running" else row["seq"]
        print(f"{number:>4} {paint(mark, color)} {printable(describe(row))[:90]}{change}  {paint(price, 90)}".rstrip())
    if spent["cost"] is not None:
        print(f"\nEstimated API price: {dollars(spent['cost'])} (subagents not included)")
    return 0


def cmd_blame(args) -> int:
    from .blame import blame
    session = pick(args.session)
    print(f"Running `{args.test}` against past versions of {Path(session['root']).name}…")
    result = blame(session["id"], args.test, args.all, args.timeout,
                   lambda seq, ok: print(f"  {'start' if seq == 0 else f'step {seq}':<9} "
                                         f"{paint('pass', 32) if ok else paint('fail', 31)}", flush=True))
    if result.kind == "passing":
        print("\nThe tests pass on the latest version. Nothing to blame.")
        return 0
    if result.kind == "always_failing":
        print("\nThe tests never passed in this session, so no single step broke them. Last output:\n" + result.output)
        return 1
    with store.connect() as db:
        row = store.step(db, session["id"], result.step)
        paths = [r[0] for r in db.execute("SELECT path FROM files WHERE step_id = ?", (row["id"],))]
    if result.kind == "flaky":
        print(f"\nStep {result.step} looked guilty, but the tests gave different results when run again. They may be flaky.")
        return 1
    print(f"\n{paint(f'Step {result.step} broke the tests', 31)}: {printable(describe(row))[:120]}\n  Changed: {', '.join(paths)}\n")
    print("\n".join(result.output.strip().splitlines()[-12:]))
    print(f"\nSee it:   midnight show {result.step}\nUndo it and everything the agent did after:   midnight rewind {result.step}")
    return 1


def cmd_show(args) -> int:
    session = pick(args.session)
    with store.connect() as db:
        row = store.step(db, session["id"], args.step)
    print(printable(describe(row)))
    diff = Snapshots(Path(session["root"])).diff(row["tree_before"], row["tree_after"])
    for line in diff.splitlines():
        safe = "".join(c if c.isprintable() or c == "\t" else " " for c in line)
        print(paint(safe, 32) if line[:1] == "+" else paint(safe, 31) if line[:1] == "-" else safe)
    return 0


def do_rewind(session, seq: int, yes: bool) -> int:
    from .rewind import rewind
    plan = rewind(session["id"], seq, apply=False)
    for label, paths in (("Restore", plan.restore), ("Delete", plan.remove), ("Keep, because you edited it", plan.keep)):
        for path in paths:
            print(f"  {label}: {printable(path)}")
    if plan.empty:
        print("Nothing to rewind." if not plan.keep else "Nothing was changed.")
        return 0
    if not yes:
        if not sys.stdin.isatty():
            print("Nothing changed yet. Add --yes to do it.")
            return 0
        if input("Go ahead? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing changed.")
            return 0
    rewind(session["id"], seq, apply=True, expect_head=plan.head)
    print("Done. Changed your mind? Run: midnight undo")
    return 0


def cmd_rewind(args) -> int:
    print(f"Going back to just before step {args.step}:")
    return do_rewind(pick(args.session), args.step, args.yes)


def cmd_undo(args) -> int:
    from .rewind import last_rewind
    session = pick(args.session)
    print("Undoing the last rewind:")
    return do_rewind(session, last_rewind(session["id"]), args.yes)


def cmd_forget(args) -> int:
    from .rewind import forget, forget_all
    if bool(args.session) == args.all:
        raise RuntimeError("Specify one session ID or --all.")
    if args.all:
        print(f"Delete ALL sessions, snapshots, test history and error logs in {data_dir()}.")
        if not args.yes and (not sys.stdin.isatty() or input("Type DELETE to confirm: ") != "DELETE"):
            print("Nothing deleted. For unattended deletion use --all --yes.")
            return 1
        forget_all()
    else:
        forget(args.session)
    print("Forgotten.")
    return 0


def cmd_open(args) -> int:
    from .server import serve
    return serve(args.port, not args.no_browser)


def cmd_live(args) -> int:
    import asyncio
    from .live import launch
    asyncio.run(launch(args.port, not args.no_browser))
    return 0


def cmd_demo(args) -> int:
    from .demo import build, preview
    if args.open:
        if args.folder:
            raise RuntimeError("Use demo --open for a temporary shop or demo FOLDER to keep it.")
        return preview()
    args.folder = args.folder or "midnight-demo"
    root = Path(args.folder).resolve()
    if root.exists():
        raise RuntimeError(f"{root} already exists. Pick a new folder name.")
    build(root)
    print(f"Made a small app in {root} with a scripted agent session. Something in it broke the tests.\n\n"
          f"  cd {args.folder}\n  midnight blame --test \"python3 -m unittest -q\"\n  midnight open")
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="midnight", description="Don't let your agents go dark. Find the step where your AI agent broke things, and undo it.")
    top.add_argument("--version", action="version", version=__version__)
    sub = top.add_subparsers(dest="name", required=True, metavar="command")

    def add(name, run, text, session=True):
        command = sub.add_parser(name, help=text, description=text)
        command.set_defaults(run=run)
        if session:
            command.add_argument("-s", "--session", help="session id or its first characters (default: latest here)")
        return command

    for name, run, text in (("install", cmd_install, "start recording Claude Code in this project"),
                            ("uninstall", cmd_uninstall, "stop recording")):
        add(name, run, text, session=False).add_argument("--everywhere", action="store_true", help="for all projects")
    for opened in (add("open", cmd_open, "open the timeline in your browser", session=False),
                   add("live", cmd_live, "start an interactive Claude session in your browser", session=False)):
        opened.add_argument("--port", type=int, default=0)
        opened.add_argument("--no-browser", action="store_true")
    demo = add("demo", cmd_demo, "make a small broken app to try this on", session=False)
    demo.add_argument("folder", nargs="?", help="folder to keep (default: midnight-demo)")
    demo.add_argument("--open", action="store_true", help="open an isolated temporary demo in your browser")
    add("sessions", cmd_sessions, "list recorded sessions", session=False)
    add("log", cmd_log, "print the timeline")
    guilty = add("blame", cmd_blame, "find the step that broke your tests")
    guilty.add_argument("--test", required=True, metavar="COMMAND", help='for example "pytest -q" or "npm test"')
    guilty.add_argument("--all", action="store_true", help="test every step instead of searching")
    guilty.add_argument("--timeout", type=float, default=300, help="seconds per run (default 300)")
    add("show", cmd_show, "show what a step changed").add_argument("step", type=int)
    back = add("rewind", cmd_rewind, "go back to just before a step, keeping your own edits")
    back.add_argument("step", type=int)
    back.add_argument("--yes", action="store_true", help="do not ask first")
    add("undo", cmd_undo, "undo the last rewind").add_argument("--yes", action="store_true", help="do not ask first")
    add("doctor", diagnostics.doctor, "check prerequisites and Claude Code hooks", session=False)
    add("report-bug", diagnostics.report_bug, "print local diagnostics for a bug report", session=False)
    delete = add("forget", cmd_forget, "delete one session or all recorded data", session=False)
    delete.add_argument("session", nargs="?")
    delete.add_argument("--all", action="store_true", help="delete recordings for every project")
    delete.add_argument("--yes", action="store_true", help="skip confirmation for --all")
    return top


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["hook"]:
        return hook()
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except (LookupError, RuntimeError, OSError, sqlite3.Error) as error:
        print(f"midnight: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
