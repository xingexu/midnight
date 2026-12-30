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
