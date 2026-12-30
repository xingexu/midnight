import os

import pytest

from midnight_agents.rewind import last_rewind, rewind


def go(agent, seq):
    return rewind(agent.session, seq, apply=True)


def test_rewind_restores_edits_deletions_and_new_files(agent):
    agent.save("old.txt", "old\n")
    agent.write("app.py", "two\n")
    start = agent.steps()[-1]["seq"]
    agent.write("new/deep.py", "new\n")
    agent.bash("rm old.txt", (agent.root / "old.txt").unlink)
    plan = go(agent, start)
    assert (plan.restore, plan.remove, plan.keep) == (["app.py", "old.txt"], ["new/deep.py"], [])
    assert agent.read("app.py") == "one\n" and agent.read("old.txt") == "old\n"
    assert not (agent.root / "new").exists()


def test_preview_changes_nothing(agent):
    agent.write("app.py", "two\n")
    assert rewind(agent.session, 1, apply=False).restore == ["app.py"]
    assert agent.read("app.py") == "two\n"


def test_your_edits_survive(agent):
    agent.write("app.py", "two\n")
    agent.write("lib.py", "lib\n")
    agent.save("app.py", "two, and mine\n")
    agent.save("mine.txt", "mine\n")
    plan = go(agent, 1)
    assert (plan.keep, plan.remove) == (["app.py"], ["lib.py"])
    assert agent.read("app.py") == "two, and mine\n" and agent.read("mine.txt") == "mine\n"


def test_your_edit_survives_even_after_the_agent_edits_the_same_file_again(agent):
    agent.write("app.py", "two\n")
    agent.save("app.py", "two\nmine\n")
    agent.write("app.py", "three\nmine\n")
    assert go(agent, 1).keep == ["app.py"]
    assert agent.read("app.py") == "three\nmine\n"


def test_undo_a_rewind(agent):
    agent.write("app.py", "two\n")
    agent.write("new.py", "new\n")
    go(agent, 1)
    go(agent, last_rewind(agent.session))
    assert agent.read("app.py") == "two\n" and agent.read("new.py") == "new\n"


def test_modes_and_links_come_back(agent):
    tool = agent.root / "run.sh"
    agent.save("run.sh", "#!/bin/sh\n")
    tool.chmod(0o755)
    (agent.root / "link").symlink_to("app.py")
    agent.fire("Stop")
    agent.bash("clean", lambda: (tool.unlink(), (agent.root / "link").unlink()))
    go(agent, agent.steps()[-1]["seq"])
    assert os.access(tool, os.X_OK) and os.readlink(agent.root / "link") == "app.py"


def test_exact_bytes_come_back(agent):
    raw = b"a\r\nb\n\x00\xff"
    (agent.root / "data.bin").write_bytes(raw)
    (agent.root / ".gitattributes").write_text("* text=auto eol=lf\n")
    agent.fire("Stop")
    agent.bash("rm", (agent.root / "data.bin").unlink)
    go(agent, agent.steps()[-1]["seq"])
    assert (agent.root / "data.bin").read_bytes() == raw


def test_refuses_while_the_agent_is_working(agent):
    agent.write("app.py", "two\n")
    agent.begin("Bash", command="sleep")
    with pytest.raises(RuntimeError, match="middle of a step"):
        go(agent, 1)


def test_a_folder_swapped_for_a_link_comes_back_without_touching_the_other_side(agent, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "a.txt").write_text("precious\n")
    agent.write("dir/a.txt", "x\n")
    agent.bash("swap", lambda: ((agent.root / "dir/a.txt").unlink(), (agent.root / "dir").rmdir(),
                                (agent.root / "dir").symlink_to(outside)))
    go(agent, 2)
    assert agent.read("dir/a.txt") == "x\n" and not (agent.root / "dir").is_symlink()
    assert (outside / "a.txt").read_text() == "precious\n"


def test_a_stale_preview_is_refused(agent):
    agent.write("app.py", "two\n")
    plan = rewind(agent.session, 1, apply=False)
    agent.save("other.txt", "new\n")
    with pytest.raises(RuntimeError, match="changed since"):
        rewind(agent.session, 1, apply=True, expect_head=plan.head)


def test_refuses_to_write_through_a_link(agent, tmp_path):
    from midnight_agents.rewind import inside
    (agent.root / "dir").symlink_to(tmp_path)
    for path in ("dir/a.txt", "../a.txt", ".git/config"):
        with pytest.raises(RuntimeError, match="outside the project"):
            inside(agent.root, path)
