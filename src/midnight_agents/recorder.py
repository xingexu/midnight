"""Turns Claude Code hook events into timeline steps.

Every change is credited to someone. Between two looks at the project, a changed
file belongs to the step that just ran, to a step still running, or to neither,
in which case it is recorded as an outside edit: usually yours.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import store
from .snapshots import Change, Snapshots, find_root, is_too_broad

READ_ONLY = {"Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch", "TodoWrite", "TodoRead", "ToolSearch",
             "AskUserQuestion", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet", "TaskOutput"}
EDITORS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def summarize(tool: str, data: dict, root: Path) -> str:
    for key in ("file_path", "notebook_path", "path"):
        if data.get(key):
            return relative(data[key], root) or str(data[key])
    for key in ("command", "description", "pattern", "query", "url", "prompt"):
        if data.get(key):
            return " ".join(str(data[key]).split())
    return ""


def relative(path: str, root: Path) -> str | None:
    """Path inside the project, with symlinked parents resolved."""
    full = Path(path) if os.path.isabs(path) else root / path
    try:
        place = full.resolve() if full.name == ".." else full.parent.resolve() / full.name
        return str(place.relative_to(root))
    except (ValueError, OSError):
        return None


def target(step, root: Path) -> str | None:
    """The one file an editing tool may change; None means anything."""
    return step["summary"] if step["tool"] in EDITORS else None


def split(changes: list[Change], step, running, root: Path):
    """Which changes belong to `step`, which to nobody, leaving the rest for steps still running."""
    claimed = {target(r, root) for r in running if r["tool"] in EDITORS}
    anything = any(r["tool"] not in EDITORS for r in running)
    mine, outside = [], []
    for change in changes:
        if step is not None and target(step, root) == change.path:
            mine.append(change)
        elif change.path in claimed:
            continue
        elif step is not None and step["tool"] not in EDITORS:
            mine.append(change)
        elif not anything:
            outside.append(change)
    return mine, outside


class Recorder:
    def __init__(self, db, event: dict):
        self.db, self.event, self.id = db, event, event["session_id"]
        row = db.execute("SELECT root FROM sessions WHERE id = ?", (self.id,)).fetchone()
        self.root = Path(row["root"]) if row else find_root(event.get("cwd") or os.getcwd())
        self.snaps = Snapshots(self.root)

    @property
    def head(self) -> str:
        return self.db.execute("SELECT head_tree FROM sessions WHERE id = ?", (self.id,)).fetchone()[0]

    def set_head(self, tree: str) -> None:
        self.db.execute("UPDATE sessions SET head_tree = ? WHERE id = ?", (tree, self.id))

    def running(self, but: int | None = None):
        return self.db.execute(
            "SELECT * FROM steps WHERE session_id = ? AND state = 'running' AND id IS NOT ?", (self.id, but)).fetchall()

    def open_session(self) -> None:
        row = self.db.execute("SELECT 1 FROM sessions WHERE id = ?", (self.id,)).fetchone()
        if row:
            self.db.execute("UPDATE sessions SET ended_at = NULL, transcript = COALESCE(?, transcript) WHERE id = ?",
                            (self.event.get("transcript_path"), self.id))
            return
        tree = self.snaps.take()
        self.db.execute("INSERT INTO sessions VALUES (?, ?, ?, NULL, ?, NULL, ?, ?)",
                        (self.id, str(self.root), self.event.get("transcript_path"), time.time(), tree, tree))

    def note_outside(self, outside: list[Change], now: str) -> None:
        if not outside:
            return
        before = self.head
        after = self.snaps.compose(before, outside)
        names = ", ".join(c.path for c in outside[:3]) + (f" and {len(outside) - 3} more" if len(outside) > 3 else "")
        step_id = store.add_step(self.db, self.id, "outside", before, after, summary=names)
        store.add_files(self.db, step_id, outside, self.snaps.line_counts(before, after))
        self.set_head(after)

    def catch_up(self) -> str:
        """Record edits nobody has claimed, and return the current head."""
        now = self.snaps.take()
        _, outside = split(self.snaps.changes(self.head, now), None, self.running(), self.root)
        self.note_outside(outside, now)
        return self.head

    # -- events -----------------------------------------------------------
    def session_start(self) -> None:
        self.catch_up()

    def user_prompt_submit(self) -> None:
        self.stop_running()
        head = self.catch_up()
        prompt = str(self.event.get("prompt") or "")
        title = " ".join(prompt.split())
        store.add_step(self.db, self.id, "prompt", head, head, summary=title, input=prompt)
        self.db.execute("UPDATE sessions SET title = COALESCE(title, ?) WHERE id = ?",
                        (store.clean(title)[:120] or None, self.id))

    def pre_tool_use(self) -> None:
        tool, data = self.event["tool_name"], self.event.get("tool_input") or {}
        head = self.head if tool in READ_ONLY else self.catch_up()
        summary = summarize(tool, data, self.root)
        if data.get("file_path") or data.get("notebook_path") or data.get("path"):
            path = relative(summary, self.root)
            if path is None or self.snaps.ignored(path):
                summary, data = "[excluded file]", {}
        store.add_step(self.db, self.id, "tool", head, head, tool=tool, tool_use_id=self.event.get("tool_use_id"),
                       agent_id=self.event.get("agent_id"), summary=summary, input=data,
                       state="running")

    def post_tool_use(self, state: str = "ok") -> None:
        find = "SELECT * FROM steps WHERE session_id = ? AND tool_use_id = ?"
        key = (self.id, self.event.get("tool_use_id"))
        step = self.db.execute(find, key).fetchone()
        if step is None:  # Recording started part-way through this step.
            self.pre_tool_use()
            step = self.db.execute(find, key).fetchone()
        before = after = self.head
        if step["tool"] not in READ_ONLY:
            now = self.snaps.take()
            mine, outside = split(self.snaps.changes(self.head, now), step, self.running(step["id"]), self.root)
            self.note_outside(outside, now)
            before = self.head
            after = self.snaps.compose(before, mine)
            store.add_files(self.db, step["id"], mine, self.snaps.line_counts(before, after))
            self.set_head(after)
        output = self.event.get("tool_response") if state == "ok" else self.event.get("error")
        if step["summary"] == "[excluded file]":
            output = "[excluded file]"
        # Steps are ordered by when they finished, because that is when their changes landed.
        self.db.execute(
            f"""UPDATE steps SET state = ?, output = ?, ended_at = ?, tree_before = ?, tree_after = ?,
                 seq = {store.NEXT} WHERE id = ?""",
            (state, store.clean(output if output is not None else ""), time.time(), before, after, self.id, step["id"]))

    def post_tool_use_failure(self) -> None:
        self.post_tool_use("failed")

    def stop_running(self) -> None:
        """A step with no result was refused or interrupted."""
        for step in self.running():
            now = self.snaps.take()
            others = self.running(step["id"])
            mine, _ = split(self.snaps.changes(self.head, now), step, others, self.root)
            before = self.head
            after = self.snaps.compose(before, mine)
            store.add_files(self.db, step["id"], mine, self.snaps.line_counts(before, after))
            self.set_head(after)
            self.db.execute("UPDATE steps SET state = 'stopped', ended_at = ?, tree_before = ?, tree_after = ?, "
                            f"seq = {store.NEXT} WHERE id = ?",
                            (time.time(), before, after, self.id, step["id"]))

    def stop(self) -> None:
        self.catch_up()

    def session_end(self) -> None:
        self.stop_running()
        self.catch_up()
        self.db.execute("UPDATE sessions SET ended_at = ? WHERE id = ?", (time.time(), self.id))


EVENTS = {
    "SessionStart": Recorder.session_start,
    "UserPromptSubmit": Recorder.user_prompt_submit,
    "PreToolUse": Recorder.pre_tool_use,
    "PostToolUse": Recorder.post_tool_use,
    "PostToolUseFailure": Recorder.post_tool_use_failure,
    "Stop": Recorder.stop,
    "SessionEnd": Recorder.session_end,
}


def redirect(recorder: Recorder) -> dict | None:
    event = recorder.event
    name = event["hook_event_name"]
    if event.get("agent_id") or name == "SessionStart":
        return None
    db = recorder.db
    row = db.execute("SELECT message FROM redirects WHERE session_id = ? AND status = 'queued'",
                     (recorder.id,)).fetchone()
    if not row:
        return None

    # Consume once under the same transaction as the hook, including parallel tool calls.
    status = "expired" if name == "SessionEnd" else "sent"
    db.execute("UPDATE redirects SET status = ?, updated_at = ? WHERE session_id = ?",
               (status, time.time(), recorder.id))
    message = "New direction from the user via Midnight: " + row["message"]
    if name == "SessionEnd":
        return None
    if name == "Stop":
        return {"decision": "block", "reason": message}
    if name == "PreToolUse":
        store.deny_tool(db, recorder.id, event.get("tool_use_id"), message)
        return {"hookSpecificOutput": {"hookEventName": name, "permissionDecision": "deny",
                                       "permissionDecisionReason": message}}
    return {"hookSpecificOutput": {"hookEventName": name, "additionalContext": message}}


def record(event: dict) -> dict | None:
    handler = EVENTS.get(event.get("hook_event_name", ""))
    if handler is None or not event.get("session_id"):
        return
    root = find_root(event.get("cwd") or os.getcwd())
    with store.connect(timeout=.5) as db:
        known = db.execute("SELECT root FROM sessions WHERE id = ?", (event["session_id"],)).fetchone()
        root = Path(known["root"]) if known else root
        if is_too_broad(root):
            return
        with Snapshots(root).lock():
            recorder = Recorder(db, event)
            recorder.open_session()
            handler(recorder)
            response = redirect(recorder)
            db.commit()  # Before the lock goes, or the next hook sees an old head.
            return response
