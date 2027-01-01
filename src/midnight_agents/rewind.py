"""Undo what the agent did from some step on, and nothing else."""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import store
from .recorder import Recorder
from .snapshots import Entry, Snapshots


@dataclass
class Plan:
    session_id: str
    seq: int
    head: str
    target: str
    restore: list[str] = field(default_factory=list)  # goes back to the earlier version
    remove: list[str] = field(default_factory=list)   # did not exist yet
    keep: list[str] = field(default_factory=list)     # edited by someone else since, so left alone

    @property
    def empty(self) -> bool:
        return not self.restore and not self.remove


def can_clear(folder: Path, root: Path, removing: set[str]) -> bool:
    """Whether a rewind removes every file in this folder, so an earlier file can take its place."""
    if folder.is_symlink() or not folder.is_dir():
        return False

    def unreadable(error):
        raise error
    try:
        for current, folders, files in os.walk(folder, onerror=unreadable):
            here = Path(current)
            if not os.access(here.parent, os.W_OK | os.X_OK):
                return False
            links = [name for name in folders if (here / name).is_symlink()]
            if any(str((here / name).relative_to(root)) not in removing for name in files + links):
                return False
    except OSError:
        return False
    return True


def plan(db, session, seq: int) -> Plan:
    """Work out a rewind to just before step `seq`. Call while holding the lock."""
    recorder = Recorder(db, {"session_id": session["id"]})
    if recorder.running():
        raise RuntimeError("The agent is in the middle of a step. Stop it or wait, then rewind.")
    head = recorder.catch_up()  # Edits made since the last step count as someone else's.
    first = store.step(db, session["id"], seq)
    snaps = recorder.snaps
    touched = {"ours": set(), "outside": set()}
    for row in db.execute(
            "SELECT s.kind, f.path FROM files f JOIN steps s ON s.id = f.step_id WHERE s.session_id = ? AND s.seq >= ?",
            (session["id"], seq)):
        touched["outside" if row["kind"] == "outside" else "ours"].add(row["path"])
    result = Plan(session["id"], seq, head, first["tree_before"])
    then, now = snaps.entries(result.target), snaps.entries(head)
    removing = {p for p in touched["ours"] - touched["outside"]
                if p in now and p not in then and now[p].mode != "160000"}
    for path in sorted(touched["ours"]):
        if then.get(path) == now.get(path):
            continue
        replacing_parent = any(str(parent) in result.remove for parent in Path(path).parents)
        if (path not in now and not replacing_parent and not can_clear(snaps.root / path, snaps.root, removing)
                and (os.path.lexists(snaps.root / path) or snaps.ignored(path))):
            result.keep.append(path)
        elif path in touched["outside"] or "160000" in {e.mode for e in (then.get(path), now.get(path)) if e}:
            result.keep.append(path)
        elif path in then:
            result.restore.append(path)
        else:
            result.remove.append(path)
    return result


def inside(root: Path, path: str) -> Path:
    """The real location of a project file, refusing to follow links out of the project."""
    full = root / path
    parent = full.parent.resolve()
    if ".git" in Path(path).parts or not (parent == root or root in parent.parents):
        raise RuntimeError(f"{path} points outside the project, so nothing was changed.")
    return parent / full.name


