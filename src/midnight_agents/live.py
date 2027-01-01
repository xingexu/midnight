"""One dashboard-owned Claude conversation, using the optional Agent SDK."""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import uuid
import webbrowser
from pathlib import Path

from . import store
from .recorder import Recorder, record
from .server import make_server
from .snapshots import Snapshots, find_root, is_too_broad


def finish_turn(session_id, reply, interrupted):
    with store.connect() as db:
        session = db.execute("SELECT root FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if not session:
            return
        with Snapshots(Path(session["root"])).lock():
            if interrupted:
                Recorder(db, {"session_id": session_id}).stop_running()
            db.execute("""UPDATE steps SET output = ? WHERE id = (
                            SELECT id FROM steps WHERE session_id = ? AND kind = 'prompt'
                            ORDER BY seq DESC LIMIT 1) AND output IS NULL""",
                       (store.redact(reply), session_id))
            db.commit()


def deny(session_id, tool_id, message):
    with store.connect() as db:
        store.deny_tool(db, session_id, tool_id, message)


class Live:
    """All mutable state belongs to the SDK event loop, including permission decisions."""

    def __init__(self, client):
        self.client = client
        self.loop = asyncio.get_running_loop()
        self.id = str(uuid.uuid4())
        self.phase = "ready"
        self.revision = 0
        self.reply = ""
        self.error = ""
        self.pending = {}
        self.turn = None
        self.change = None

    def request(self, body=None):
        # HTTP handlers run on separate threads. Only enqueue work here.
        return asyncio.run_coroutine_threadsafe(self.dispatch(body), self.loop).result(timeout=5)

    async def dispatch(self, body=None):
        if body is not None:
            if body["id"] != self.id or body["revision"] != self.revision:
                raise RuntimeError("The conversation changed. Check its current state and retry.")
            action = body["action"]
            if action in ("allow", "deny", "answer"):
                item = self.pending.get(body["ticket"])
                if not item or item[1].done() or self.phase != "working":
                    raise RuntimeError("This permission request has closed.")
                info, decision = item
                if action == "deny":
                    decision.set_result(None)
                elif info["tool"] == "AskUserQuestion":
                    answers = body.get("answers")
                    questions = json.loads(info["input"])["questions"]
                    if action != "answer" or not isinstance(answers, dict):
                        raise RuntimeError("Answer each question before submitting.")
                    decision.set_result({"answers": {
                        q["question"]: self.message(answers[q["question"]]) for q in questions
                    }})
                elif action == "allow":
                    decision.set_result({})
                else:
                    raise ValueError
            elif action == "send" and self.phase == "ready":
                self.start(self.message(body["message"]))
            elif action in ("stop", "redirect") and self.phase == "working":
                message = self.message(body["message"]) if action == "redirect" else None
                self.phase = "interrupting"
                self.close_requests()
                self.change = asyncio.create_task(self.interrupt(message))
            else:
                raise RuntimeError("This action is unavailable right now.")
            self.revision += 1
        return {"id": self.id, "revision": self.revision, "phase": self.phase,
                "reply": store.redact(self.reply), "error": self.error,
                "permissions": [info for info, future in self.pending.values() if not future.done()]}

    @staticmethod
    def message(message):
        if not isinstance(message, str) or not 1 <= len(message.strip()) <= 2000:
            raise ValueError
        if store.clean(message) != message:
            raise RuntimeError("Remove sensitive values before sending.")
        return message.strip()

    def close_requests(self):
        for _, future in self.pending.values():
            if not future.done():
                future.set_result(None)

    async def capture(self, event, tool_id, context):
        # /clear rotates Claude's session ID. Keep one timeline per live dashboard.
        event = {**event, "session_id": self.id}
        if tool_id:
            event["tool_use_id"] = tool_id
        # Run in the same bounded process as installed hooks. A stalled Git
        # subprocess must not leave a recording thread holding the project lock.
        try:
            done = await asyncio.to_thread(
                subprocess.run, [sys.executable, "-m", "midnight_agents", "hook"],
                input=json.dumps(event), text=True, capture_output=True, timeout=4, check=True)
            return json.loads(done.stdout) if done.stdout else {}
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            return {}

    async def permission(self, tool, inputs, context):
        from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny

        ticket = uuid.uuid4().hex
        decision = self.loop.create_future()
        detail = json.dumps(inputs, ensure_ascii=False, indent=2)
        if self.phase != "working" or store.clean(detail) != detail:
            reason = "Midnight could not present this request in full."
            await asyncio.to_thread(deny, self.id, context.tool_use_id, reason)
            return PermissionResultDeny(message=reason)
        self.pending[ticket] = ({"ticket": ticket, "tool": tool, "input": detail,
                                 "agent": context.agent_id}, decision)
        try:
            update = await decision
            if update is not None:
                return PermissionResultAllow(updated_input={**inputs, **update})
            reason = "Permission declined in Midnight."
            await asyncio.to_thread(deny, self.id, context.tool_use_id, reason)
            return PermissionResultDeny(message=reason)
        finally:
            self.pending.pop(ticket, None)

    def start(self, message):
        self.phase = "working"
        self.reply = self.error = ""
        self.turn = asyncio.create_task(self.run_turn(message))

    async def run_turn(self, message):
        from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
        from claude_agent_sdk.types import StreamEvent

        prompt_id = str(uuid.uuid4())

        async def prompt():
            yield {"type": "user", "uuid": prompt_id, "parent_tool_use_id": None,
                   "message": {"role": "user", "content": message}}

        try:
            await self.client.query(prompt())
            async for event in self.client.receive_messages():
                if isinstance(event, StreamEvent) and not event.parent_tool_use_id:
                    delta = event.event.get("delta", {})
                    if delta.get("type") == "text_delta":
                        self.reply += delta["text"]
                elif isinstance(event, AssistantMessage) and not event.parent_tool_use_id:
                    text = "\n".join(b.text for b in event.content if isinstance(b, TextBlock))
                    if text:
                        self.reply = text
                elif isinstance(event, ResultMessage):
                    # An injected background turn can finish between user prompts.
                    ids = event.user_message_uuids
                    last_id = event.user_message_uuid
                    if ids or last_id:
                        matches = prompt_id in (ids or [last_id])
                    else:
                        matches = not event.origin or event.origin["kind"] == "human"
                    if not matches:
                        self.reply = ""
                        continue
                    # The SDK can report a user interruption as an error with
                    # only internal diagnostics. Keep the partial reply instead.
                    if event.is_error and self.phase == "interrupting" and not event.result:
                        if all(line.startswith("[ede_diagnostic]") for line in event.errors or []):
                            break
                    if event.is_error:
                        self.error = store.clean(event.result or event.errors or event.subtype)
                    elif event.result:
                        self.reply = event.result
                    break
            else:
                raise RuntimeError("Claude disconnected. Restart midnight live.")
        except Exception as exc:
            self.error = store.clean(str(exc))
            self.phase = "disconnected"
        finally:
            self.close_requests()
            interrupted = self.phase == "interrupting"
            reply = self.reply or self.error
            if interrupted:
                reply += "\n[Interrupted]"
            try:
                await asyncio.to_thread(finish_turn, self.id, reply, interrupted)
            except Exception as exc:
                self.error = "Could not save turn: " + store.clean(str(exc))
            if self.phase == "working":
                self.phase = "ready"
            self.revision += 1

    async def interrupt(self, replacement):
        try:
            await self.client.interrupt()
            # Drain the interrupted result before sending into this same conversation.
            await asyncio.wait_for(asyncio.shield(self.turn), timeout=30)
            if self.phase == "interrupting":
                if replacement:
                    self.start(replacement)
                else:
                    self.phase = "ready"
        except Exception as exc:
            self.error = store.clean(str(exc) or "Claude did not acknowledge the interruption.")
            self.phase = "disconnected"
        finally:
            self.revision += 1


async def launch(port, browser):
    try:
        from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, HookMatcher
    except ImportError:
        raise RuntimeError("Install Midnight with the live extra: pip install '.[live]'") from None
    if is_too_broad(find_root(Path.cwd())):
        raise RuntimeError("Run midnight live inside a project directory.")

    events = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop")
    live = Live(None)
    options = ClaudeAgentOptions(session_id=live.id, setting_sources=[], permission_mode="default",
                                 system_prompt={"type": "preset", "preset": "claude_code"},
                                 can_use_tool=live.permission, include_partial_messages=True,
                                 hooks={name: [HookMatcher(hooks=[live.capture])] for name in events})
    session = {"session_id": live.id, "cwd": str(Path.cwd())}
    server, link = make_server(port, live)
    session_started = False
    try:
        async with ClaudeSDKClient(options=options) as client:
            live.client = client
            await asyncio.to_thread(record, dict(session, hook_event_name="SessionStart"))
            session_started = True
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                print(f"Live Claude: {link}\nPress Ctrl+C to close the session.", flush=True)
                if browser:
                    webbrowser.open(link)
                await asyncio.Event().wait()
            finally:
                await asyncio.to_thread(server.shutdown)
                live.close_requests()
                tasks = [task for task in (live.change, live.turn) if task and not task.done()]
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        server.server_close()
        if session_started:
            await asyncio.to_thread(record, dict(session, hook_event_name="SessionEnd"))
