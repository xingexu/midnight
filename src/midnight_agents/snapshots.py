"""Snapshots of a project, kept in a separate git object store.

The user's own .git is never read from or written to. Each snapshot is a git
tree, so unchanged files cost nothing and any two moments can be diffed.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_BYTES = 20 * 1024 * 1024
BATCH = 1000  # files staged before progress is saved

# Never copied, even when the project forgets to ignore them.
EXCLUDES = [
    ".git", "node_modules/", ".venv/", "venv/", "__pycache__/", ".pytest_cache/",
    ".mypy_cache/", ".ruff_cache/", ".next/", ".turbo/", "target/", ".DS_Store",
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "id_rsa*",
    "id_ed25519*", "credentials.json", ".claude/settings.local.json*",
]


class SnapshotError(RuntimeError):
    pass


@dataclass(frozen=True)
class Change:
    path: str
    status: str  # A, M, D or T
    old_mode: str
    new_mode: str
    old_sha: str
    new_sha: str


@dataclass(frozen=True)
class Entry:
    mode: str
    sha: str


def data_dir() -> Path:
    return Path(os.environ.get("MIDNIGHT_HOME") or Path.home() / ".midnight")


def find_root(cwd: str | os.PathLike) -> Path:
    """The enclosing demo or Git project, or the folder itself."""
    here = Path(cwd).resolve()
    for folder in (here, *here.parents):
        if (folder / ".git").exists() or (folder / ".midnight-demo").is_file():
            return folder
    return here


def is_too_broad(root: Path) -> bool:
    """Refuse to snapshot a home folder or a disk root."""
    home = Path.home().resolve()
    return root == home or root in home.parents


class Snapshots:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        key = hashlib.sha256(str(self.root).encode()).hexdigest()[:16]
        self.dir = data_dir() / "snapshots" / key
        self.git_dir = self.dir / "git"

    # -- plumbing ---------------------------------------------------------
    def _env(self, index: str | None = None, work_tree: Path | None = None) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            GIT_DIR=str(self.git_dir),
            GIT_WORK_TREE=str(work_tree or self.root),
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_TERMINAL_PROMPT="0",
        )
        if index:
            env["GIT_INDEX_FILE"] = index
        return env

    def git(self, *args: str, data: bytes | None = None, index: str | None = None,
            work_tree: Path | None = None, ok: tuple[int, ...] = (0,)) -> bytes:
        done = subprocess.run(
            ["git", *args], cwd=work_tree or self.root, input=data,
            env=self._env(index, work_tree), capture_output=True,
        )
        if done.returncode not in ok:
            raise SnapshotError(f"git {args[0]}: {done.stderr.decode(errors='replace').strip()}")
        return done.stdout

    @contextlib.contextmanager
    def lock(self):
        """Hooks for parallel tool calls run at the same time; take turns."""
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(self.dir / "lock", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def ensure(self) -> None:
        if (self.git_dir / "ready").exists():
            return
        self.git_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.git("init", "-q")
        for key, value in {
            "gc.auto": "0", "core.autocrlf": "false", "core.hooksPath": os.devnull,
            "core.fsmonitor": "false", "core.quotePath": "false",
        }.items():
            self.git("config", key, value)
        info = self.git_dir / "info"
        info.mkdir(exist_ok=True)
        # Store exact bytes: no line-ending changes and no project-defined filters.
        (info / "attributes").write_text("* -text -filter -ident -working-tree-encoding\n")
        (self.git_dir / "ready").write_text("1\n")

    def exclusions(self) -> Path:
        """Refresh rules for existing projects as well as new installs."""
        ignore = self.root / ".midnightignore"
        if ignore.is_symlink() or (ignore.exists() and not ignore.is_file()):
            raise SnapshotError(".midnightignore must be a regular file")
        try:
            lines = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
        except UnicodeDecodeError:
            raise SnapshotError("Save .midnightignore as UTF-8 before recording") from None
        # Project rules may add exclusions, never opt private files back in.
        rules = [line for line in lines if not line.startswith("!")]
        home = data_dir().resolve()
        if home == self.root:
            raise SnapshotError("Keep Midnight data separate from the project root")
        if self.root in home.parents:
            rules.append("/" + home.relative_to(self.root).as_posix() + "/")
        exclude = self.git_dir / "info" / "exclude"
        content = "\n".join(EXCLUDES + rules) + "\n"
        if not exclude.exists() or exclude.read_text() != content:
            exclude.write_text(content)
        return exclude

    def ignored(self, path: str) -> bool:
        self.exclusions()
        args = ("check-ignore", "--no-index", "-z", "--stdin")
        name = os.fsencode(path) + b"\0"
        if self.git(*args, data=name, ok=(0, 1)):
            return True
        # A repository's !pattern can override info/exclude. Check Midnight's
        # own rules independently, including for writes to a yet-absent file.
        with tempfile.TemporaryDirectory(dir=self.dir) as empty:
            return bool(self.git(*args, data=name, work_tree=Path(empty), ok=(0, 1)))

    def take(self) -> str:
        """Refresh changed paths and evict files that are newly excluded."""
        self.ensure()
        exclude = self.exclusions()
        with tempfile.TemporaryDirectory(dir=self.dir) as tmp:
            index = os.path.join(tmp, "index")
            # Interrupted Git writes leave only a disposable index.
            cached = self.git_dir / "index"
            if cached.exists():
                shutil.copyfile(cached, index)
            options = ["-z", "--exclude-standard"]
            options.extend("--exclude=" + rule for rule in exclude.read_text().splitlines()
                           if rule and not rule.startswith("#"))
            ignored = self.git("ls-files", "--cached", "--ignored", *options, index=index)
            changed = self.git("ls-files", "--modified", "--others", *options, index=index)
            removed = set(ignored.split(b"\0")) - {b""}
            eligible = set()
            root = os.fsencode(self.root)
            linked_parents = {}
            for raw in set(changed.split(b"\0")) - removed:
                if not raw or raw.endswith(b"/"):
                    continue
                parent = os.path.dirname(raw)
                if parent and parent not in linked_parents:
                    folder = os.path.join(root, parent)
                    linked_parents[parent] = os.path.realpath(folder) != folder
                if linked_parents.get(parent):
                    removed.add(raw)
                    continue
                try:
                    info = os.lstat(os.path.join(root, raw))
                except (FileNotFoundError, NotADirectoryError):
                    removed.add(raw)
                    continue
                # Git gives up on the whole batch if it cannot read one file.
                readable = stat.S_ISLNK(info.st_mode) or (
                    stat.S_ISREG(info.st_mode) and os.access(os.path.join(root, raw), os.R_OK))
                if readable and info.st_size <= MAX_FILE_BYTES:
                    eligible.add(raw)
                else:
                    removed.add(raw)
            if removed:
                self.git("update-index", "--force-remove", "-z", "--stdin", index=index,
                         data=b"\0".join(removed) + b"\0")
            paths = sorted(eligible)
            for start in range(0, len(paths), BATCH):
                # --remove: a file may vanish between the check above and here.
                self.git("update-index", "--add", "--remove", "-z", "--stdin", index=index,
                         data=b"\0".join(paths[start:start + BATCH]) + b"\0")
                if start + BATCH < len(paths):
                    # A hook can run out of time on a large project. The next one carries on from here.
                    saved = os.path.join(tmp, "saved")
                    shutil.copyfile(index, saved)
                    os.replace(saved, cached)
            tree = self.git("write-tree", index=index).decode().strip()
            if os.path.exists(index):
                os.replace(index, cached)
            return tree

    def changes(self, before: str, after: str) -> list[Change]:
        if before == after:
            return []
        parts = self.git("diff-tree", "-r", "-z", "--no-renames", before, after).split(b"\0")
        found = []
        for meta, path in zip(parts[::2], parts[1::2]):
            old_mode, new_mode, old_sha, new_sha, status = meta.decode().lstrip(":").split()
            found.append(Change(os.fsdecode(path), status, old_mode, new_mode, old_sha, new_sha))
        return found

    def line_counts(self, before: str, after: str) -> dict[str, tuple[int, int]]:
        if before == after:
            return {}
        counts = {}
        out = self.git("diff-tree", "-r", "-z", "--no-renames", "--numstat", before, after)
        for line in out.split(b"\0"):
            if line:
                added, removed, path = line.split(b"\t", 2)
                counts[os.fsdecode(path)] = tuple(0 if n == b"-" else int(n) for n in (added, removed))
        return counts

    def compose(self, base: str, changes: list[Change]) -> str:
        """`base` with only these changes applied."""
        if not changes:
            return base
        with tempfile.TemporaryDirectory(dir=self.dir) as tmp:
            index = os.path.join(tmp, "index")
            self.git("read-tree", base, index=index)
            lines = [b"0 " + b"0" * 40 + b"\t" + os.fsencode(c.path) for c in changes if c.status == "D"]
            lines += [f"{c.new_mode} {c.new_sha}\t".encode() + os.fsencode(c.path)
                      for c in changes if c.status != "D"]
            self.git("update-index", "-z", "--index-info", data=b"\0".join(lines) + b"\0", index=index)
            return self.git("write-tree", index=index).decode().strip()

    def entries(self, tree: str) -> dict[str, Entry]:
        found = {}
        for line in self.git("ls-tree", "-r", "-z", "--full-tree", tree).split(b"\0"):
            if line:
                meta, path = line.split(b"\t", 1)
                mode, _, sha = meta.decode().split()
                found[os.fsdecode(path)] = Entry(mode, sha)
        return found

    def blob(self, sha: str) -> bytes:
        return self.git("cat-file", "blob", sha)

    def diff(self, before: str, after: str, path: str | None = None) -> str:
        args = ["diff-tree", "-r", "-p", "--no-renames", "--no-ext-diff", "--no-textconv", before, after]
        if path:
            # A literal path still matches descendants after a file/folder swap.
            args += ["--", f":(literal){path}", f":(exclude,literal){path}/"]
        return self.git(*args).decode(errors="replace")

    def export(self, tree: str, folder: Path) -> None:
        """Write a snapshot into another folder."""
        with tempfile.TemporaryDirectory(dir=self.dir) as tmp:
            index = os.path.join(tmp, "index")
            self.git("read-tree", tree, index=index, work_tree=folder)
            self.git("checkout-index", "-a", "-f", index=index, work_tree=folder)
