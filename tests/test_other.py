import json

import pytest

from midnight_agents import install, usage


def test_install_keeps_other_settings_and_uninstall_puts_them_back(tmp_path):
    path = tmp_path / ".claude" / "settings.local.json"
    path.parent.mkdir()
    before = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}}
    path.write_text(json.dumps(before))
    install.install(path)
    install.install(path)
    after = json.loads(path.read_text())
    assert len(after["hooks"]["Stop"]) == 2 and after["model"] == "x"
    assert set(after["hooks"]) == set(install.EVENTS)
    assert install.uninstall(path) and json.loads(path.read_text()) == before
    assert not install.uninstall(path)


def test_broken_settings_are_left_alone(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{oops")
    with pytest.raises(RuntimeError):
        install.install(path)
    assert path.read_text() == "{oops"


def test_cost_counts_each_reply_once_and_shares_it(tmp_path):
    use = {"input_tokens": 1_000_000, "output_tokens": 100_000, "cache_read_input_tokens": 1_000_000,
           "cache_creation_input_tokens": 1_000_000, "cache_creation": {"ephemeral_1h_input_tokens": 1_000_000}}
    def line(tool):
        return json.dumps({"message": {"id": "m1", "model": "claude-opus-5-6", "usage": use,
                                       "content": [{"type": "tool_use", "id": tool}]}})
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join([line("a"), "garbage", line("b")]))
    found = usage.read(str(path))
    assert found["cost"] == pytest.approx(4 + 2 + 0.20 + 8)
    assert found["steps"]["a"]["cost"] == pytest.approx(found["cost"] / 2)


def test_unknown_model_or_missing_transcript_is_unknown_not_free(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(json.dumps({"message": {"id": "m", "model": "mystery", "usage": {"input_tokens": 5}, "content": []}}))
    assert usage.read(str(path))["cost"] is None
    assert usage.read(None)["cost"] is None


def test_session_listing_disambiguates_shared_prefixes(agent, capsys):
    from midnight_agents import cli
    from midnight_agents import store

    ids = ["demo-18f1234", "demo-18f12345"]
    for session_id in ids:
        agent.session = session_id
        agent.fire("SessionStart")
    cli.cmd_sessions(None)
    listed = {line.split()[0] for line in capsys.readouterr().out.splitlines()}
    assert set(ids) <= listed
    with store.connect() as db:
        for session_id in ids:
            assert store.session(db, session_id)["id"] == session_id
