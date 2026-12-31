"""Exercise the SDK boundary without credentials or model calls."""
import asyncio

import pytest

from midnight_agents.live import Live

sdk = pytest.importorskip("claude_agent_sdk")


class Client:
    def __init__(self):
        self.prompts = []
        self.interrupted = asyncio.Event()
        self.finish = asyncio.Event()

    async def query(self, message):
        async for item in message:
            self.prompt_id = item["uuid"]
            self.prompts.append(item["message"]["content"])

    async def receive_messages(self):
        await self.finish.wait()
        yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                num_turns=1, session_id="session-1", result="Complete")

    async def interrupt(self):
        self.interrupted.set()


def test_interrupt_drains_turn_before_resending(agent):
    async def run():
        client = Client()
        live = Live(client)
        live.id = agent.session
        agent.fire("UserPromptSubmit", prompt="Plan")
        request = dict(id=live.id, revision=0, action="send", message="Plan")
        await live.dispatch(request)
        with pytest.raises(RuntimeError):
            await live.dispatch(request)
        await live.dispatch(dict(id=live.id, revision=1, action="redirect", message="Run tests"))
        await asyncio.wait_for(client.interrupted.wait(), 2)
        assert live.phase == "interrupting" and client.prompts == ["Plan"]
        client.finish.set()
        await live.change
        await live.turn
        assert client.prompts == ["Plan", "Run tests"]
        assert live.phase == "ready"
        assert agent.steps()[0]["output"].endswith("[Interrupted]")

    asyncio.run(run())


def test_live_permission_is_single_use_and_denied_step_closes(agent):
    async def run():
        live = Live(Client())
        live.id = agent.session
        live.phase = "working"
        for action in ("allow", "deny"):
            tool = agent.begin("Write", file_path="app.py")
            context = sdk.ToolPermissionContext(tool_use_id=tool["tool_use_id"])
            pending = asyncio.create_task(live.permission("Write", tool["tool_input"], context))
            await asyncio.sleep(0)
            state = await live.dispatch()
            ticket = state["permissions"][0]["ticket"]
            request = dict(id=live.id, revision=live.revision, ticket=ticket, action=action)
            await live.dispatch(request)
            assert (await pending).behavior == action
            with pytest.raises(RuntimeError):
                await live.dispatch({**request, "revision": live.revision})
        assert {s["tool_use_id"]: s["state"] for s in agent.steps()} == {
            "session-1-tool-1": "running", "session-1-tool-2": "stopped"}

    asyncio.run(run())


def test_stop_closes_pending_permissions_without_resending(agent):
    async def run():
        client = Client()
        live = Live(client)
        live.id = agent.session
        await live.dispatch(dict(id=live.id, revision=0, action="send", message="Plan"))
        pending = asyncio.create_task(live.permission("Bash", {}, sdk.ToolPermissionContext()))
        await asyncio.sleep(0)
        await live.dispatch(dict(id=live.id, revision=1, action="stop"))
        assert (await pending).behavior == "deny"
        client.finish.set()
        await live.change
        assert live.phase == "ready" and client.prompts == ["Plan"]

    asyncio.run(run())


def test_background_result_does_not_finish_user_turn(agent):
    class BackgroundClient(Client):
        async def receive_messages(self):
            yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                    num_turns=1, session_id=agent.session, result="Other task",
                                    origin={"kind": "task-notification"})
            # A background turn can take in and answer the new prompt itself.
            yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
                                    num_turns=1, session_id=agent.session, result="Complete",
                                    origin={"kind": "task-notification"}, user_message_uuids=[self.prompt_id])

    async def run():
        client = BackgroundClient()
        client.finish.set()
        live = Live(client)
        live.id = agent.session
        live.start("My task")
        await live.turn
        assert live.reply == "Complete"

    asyncio.run(run())


def test_reset_keeps_the_dashboard_timeline(agent):
    async def run():
        live = Live(Client())
        live.id = agent.session
        await live.capture(dict(session_id="rotated", cwd=str(agent.root), hook_event_name="UserPromptSubmit",
                                prompt="After clear"), None, None)
        assert agent.steps()[-1]["summary"] == "After clear"

    asyncio.run(run())


def test_questions_require_answers_and_preserve_choices(agent):
    async def run():
        live = Live(Client())
        live.phase = "working"
        inputs = {"questions": [{"question": "Which?", "options": [{"label": "A"}, {"label": "B"}]}]}
        pending = asyncio.create_task(live.permission("AskUserQuestion", inputs, sdk.ToolPermissionContext()))
        await asyncio.sleep(0)
        request = dict(id=live.id, revision=0, ticket=next(iter(live.pending)))
        with pytest.raises(RuntimeError):
            await live.dispatch(dict(request, action="allow"))
        await live.dispatch(dict(request, action="answer", answers={"Which?": "B"}))
        assert (await pending).updated_input == {**inputs, "answers": {"Which?": "B"}}

    asyncio.run(run())


def test_full_reply_survives_redaction_in_dashboard_and_history(agent):
    from midnight_agents.live import finish_turn

    async def run():
        live = Live(Client())
        live.id = agent.session
        agent.fire("UserPromptSubmit", prompt="Write a report")
        live.reply = "x" * 9000 + " password=examplevalue last line"
        assert (await live.dispatch())["reply"].endswith("password=[hidden] last line")
        finish_turn(live.id, live.reply, False)
        assert agent.steps()[-1]["output"] == (await live.dispatch())["reply"]

    asyncio.run(run())


def test_stop_preserves_partial_reply_without_sdk_diagnostic(agent):
    class InterruptedClient(Client):
        async def receive_messages(self):
            await self.interrupted.wait()
            yield sdk.ResultMessage(subtype="error_during_execution", duration_ms=1,
                                    duration_api_ms=1, is_error=True, num_turns=1,
                                    session_id=agent.session, errors=["[ede_diagnostic] result_type=user"])

    async def run():
        live = Live(InterruptedClient())
        live.id = agent.session
        agent.fire("UserPromptSubmit", prompt="Plan")
        await live.dispatch(dict(id=live.id, revision=0, action="send", message="Plan"))
        live.reply = "Partial"
        await live.dispatch(dict(id=live.id, revision=1, action="stop"))
        await live.change
        assert live.phase == "ready" and not live.error
        assert agent.steps()[0]["output"] == "Partial\n[Interrupted]"

    asyncio.run(run())
