"""Find the step that broke the tests, by running them against past snapshots.

Tests run in a temporary copy, never in the project. A result is remembered per
snapshot and command, so asking again is instant.
"""
from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import store
from .snapshots import Snapshots

# Installed packages are not in snapshots, so the copy borrows the project's own.
BORROWED = ("node_modules", ".venv", "venv")
CANNOT_RUN = (125, 126, 127)  # 125 is git bisect's "skip"; the others mean the command did not start.


class CannotRun(RuntimeError):
    pass


@dataclass
class Verdict:
    kind: str  # broke, passing, always_failing, flaky
    step: int | None = None
    output: str = ""
    results: dict[int, bool] = field(default_factory=dict)  # step -> passed
    runs: int = 0


def run_tests(snaps: Snapshots, tree: str, command: str, timeout: float) -> tuple[bool, float, str]:
    with tempfile.TemporaryDirectory(prefix="midnight-") as tmp:
        folder = Path(tmp).resolve() / snaps.root.name
        folder.mkdir()
        snaps.export(tree, folder)
        for current, folders, _ in os.walk(snaps.root):
            here = Path(current)
            for name in [n for n in folders if n in BORROWED]:
                copy = folder / here.relative_to(snaps.root) / name
                if copy.parent.is_dir() and not copy.exists():
                    copy.symlink_to(here / name)
            folders[:] = [n for n in folders if n not in BORROWED and not n.startswith(".")]
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(PYTHONDONTWRITEBYTECODE="1", CI="1")
        # Editable installs in the borrowed venv point back at today's checkout.
        # Put historical src-layout imports ahead of that checkout.
        if (folder / "pyproject.toml").is_file() and (folder / "src").is_dir():
            paths = [str(folder / "src")]
            if env.get("PYTHONPATH"):
                paths.append(env["PYTHONPATH"])
            env["PYTHONPATH"] = os.pathsep.join(paths)
        began = time.monotonic()
        process = subprocess.Popen(command, shell=True, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            out, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise CannotRun(f"The tests took longer than {timeout:g} seconds.") from None
        text = out.decode(errors="replace").replace(str(folder), ".")
        if process.returncode in CANNOT_RUN:
            raise CannotRun(f"The test command could not run:\n{text[-1500:].strip()}")
        return process.returncode == 0, time.monotonic() - began, text[-4000:]


def blame(session_id: str, command: str, every: bool = False, timeout: float = 300,
          progress: Callable[[int, bool], None] = lambda step, passed: None) -> Verdict:
    with store.connect() as db:
        session = store.session(db, session_id)
        rows = store.steps(db, session["id"])
        cache = {r["tree"]: (bool(r["passed"]), r["output"]) for r in db.execute(
            "SELECT * FROM test_runs WHERE session_id = ? AND command = ?", (session["id"], command))}
    snaps = Snapshots(Path(session["root"]))
    # Only steps that changed something can change the result. Step 0 is how things started.
    points = [(0, session["start_tree"])]
    for row in rows:
        if row["state"] != "running" and row["tree_after"] != points[-1][1]:
            points.append((row["seq"], row["tree_after"]))
    verdict = Verdict("passing")

    def fresh(at: int) -> bool:
        seq, tree = points[at]
        passed, seconds, output = run_tests(snaps, tree, command, timeout)
        verdict.runs += 1
        cache[tree] = passed, output
        with store.connect() as db:
            db.execute("INSERT OR REPLACE INTO test_runs VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (session["id"], tree, command, passed, seconds, store.clean(output), time.time()))
        return passed

    def passes(at: int) -> bool:
        seq, tree = points[at]
        if seq not in verdict.results:
            verdict.results[seq] = cache[tree][0] if tree in cache else fresh(at)
            progress(seq, verdict.results[seq])
        return verdict.results[seq]

    last = len(points) - 1
    if every:
        for at in range(len(points)):
            passes(at)
    if passes(last):
        return verdict
    if every or not passes(0):
        # The latest passing point; the step after it is where things went wrong.
        good = next((at for at in range(last, -1, -1) if passes(at)), None)
        if good is None:
            verdict.kind, verdict.output = "always_failing", cache[points[last][1]][1]
            return verdict
        bad = good + 1
    else:
        # A multi-file rename may briefly fail and then recover. Probe the last
        # successful run of this exact command before assuming one transition.
        good = 0
        checkpoint = next((row["tree_after"] for row in reversed(rows)
                           if row["tool"] == "Bash" and row["state"] == "ok"
                           and row["summary"] == command and row["tree_after"] != points[last][1]), None)
        if checkpoint:
            probe = max((i for i, (_, tree) in enumerate(points) if tree == checkpoint), default=0)
            # An unavailable optional checkpoint must not block the normal search.
            with contextlib.suppress(CannotRun):
                if passes(probe):
                    good = probe
        bad = last
        while bad - good > 1:
            middle = (good + bad) // 2
            good, bad = (middle, bad) if passes(middle) else (good, middle)
    # Run both sides again, so a flaky test does not get a step blamed.
    steady = fresh(good) and not fresh(bad)
    verdict.kind, verdict.step = "broke" if steady else "flaky", points[bad][0]
    verdict.output = cache[points[bad][1]][1]
    return verdict
