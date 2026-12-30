"""Adds and removes the recording hooks in Claude Code's settings."""
from __future__ import annotations

import json
import os
import shlex
import sys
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
    return settings


def save(path: Path, settings: dict) -> None:
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.with_name(path.name + ".before-midnight").write_bytes(path.read_bytes())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)


def without_ours(settings: dict) -> dict:
    hooks = {}
    for event, groups in settings.get("hooks", {}).items():
        kept = []
        for group in groups:
            rest = [h for h in group.get("hooks", []) if MARK not in str(h.get("command", ""))]
            if rest or not group.get("hooks"):
                kept.append({**group, "hooks": rest})
        if kept:
            hooks[event] = kept
    out = {k: v for k, v in settings.items() if k != "hooks"}
    return {**out, "hooks": hooks} if hooks else out


def install(path: Path) -> None:
    settings = without_ours(load(path))
    hooks = settings.setdefault("hooks", {})
    command = f"{shlex.quote(sys.executable)} {MARK}"
    for event in EVENTS:
        hooks.setdefault(event, []).append({"hooks": [{"type": "command", "command": command, "timeout": 30}]})
    save(path, settings)


def uninstall(path: Path) -> bool:
    settings = load(path)
    cleaned = without_ours(settings)
    if cleaned == settings:
        return False
    save(path, cleaned)
    return True
