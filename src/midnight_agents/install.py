"""Adds and removes the recording hooks in Claude Code's settings."""
from __future__ import annotations

import json
import os
import shlex
import sys
import tempfile
from pathlib import Path

from .recorder import EVENTS

MARK = "-m midnight_agents hook"


def settings_path(everywhere: bool, root: Path) -> Path:
    if everywhere:
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
    return root / ".claude" / "settings.local.json"


def load(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        settings = json.loads(path.read_text() or "{}")
    except ValueError as error:
        raise RuntimeError(f"{path} is not valid JSON, so it was left alone: {error}") from None
    if not isinstance(settings, dict) or not isinstance(settings.get("hooks", {}), dict):
        raise RuntimeError(f"{path} has an unexpected shape, so it was left alone.")
    for groups in settings.get("hooks", {}).values():
        if not isinstance(groups, list):
            raise RuntimeError(f"Invalid hooks in {path}. Expected a list of groups.")
        for group in groups:
            if (not isinstance(group, dict) or not isinstance(group.get("hooks"), list)
                    or not all(isinstance(hook, dict) for hook in group["hooks"])):
                raise RuntimeError(f"Invalid hook group in {path}. Check its hooks list.")
    return settings


def save(path: Path, settings: dict) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise RuntimeError(f"Refusing to overwrite linked settings at {path}.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False, mode="w", encoding="utf-8") as out:
        tmp = Path(out.name)
        try:
            json.dump(settings, out, indent=2, ensure_ascii=False)
            out.write("\n")
            out.flush()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def hook_command() -> str:
    # A removed virtual environment must not make Claude Code fail.
    return f"{shlex.quote(sys.executable)} {MARK} 2>/dev/null || true"


def is_ours(hook: dict) -> bool:
    command = hook.get("command")
    if not isinstance(command, str) or hook.get("type") != "command":
        return False
    try:
        parts = shlex.split(command)
    except ValueError:
        return False
    return parts[1:] in (MARK.split(), shlex.split(MARK + " 2>/dev/null || true"))


def without_ours(settings: dict) -> dict:
    hooks = {}
    for event, groups in settings.get("hooks", {}).items():
        kept = []
        for group in groups:
            rest = [h for h in group.get("hooks", []) if not is_ours(h)]
            if rest or not group.get("hooks"):
                kept.append({**group, "hooks": rest})
        if kept:
            hooks[event] = kept
    out = {k: v for k, v in settings.items() if k != "hooks"}
    return {**out, "hooks": hooks} if hooks else out


def install(path: Path) -> None:
    original = load(path)
    settings = without_ours(original)
    hooks = settings.setdefault("hooks", {})
    command = hook_command()
    for event in EVENTS:
        hooks.setdefault(event, []).append({"hooks": [{"type": "command", "command": command, "timeout": 4}]})
    if settings != original:
        save(path, settings)


def uninstall(path: Path) -> bool:
    settings = load(path)
    cleaned = without_ours(settings)
    if cleaned == settings:
        return False
    save(path, cleaned)
    return True