def write(snaps: Snapshots, place: Path, entry: Entry) -> None:
    data = snaps.blob(entry.sha)
    place.parent.mkdir(parents=True, exist_ok=True)
    if place.is_dir() and not place.is_symlink():
        # Only empty folders can be left here; rmdir refuses anything else.
        with contextlib.suppress(OSError):
            for current, _, _ in os.walk(place, topdown=False):
                os.rmdir(current)
    if place.is_dir() and not place.is_symlink():
        raise RuntimeError(f"{place} is now a folder, so it could not be restored.")
    handle, tmp = tempfile.mkstemp(dir=place.parent, prefix=".midnight-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        if entry.mode == "120000":
            os.unlink(tmp)
            os.symlink(os.fsdecode(data), tmp)
        elif place.exists() and not place.is_symlink():
            mode = place.stat().st_mode
            os.chmod(tmp, mode | 0o111 if entry.mode == "100755" else mode & ~0o111)
        else:
            os.chmod(tmp, 0o755 if entry.mode == "100755" else 0o644)
        os.replace(tmp, place)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def rewind(session_id: str, seq: int, apply: bool, expect_head: str | None = None) -> Plan:
    """Plan a rewind and, with `apply`, carry it out. The rewind is itself a step, so it can be undone."""
    with store.connect() as db:
        session = store.session(db, session_id)
        root = Path(session["root"])
        if not root.is_dir():
            raise RuntimeError(f"{root} no longer exists.")
        snaps = Snapshots(root)
        with snaps.lock():
            result = plan(db, session, seq)
            db.commit()
            if not apply or result.empty:
                return result
            if expect_head and expect_head != result.head:
                raise RuntimeError("The project changed since the preview. Check the new preview first.")
            then = snaps.entries(result.target)
            places = {p: inside(root, p) for p in result.remove}
            for path in result.restore:  # Check before changing anything.
                if not any(str(parent) in places for parent in Path(path).parents):
                    parent = inside(root, path).parent
                    while parent != root and not os.path.lexists(parent):
                        parent = parent.parent
                    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
                        raise RuntimeError(f"Cannot restore {path}: {parent} is not a writable folder.")
            for place in places.values():
                if not os.access(place.parent, os.W_OK | os.X_OK):
                    raise RuntimeError(f"Cannot remove {place}: its parent is read-only.")
            for path in result.remove:
                places[path].unlink(missing_ok=True)
                parent = places[path].parent
                # Empty ancestor cleanup is optional and may hit a read-only parent.
                with contextlib.suppress(OSError):
                    while parent != root:
                        parent.rmdir()
                        parent = parent.parent
            for path in result.restore:
                places[path] = inside(root, path)
                write(snaps, places[path], then[path])
            wanted = [c for c in snaps.changes(result.head, result.target) if c.path in places]
            after = snaps.compose(result.head, wanted)
            step_id = store.add_step(db, session["id"], "rewind", result.head, after, summary=f"to before step {seq}")
            store.add_files(db, step_id, wanted, snaps.line_counts(result.head, after))
            db.execute("UPDATE sessions SET head_tree = ? WHERE id = ?", (after, session["id"]))
            db.commit()
            return result


def last_rewind(session_id: str) -> int:
    with store.connect() as db:
        row = db.execute("SELECT MAX(seq) FROM steps WHERE session_id = ? AND kind = 'rewind'", (session_id,)).fetchone()
        if row[0] is None:
            raise LookupError("There is no rewind to undo in this session.")
        return row[0]


def disk_use() -> int:
    from .snapshots import data_dir
    return sum(f.stat().st_size for f in data_dir().rglob("*") if f.is_file()) if data_dir().exists() else 0


def forget(session_id: str) -> None:
    """Delete one session, and its project's snapshots once no session needs them."""
    with store.connect() as db:
        session = store.session(db, session_id)
        db.execute("DELETE FROM sessions WHERE id = ?", (session["id"],))
        left = db.execute("SELECT 1 FROM sessions WHERE root = ? LIMIT 1", (session["root"],)).fetchone()
    if not left:
        shutil.rmtree(Snapshots(Path(session["root"])).dir, ignore_errors=True)


def forget_all() -> None:
    """Remove only Midnight data, even when MIDNIGHT_HOME is a shared folder."""
    with store.storage_lock(exclusive=True) as folder:
        snapshots = folder / "snapshots"
        if snapshots.is_symlink():
            raise RuntimeError("Refusing to delete through a linked snapshots directory.")
        if snapshots.is_dir():
            for project in snapshots.iterdir():
                if re.fullmatch("[0-9a-f]{16}", project.name) and (project / "git").is_dir():
                    shutil.rmtree(project)
        for name in ("midnight.db-wal", "midnight.db-shm", "midnight.db-journal", "midnight.db", "errors.log"):
            (folder / name).unlink(missing_ok=True)
