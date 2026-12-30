import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from midnight_agents import store
from midnight_agents.snapshots import Snapshots


def kinds(agent):
    return [(s["kind"], s["state"]) for s in agent.steps()]


def test_edit_and_shell_changes_are_credited_to_their_step(agent):
    agent.fire("UserPromptSubmit", prompt="do it")
    agent.write("app.py", "two\n")
    agent.bash("generate", lambda: agent.save("made/by/shell.txt", "x\n"))
    assert kinds(agent) == [("prompt", "ok"), ("tool", "ok"), ("tool", "ok")]
    edit, shell = agent.steps()[1:]
    assert agent.files(edit["seq"]) == {"app.py"}
    assert agent.files(shell["seq"]) == {"made/by/shell.txt"}


def test_your_edit_between_steps_is_recorded_as_yours(agent):
    agent.write("app.py", "two\n")
    agent.save("notes.md", "mine\n")
    agent.write("app.py", "three\n")
    assert [s["kind"] for s in agent.steps()] == ["tool", "outside", "tool"]
    assert agent.files(agent.steps()[1]["seq"]) == {"notes.md"}


def test_your_edit_during_an_edit_step_is_recorded_as_yours(agent):
    call = agent.begin("Edit", file_path=str(agent.root / "app.py"))
    agent.save("app.py", "agent\n")
    agent.save("notes.md", "mine\n")
    agent.end(call)
    assert [s["kind"] for s in agent.steps()] == ["outside", "tool"]
    assert agent.files(agent.steps()[1]["seq"]) == {"app.py"}


def test_parallel_edits_go_to_the_right_steps(agent):
    first = agent.begin("Write", file_path=str(agent.root / "a.py"))
    second = agent.begin("Write", file_path=str(agent.root / "b.py"))
    agent.save("a.py", "a\n")
    agent.save("b.py", "b\n")
    agent.end(second)
    agent.end(first)
    assert [(s["kind"], agent.files(s["seq"])) for s in agent.steps()] == [("tool", {"b.py"}), ("tool", {"a.py"})]


def test_steps_form_an_unbroken_chain(agent):
    for n in range(4):
        agent.write("app.py", f"{n}\n")
        agent.save("mine.txt", f"{n}\n")
    agent.fire("Stop")
    trees = [(s["tree_before"], s["tree_after"]) for s in agent.steps()]
    assert all(left[1] == right[0] for left, right in zip(trees, trees[1:]))


def test_simultaneous_hooks_do_not_lose_steps(agent):
    calls = [agent.begin("Write", file_path=str(agent.root / f"f{n}.py")) for n in range(8)]
    for n in range(8):
        agent.save(f"f{n}.py", "x\n")
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(agent.end, calls))
    steps = agent.steps()
    assert [s["state"] for s in steps] == ["ok"] * 8
    assert set.union(*(agent.files(s["seq"]) for s in steps)) == {f"f{n}.py" for n in range(8)}


def test_failed_and_refused_steps(agent):
    agent.bash("false", lambda: agent.save("half.txt", "x\n"), ok=False)
    agent.begin("Bash", command="refused")
    agent.fire("UserPromptSubmit", prompt="no, stop")
    assert [s["state"] for s in agent.steps()] == ["failed", "stopped", "ok"]
    assert agent.files(agent.steps()[0]["seq"]) == {"half.txt"}


def test_secrets_are_not_kept(agent):
    agent.save(".env", "KEY=1\n")
    agent.write("app.py", "two\n")
    agent.bash("curl -H 'x: sk-ant-abcdefghijklmnopqrstuvwxyz' API_KEY=supersecretvalue", lambda: None)
    last = agent.steps()[-1]
    assert ".env" not in Snapshots(agent.root).entries(last["tree_after"])
    assert "abcdefghijkl" not in last["input"] + last["summary"]
    assert "supersecret" not in last["input"] + last["summary"]


def test_own_git_repo_is_untouched(agent):
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=agent.root,
                              capture_output=True, text=True, check=True).stdout
    git("init", "-q")
    git("add", "app.py")
    git("commit", "-qm", "first")
    before = git("status", "--porcelain"), git("count-objects", "-v")
    agent.fire("Stop")
    agent.write("app.py", "one\n")
    assert (git("status", "--porcelain"), git("count-objects", "-v")) == before


def test_hook_is_silent_and_never_fails(tmp_path):
    for text in ("not json", "{}", '{"hook_event_name":"PostToolUse","session_id":"x"}'):
        done = subprocess.run([sys.executable, "-m", "midnight_agents", "hook"], input=text, text=True, cwd=tmp_path,
                              capture_output=True, env={"MIDNIGHT_HOME": str(tmp_path / "d"), "PATH": "/usr/bin:/bin",
                                                        "HOME": str(tmp_path / "home"), "PYTHONPATH": ":".join(sys.path)})
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_home_folder_is_never_recorded(tmp_path, monkeypatch):
    from midnight_agents.recorder import record
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MIDNIGHT_HOME", str(tmp_path / "data"))
    record({"hook_event_name": "SessionStart", "session_id": "x", "cwd": str(tmp_path)})
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
