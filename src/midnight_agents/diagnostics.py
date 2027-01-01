"""Read-only setup checks and local support reports."""
from __future__ import annotations

import json
import platform
import re
import shutil
import sys
from pathlib import Path

from . import __version__, install
from .snapshots import data_dir, find_root


def hook_check(root: Path) -> tuple[bool, str]:
    shared = root / ".claude" / "settings.json"
    try:
        if install.load(shared).get("disableAllHooks"):
            return False, f"Hooks disabled by {shared}. Ask the project owner to enable hooks."
    except (OSError, RuntimeError):
        return False, f"Repair the JSON and hooks in {shared}"
    installed = []
    for everywhere in (False, True):
        path = install.settings_path(everywhere, root)
        flag = " --everywhere" if everywhere else ""
        try:
            settings = install.load(path)
        except (OSError, RuntimeError):
            return False, f"Repair the JSON and hooks in {path}, then run midnight install{flag}"
        if settings.get("disableAllHooks"):
            return False, f"Hooks disabled in {path}. Remove disableAllHooks to enable recording."
        events = settings.get("hooks", {})
        ours = [(event, group, hook) for event, groups in events.items()
                for group in groups for hook in group["hooks"]
                if install.is_ours(hook)]
        if not ours:
            continue
        valid = {event for event, group, hook in ours
                 if hook.get("type") == "command" and hook.get("command") == install.hook_command()
                 and hook.get("timeout") == 4 and group.get("matcher", "") in ("", "*") and not hook.get("async")}
        if valid != set(install.EVENTS) or len(ours) != len(valid):
            return False, f"Stale or partial hooks in {path}. Run midnight install{flag}"
        installed.append(path)
    if len(installed) > 1:
        return False, "Duplicate local and global hooks. Run midnight uninstall to keep global recording."
    if not installed:
        return False, "Run midnight install in your project, then restart Claude Code"
    return True, f"Configured in {installed[0]}"


def checks():
    yield "Python", sys.version_info >= (3, 10), "Install Python 3.10+ and reinstall Midnight with pipx"
    yield "Git", bool(shutil.which("git")), "Install Git from https://git-scm.com/downloads and add git to PATH"
    yield "Claude Code", bool(shutil.which("claude")), "Install https://code.claude.com/docs/en/setup and add claude to PATH"
    yield "Hooks", *hook_check(find_root(Path.cwd()))


def doctor(args) -> int:
    failed = False
    for label, ok, detail in checks():
        message = detail if not ok or label == "Hooks" else "found"
        print(f"{'OK' if ok else 'FIX'}  {label}: {message}")
        failed |= not ok
    return int(failed)


def report_bug(args) -> int:
    # Only export known event types. Old logs may contain arbitrary tracebacks.
    events = []
    path = data_dir() / "errors.log"
    if path.is_file() and not path.is_symlink():
        with path.open("rb") as log:
            log.seek(max(0, path.stat().st_size - 32768))
            for line in log.read().decode(errors="replace").splitlines():
                if re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d (timeout|database|snapshot|input|internal)", line):
                    events.append(line)
    print(json.dumps({
        "midnight": __version__, "os": platform.system(), "release": platform.release(),
        "python": platform.python_version(), "checks": {name: ok for name, ok, _ in checks()},
        "recent_hook_errors": events[-10:],
    }, indent=2))
    return 0
