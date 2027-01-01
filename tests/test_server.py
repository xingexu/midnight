import http.client
import json
import threading
import time

import pytest

from midnight_agents.server import make_server


@pytest.fixture
def ask(agent):
    server, link = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    secret = link.split("#")[1]

    def send(path, body=None, key=secret, host=None):
        link = http.client.HTTPConnection("127.0.0.1", server.server_port)
        headers = {"X-Midnight-Key": key, "Host": host or f"127.0.0.1:{server.server_port}"}
        link.request("POST" if body is not None else "GET", path, json.dumps(body) if body is not None else None, headers)
        reply = link.getresponse()
        return reply.status, json.loads(reply.read())

    yield send
    server.shutdown()
    server.server_close()


def test_only_this_page_may_ask(ask):
    assert ask("/api/sessions")[0] == 200
    assert ask("/api/sessions", key="wrong")[0] == 403
    assert ask("/api/sessions", host="evil.example")[0] == 403
    assert ask("/api/blame", {"id": "session-1", "test": "true"}, key="")[0] == 403


def test_browse_find_rewind_undo(agent, ask):
    agent.write("app.py", "good\n")
    agent.write("app.py", "bad\n")
    status, session = ask("/api/session?id=session-1")
    assert status == 200 and [s["seq"] for s in session["steps"]] == [1, 2]
    assert "+bad" in ask("/api/diff?id=session-1&step=2")[1]["diff"]
    ask("/api/blame", {"id": "session-1", "test": "grep -q good app.py"})
    for _ in range(100):
        found = ask("/api/blame")[1]
        if not found["running"]:
            break
        time.sleep(0.05)
    assert (found["kind"], found["step"]) == ("broke", 2)
    plan = ask("/api/rewind", {"id": "session-1", "step": 2})[1]
    assert plan["restore"] == ["app.py"] and agent.read("app.py") == "bad\n"
    assert ask("/api/rewind", {"id": "session-1", "step": 2, "apply": True, "head": plan["head"]})[0] == 200
    assert agent.read("app.py") == "good\n"
    ask("/api/rewind", {"id": "session-1", "undo": True, "apply": True})
    assert agent.read("app.py") == "bad\n"


def test_bad_requests_get_a_message(ask):
    assert ask("/api/session?id=nope")[0] in (400, 409)
    assert ask("/api/diff?id=session-1&step=abc")[0] == 400
    assert ask("/api/nothing")[0] == 404
    assert "command" in ask("/api/blame", {"id": "session-1", "test": " "})[1]["error"]


def test_redirect_targets_main_agent_once(agent, ask, monkeypatch, capsys):
    import io
    from midnight_agents.cli import hook

    body = {"id": agent.session, "message": "Run tests first"}
    assert ask("/api/redirect", body, key="")[0] == 403
    assert ask("/api/redirect", {**body, "id": "sess"})[0] == 409
    assert ask("/api/redirect", body)[0] == 200
    assert ask("/api/redirect", body)[0] == 409
    agent.fire("PreToolUse", tool_name="Read", tool_use_id="child", agent_id="subagent")
    assert ask("/api/sessions")[1][0]["redirect"] == "queued"

    def run(key):
        event = dict(hook_event_name="PreToolUse", session_id=agent.session, cwd=str(agent.root),
                     tool_name="Write", tool_use_id=key, tool_input={"file_path": "app.py"})
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
        assert hook() == 0
        return capsys.readouterr().out

    result = json.loads(run("first"))["hookSpecificOutput"]
    assert result["permissionDecision"] == "deny"
    assert body["message"] in result["permissionDecisionReason"]
    assert run("second") == ""
    states = {s["tool_use_id"]: s["state"] for s in agent.steps()}
    assert states == {"first": "stopped", "child": "running", "second": "running"}
    session = ask("/api/sessions")[1][0]
    assert session["running"] == 2 and session["current_tool"] == "Write app.py"
    assert session["redirect"] == "sent"


