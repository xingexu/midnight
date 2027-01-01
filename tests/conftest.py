import itertools

import pytest

from midnight_agents import store
from midnight_agents.recorder import record


class Agent:
    """Plays the part of Claude Code: does something, and fires the same hooks."""

    def __init__(self, root, session="session-1"):
        self.root, self.session, self.ids = root, session, itertools.count(1)

    def fire(self, name, **more):
        record({"hook_event_name": name, "session_id": self.session, "cwd": str(self.root), **more})

    def begin(self, tool, **data):
        key = f"{self.session}-tool-{next(self.ids)}"
        call = {"tool_name": tool, "tool_input": data, "tool_use_id": key}
        self.fire("PreToolUse", **call)
        return call

    def end(self, call, ok=True):
        self.fire(*(("PostToolUse",) if ok else ("PostToolUseFailure",)), **call,
                  **({"tool_response": "done"} if ok else {"error": "exit 1"}))

    def write(self, path, text):
        call = self.begin("Write", file_path=str(self.root / path), content=text)
        self.save(path, text)
        self.end(call)

    def bash(self, command, action, ok=True):
        call = self.begin("Bash", command=command)
        action()
        self.end(call, ok)

    def save(self, path, text):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text)

    def read(self, path):
        return (self.root / path).read_text()

    def steps(self):
        with store.connect() as db:
            return [dict(r) for r in store.steps(db, self.session)]

    def files(self, seq):
        with store.connect() as db:
            row = store.step(db, self.session, seq)
            return {r["path"] for r in db.execute("SELECT path FROM files WHERE step_id = ?", (row["id"],))}


@pytest.fixture(autouse=True)
def private_data(tmp_path, monkeypatch):
    """No test may touch the real ~/.midnight."""
    monkeypatch.setenv("MIDNIGHT_HOME", str(tmp_path / "data"))


@pytest.fixture
def agent(tmp_path):
    root = (tmp_path / "project").resolve()
    root.mkdir()
    (root / "app.py").write_text("one\n")
    made = Agent(root)
    made.fire("SessionStart")
    return made
