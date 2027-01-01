import pytest

from midnight_agents.blame import CannotRun, blame

CHECK = "grep -q good app.py"


@pytest.fixture
def broken(agent):
    agent.write("app.py", "good 1\n")
    for n in range(2, 7):
        agent.write("app.py", f"good {n}\n")
    agent.bash("sed -i s/good/bad/ app.py", lambda: agent.save("app.py", "bad\n"))
    for n in range(5):
        agent.write(f"later{n}.py", "x\n")
    return agent


def test_finds_a_shell_command_that_broke_things(broken):
    result = blame(broken.session, "test ! -e app.py || ! grep -q bad app.py")
    assert (result.kind, result.step) == ("broke", 7)
    assert len(result.results) <= 6  # Searched, not run on all 13 versions.


def test_searches_backward_when_it_started_broken(broken):
    result = blame(broken.session, CHECK)
    assert (result.kind, result.step) == ("broke", 7)


def test_every_step(broken):
    result = blame(broken.session, CHECK, every=True)
    assert result.step == 7
    assert result.results == {0: False, **{n: n < 7 for n in range(1, 13)}}


def test_second_time_uses_saved_results(broken):
    first = blame(broken.session, CHECK, every=True)
    again = blame(broken.session, CHECK, every=True)
    assert first.runs == 15 and again.runs == 2  # Only the confirmation runs.


def test_blames_you_when_it_was_you(agent):
    agent.write("app.py", "good\n")
    agent.save("app.py", "oops\n")
    agent.write("b.py", "x\n")
    result = blame(agent.session, CHECK)
    assert agent.steps()[result.step - 1]["kind"] == "outside"


def test_passing_and_never_passing(agent):
    agent.write("app.py", "good\n")
    assert blame(agent.session, CHECK).kind == "passing"
    assert blame(agent.session, "false").kind == "always_failing"


def test_a_command_that_cannot_run_blames_nobody(agent):
    agent.write("app.py", "good\n")
    with pytest.raises(CannotRun):
        blame(agent.session, "no-such-command-here")
    with pytest.raises(CannotRun, match="longer than"):
        blame(agent.session, "sleep 5", timeout=0.2)


def test_flaky_tests_blame_nobody(agent, tmp_path):
    agent.write("app.py", "two\n")
    count = tmp_path / "count"
    # Fails, passes, then passes from then on.
    flaky = f"echo x >> {count}; test $(wc -l < {count}) -ne 1"
    assert blame(agent.session, flaky).kind == "flaky"


def test_the_project_is_left_alone(agent):
    agent.write("app.py", "good\n")
    blame(agent.session, "echo changed > app.py; false")
    assert agent.read("app.py") == "good\n"


def test_installed_packages_are_available(agent):
    agent.save("node_modules/thing/index.js", "x\n")
    agent.write("app.py", "good\n")
    assert blame(agent.session, "test -f node_modules/thing/index.js").kind == "passing"


def test_src_layout_uses_snapshot_before_current_imports(agent, monkeypatch):
    agent.save("pyproject.toml", "[project]\n")
    agent.save("src/shop.py", "total = 1\n")
    monkeypatch.setenv("PYTHONPATH", str(agent.root / "src"))
    agent.write("src/shop.py", "total = 2\n")
    step = agent.steps()[-1]["seq"]
    result = blame(agent.session, """python3 -c 'import shop; assert shop.total == 1'""")
    assert (result.kind, result.step) == ("broke", step)


def test_successful_test_run_between_two_failures(agent):
    command = "grep -q one app.py"
    agent.write("app.py", "broken")
    agent.write("app.py", "one again")
    agent.bash(command, lambda: None)
    agent.write("app.py", "second failure")
    assert blame(agent.session, command).step == 4


def test_initial_failure_still_searches_backwards_after_checkpoint(agent):
    agent.write("app.py", "good")
    agent.bash(CHECK, lambda: None)
    for value in ("bad", "bad again", "good again", "broken", "still broken"):
        agent.write("app.py", value)
    assert blame(agent.session, CHECK).step == 6


def test_unavailable_optional_checkpoint_falls_back_to_normal_search(agent):
    command = "if grep -q unavailable app.py; then exit 125; fi; grep -q one app.py"
    agent.write("app.py", "unavailable")
    agent.bash(command, lambda: None)
    agent.write("app.py", "one again")
    agent.write("app.py", "one more")
    agent.write("app.py", "broken")
    assert blame(agent.session, command).step == 5
