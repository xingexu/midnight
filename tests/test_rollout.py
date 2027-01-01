import json
import os
import subprocess
import sys
import time

import pytest

from midnight_agents import cli, diagnostics, install, store
from midnight_agents.snapshots import Snapshots, data_dir


def test_doctor_and_local_install(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "global"))
    monkeypatch.setattr(diagnostics.shutil, "which", lambda name: name)
    path = install.settings_path(False, tmp_path)
    assert cli.main(["doctor"]) == 1
    assert "midnight install" in capsys.readouterr().out
    assert cli.main(["install"]) == 0
    before = path.stat().st_ino
    assert cli.main(["install"]) == 0
    assert path.stat().st_ino == before
    assert list(path.parent.iterdir()) == [path]
    assert cli.main(["doctor"]) == 0
    settings = install.load(path)
    del settings["hooks"]["Stop"]
    path.write_text(json.dumps(settings))
    assert cli.main(["doctor"]) == 1
    path.write_text("not JSON")
    assert cli.main(["doctor"]) == 1
    assert cli.main(["install"]) == 2
    assert path.read_text() == "not JSON"


def test_project_rules_apply_after_start_and_to_tool_payloads(agent):
    agent.save(".midnightignore", "private/\n*.hidden\n!.env\n")
    agent.save(".gitignore", "build/\n!.env\n")
    for path in ("private/key", "test.hidden", "build/log", ".env"):
        agent.write(path, "not-in-history")
    call = agent.begin("Read", file_path="private/key")
    agent.fire("PostToolUse", **call, tool_response="not-in-history")
    steps = agent.steps()
    assert "not-in-history" not in str(steps)
    files = Snapshots(agent.root).entries(steps[-1]["tree_after"])
    assert set(files) == {"app.py", ".midnightignore", ".gitignore"}


def test_newly_excluded_files_survive_rewind(agent):
    from midnight_agents.rewind import rewind
    agent.write("app.py", "agent")
    agent.save(".midnightignore", "app.py\n")
    agent.save("app.py", "private")
    agent.fire("Stop")
    assert "app.py" not in Snapshots(agent.root).entries(agent.steps()[-1]["tree_after"])
    rewind(agent.session, 1, apply=True)
    assert agent.read("app.py") == "private"


def test_size_limit_rechecked_on_each_snapshot(agent, monkeypatch):
    monkeypatch.setattr("midnight_agents.snapshots.MAX_FILE_BYTES", 8)
    agent.save("app.py", "123456789")
    agent.save("new", "123456789")
    agent.fire("Stop")
    snaps = Snapshots(agent.root)
    assert not snaps.entries(agent.steps()[-1]["tree_after"])
    agent.save("new", "12345678")
    agent.fire("Stop")
    assert set(snaps.entries(agent.steps()[-1]["tree_after"])) == {"new"}


def test_report_excludes_raw_logs_and_paths(agent, capsys, monkeypatch):
    monkeypatch.chdir(agent.root)
    log = data_dir() / "errors.log"
    log.write_text("token=abcdefghijk\nraw user input\n2026-01-01 01:02:03 timeout\n")
    assert cli.main(["report-bug"]) == 0
    text = capsys.readouterr().out
    assert json.loads(text)["recent_hook_errors"] == ["2026-01-01 01:02:03 timeout"]
    assert "abcdefghijk" not in text and "raw user" not in text and str(agent.root) not in text


def test_forget_all_confirmation_scope_and_lock(agent, monkeypatch):
    agent.write("app.py", "kept")
    extra = data_dir() / "other"
    extra.write_text("keep")
    (data_dir() / "errors.log").write_text("remove")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main(["forget", "--all"]) == 1
    assert cli.main(["forget", agent.session, "--all", "--yes"]) == 2
    with store.connect():
        assert cli.main(["forget", "--all", "--yes"]) == 2
    assert agent.steps()
    assert cli.main(["forget", "--all", "--yes"]) == 0
    assert not (data_dir() / "midnight.db").exists()
    assert not (data_dir() / "errors.log").exists()
    assert not Snapshots(agent.root).dir.exists()
    assert extra.read_text() == "keep" and agent.read("app.py") == "kept"


@pytest.mark.parametrize("failure", ["hang", "crash"])
def test_installed_hook_fails_open_and_recovers(agent, tmp_path, failure):
    path = install.settings_path(False, agent.root)
    install.install(path)
    command = install.load(path)["hooks"]["Stop"][0]["hooks"][0]["command"]
    git = tmp_path / "git"
    git.write_text("#!/bin/sh\n" + ("exec sleep 30" if failure == "hang" else "echo private >&2; exit 1"))
    git.chmod(0o755)
    event = json.dumps(dict(session_id=agent.session, cwd=str(agent.root), hook_event_name="Stop"))
    start = time.monotonic()
    result = subprocess.run(command, shell=True, cwd=agent.root, input=event, text=True,
                            env=dict(os.environ, PATH=str(tmp_path) + ":" + os.environ["PATH"]),
                            capture_output=True, timeout=5)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert time.monotonic() - start < 4
    log = (data_dir() / "errors.log").read_text()
    assert ("timeout" if failure == "hang" else "snapshot") in log
    assert "private" not in log
    agent.write("after", "recovered")
    assert agent.files(agent.steps()[-1]["seq"]) == {"after"}
