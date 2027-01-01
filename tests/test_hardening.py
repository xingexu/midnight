import os

import pytest

from midnight_agents import cli, store
from midnight_agents.blame import blame
from midnight_agents.recorder import relative
from midnight_agents.rewind import last_rewind, rewind
from midnight_agents.snapshots import Snapshots


def swap_for_folder(agent, *names):
    (agent.root / "app.py").unlink()
    (agent.root / "app.py").mkdir()
    for name in names:
        agent.save(f"app.py/{name}", "new\n")


@pytest.mark.parametrize("names", [(), ("a.txt", "deep/b.txt")])
def test_a_file_swapped_for_a_folder_comes_back(agent, names):
    agent.bash("swap", lambda: swap_for_folder(agent, *names))
    assert rewind(agent.session, 1, apply=True).restore == ["app.py"]
    assert agent.read("app.py") == "one\n"
    if names:
        rewind(agent.session, last_rewind(agent.session), apply=True)
        assert agent.read("app.py/deep/b.txt") == "new\n"


@pytest.mark.parametrize("mine", ["app.py/mine.txt", "app.py/.env"])
def test_a_folder_holding_your_files_is_not_replaced(agent, mine):
    agent.bash("swap", lambda: swap_for_folder(agent, "a.txt"))
    agent.save(mine, "mine\n")
    assert "app.py" in rewind(agent.session, 1, apply=True).keep
    assert agent.read(mine) == "mine\n"


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_an_unreadable_file_does_not_block_recording(agent):
    agent.save("output.dat", "x")
    agent.save("locked/inner", "x")
    (agent.root / "output.dat").chmod(0)
    (agent.root / "locked").chmod(0)
    try:
        agent.write("app.py", "two\n")
        assert agent.files(agent.steps()[-1]["seq"]) == {"app.py"}
    finally:
        (agent.root / "locked").chmod(0o755)


def test_a_file_that_vanishes_during_a_snapshot_does_not_block_recording(agent, monkeypatch):
    agent.save("temp", "x")
    agent.save("app.py", "two\n")
    original = Snapshots.git

    def git(self, *args, **more):
        if args[:2] == ("update-index", "--add"):
            (agent.root / "temp").unlink(missing_ok=True)
        return original(self, *args, **more)
    monkeypatch.setattr(Snapshots, "git", git)
    snaps = Snapshots(agent.root)
    files = snaps.entries(snaps.take())
    assert set(files) == {"app.py"} and snaps.blob(files["app.py"].sha) == b"two\n"


@pytest.mark.parametrize("path", ["..", "sub/../..", "../..", ".", "sub/.."])
def test_folder_searches_are_recorded(agent, path):
    (agent.root / "sub").mkdir()
    call = agent.begin("Grep", pattern="x", path=path)
    agent.end(call)
    step = agent.steps()[-1]
    inside = path in (".", "sub/..")
    assert step["state"] == "ok" and (step["summary"] == "[excluded file]") != inside
    assert (relative(path, agent.root) is not None) == inside


def test_results_from_an_older_test_runner_are_dropped(agent):
    agent.write("app.py", "two\n")
    assert blame(agent.session, "grep -q one app.py").step == 1
    with store.connect() as db:
        db.execute("UPDATE test_runs SET passed = 0")
        db.execute("PRAGMA user_version = 0")
    assert blame(agent.session, "grep -q one app.py").kind == "broke"
    assert blame(agent.session, "grep -q one app.py").step == 1


def test_an_interrupted_first_snapshot_resumes(agent, monkeypatch):
    """A large project must finish its first snapshot across several short-lived hooks."""
    monkeypatch.setattr("midnight_agents.snapshots.BATCH", 10)
    for number in range(35):
        agent.save(f"many/{number}", str(number))
    original, staged = Snapshots.git, []

    def git(self, *args, **more):
        if args[:2] == ("update-index", "--add"):
            if len(staged) % 3 == 2:
                staged.append(0)
                raise TimeoutError
            staged.append(more["data"].count(b"\0"))
        return original(self, *args, **more)
    monkeypatch.setattr(Snapshots, "git", git)
    snaps = Snapshots(agent.root)
    with pytest.raises(TimeoutError):
        snaps.take()
    assert len(snaps.entries(snaps.take())) == 36
    assert sum(staged) == 35


def test_install_takes_the_first_snapshot(tmp_path, monkeypatch, capsys):
    root = tmp_path / "project"
    root.mkdir()
    (root / "a.py").write_text("a\n")
    monkeypatch.chdir(root)
    assert cli.main(["install"]) == 0
    assert (Snapshots(root).git_dir / "index").exists()
    (root / ".midnightignore").mkdir()  # A snapshot problem must not undo the install.
    assert cli.main(["install"]) == 0
    assert "Recording is on" in capsys.readouterr().out


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses directory permissions")
@pytest.mark.parametrize("personal", [True, False])
def test_read_only_parent_preserved_during_unrelated_rewind(agent, personal):
    agent.write("new.txt", "keep until rewind succeeds")
    agent.bash("swap", lambda: swap_for_folder(agent))
    folder = agent.root / "app.py"
    (folder / "empty").mkdir()
    if personal:
        agent.save("app.py/empty/notes.txt", "mine")
    folder.chmod(0o555)
    try:
        assert "app.py" in rewind(agent.session, 1, apply=True).keep
        assert not (agent.root / "new.txt").exists()
        if personal:
            assert agent.read("app.py/empty/notes.txt") == "mine"
        rewind(agent.session, last_rewind(agent.session), apply=True)
        assert (agent.root / "new.txt").exists()
    finally:
        folder.chmod(0o755)


def test_install_reports_invalid_ignore_encoding(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".midnightignore").write_bytes(b"private/\xff")
    assert cli.main(["install"]) == 0
    assert "Save .midnightignore as UTF-8" in capsys.readouterr().err


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses directory permissions")
def test_unwritable_restore_stops_rewind_before_unrelated_delete(agent):
    agent.save("locked/file.txt", "original")
    agent.write("locked/file.txt", "edited")
    agent.write("new.txt", "keep")
    folder = agent.root / "locked"
    folder.chmod(0o555)
    try:
        with pytest.raises(RuntimeError, match="Cannot restore"):
            rewind(agent.session, 2, apply=True)
        assert agent.read("new.txt") == "keep"
        assert agent.read("locked/file.txt") == "edited"
    finally:
        folder.chmod(0o755)