def test_cancel_and_expire_redirect(agent, ask):
    path = "/api/redirect"
    body = {"id": agent.session, "message": "Check the diff"}
    for message, status in [(" ", 400), ("a" * 2001, 400), ("password=123456789", 409)]:
        assert ask(path, {**body, "message": message})[0] == status
    ticket = ask(path, body)[1]["ticket"]
    cancel = {"id": agent.session, "cancel": ticket}
    assert ask(path, cancel)[0] == 200
    assert ask(path, body)[0] == 200
    assert ask(path, cancel)[0] == 409
    agent.fire("SessionEnd")
    assert ask(path, body)[0] == 409
    agent.fire("SessionStart")
    agent.begin("Read")
    assert ask("/api/session?id=session-1")[1]["redirect"]["status"] == "expired"


@pytest.mark.parametrize("name", ["Stop", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure"])
def test_redirect_at_next_hook(agent, ask, name):
    from midnight_agents.recorder import record

    call = agent.begin("Read") if name.startswith("Post") else {}
    body = {"id": agent.session, "message": "Focus on checkout"}
    assert ask("/api/redirect", body)[0] == 200
    event = dict(hook_event_name=name, session_id=agent.session, cwd=str(agent.root), **call)
    assert record({**event, "session_id": "other"}) is None
    response = record(event)
    if name == "Stop":
        assert response["decision"] == "block"
        assert body["message"] in response["reason"]
    else:
        output = response["hookSpecificOutput"]
        assert output["hookEventName"] == name
        assert body["message"] in output["additionalContext"]
    assert record({**event, "hook_event_name": "Stop", "stop_hook_active": True}) is None


def test_old_open_session_stays_visible(agent):
    from midnight_agents import store
    from midnight_agents.server import list_sessions

    with store.connect() as db:
        db.executemany("""INSERT INTO sessions
                          SELECT ?, root, NULL, NULL, started_at, started_at + ?, start_tree, head_tree
                          FROM sessions WHERE id = ?""",
                       [(f"closed-{i}", i, agent.session) for i in range(1, 102)])
    sessions = list_sessions()
    assert len(sessions) == 101
    assert sessions[-1]["id"] == agent.session


def test_repair_prompt_is_redacted_and_not_sent(agent, ask):
    agent.write("app.py", "password=example_value_only\n" + "x" * 4000)
    test = "grep -q one app.py || { cat app.py; echo failed; exit 1; }"
    _, job = ask("/api/blame", {"id": agent.session, "test": test})
    for _ in range(100):
        result = ask("/api/blame")[1]
        if not result["running"]:
            break
        time.sleep(0.05)
    assert job["job"] == result["job"]
    prompt = result["prompt"]
    assert "step 1" in prompt and test in prompt and "failed" in prompt
    assert "+password=[hidden]" in prompt and "example_value_only" not in prompt
    assert len(prompt) <= 2000
    assert ask("/api/session?id=session-1")[1]["redirect"] is None
    assert ask("/api/redirect", {"id": agent.session, "message": prompt})[0] == 200


def test_compare_snapshots_in_both_directions(agent, ask):
    agent.write("app.py", "two\n")
    agent.save("my notes.txt", "mine\n")
    agent.write("app.py", "one\n")
    url = "/api/compare?id=session-1"
    status, net = ask(url + "&from=0&to=3")
    assert status == 200
    assert net["files"] == [{"path": "my notes.txt", "added": 1, "removed": 0, "outside": True}]
    assert "+mine" in net["diff"]
    reverse = ask(url + "&from=3&to=1&path=my%20notes.txt")[1]
    assert len(reverse["files"]) == 2
    assert "-mine" in reverse["diff"] and "app.py" not in reverse["diff"]
    assert not ask(url + "&from=1&to=1")[1]["files"]
    assert ask(url + "&from=0&to=3&path=app.py")[0] == 409
    assert ask(url + "&from=0&to=99")[0] == 409
    agent.begin("Write", file_path="app.py")
    assert ask(url + "&from=0&to=4")[0] == 409
    assert agent.read("my notes.txt") == "mine\n"


def test_compare_file_replaced_by_folder_excludes_children(agent, ask):
    def replace():
        (agent.root / "app.py").unlink()
        agent.save("app.py/child", "nested\n")

    agent.bash("replace", replace)
    for start, end, expected in [(0, 1, "-one"), (1, 0, "+one")]:
        url = f"/api/compare?id=session-1&from={start}&to={end}&path=app.py"
        status, result = ask(url)
        assert status == 200 and len(result["files"]) == 2
        assert expected in result["diff"]
        assert "child" not in result["diff"]
