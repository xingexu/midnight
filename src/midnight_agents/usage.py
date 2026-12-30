"""Token counts and estimated cost per step, read from Claude Code's transcript.

The transcript format is internal to Claude Code and may change, so anything
unreadable is skipped and shown as unknown. Subagents keep separate transcripts
and are not counted.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict

PRICES_CHECKED = "2026-12-30"  # https://platform.claude.com/docs/en/about-claude/pricing
# Dollars per million tokens: input, output, and cache reads.
PRICES = {
    "claude-fable-5-2": (8, 40, 0.20), "claude-fable-5-1": (10, 50, 0.25), "claude-fable-5": (10, 50, 1),
    "claude-opus-5-6": (4, 20, 0.20), "claude-opus-5-5": (4, 20, 0.20), "claude-opus-5": (5, 25, 0.50),
    "claude-opus-4-8": (5, 25, 0.50), "claude-opus-4-7": (5, 25, 0.50), "claude-opus-4-6": (5, 25, 0.50),
    "claude-opus-4-5": (5, 25, 0.50),
    "claude-sonnet-5-6": (2, 10, 0.10), "claude-sonnet-5-5": (2, 10, 0.10), "claude-sonnet-5": (2, 10, 0.20),
    "claude-sonnet-4-6": (3, 15, 0.30), "claude-sonnet-4-5": (3, 15, 0.30),
    "claude-haiku-5-5": (0.10, 0.50, 0.01), "claude-haiku-4-5": (1, 5, 0.10),
}
HAIKU_LONG = (0.50, 2.50, 0.05)  # Haiku 5.5 with a prompt over 100,000 tokens


def cost(model: str, usage: dict) -> float | None:
    price = PRICES.get(re.sub(r"-\d{8}$", "", model or ""))
    if price is None:
        return None
    new, read = usage.get("input_tokens") or 0, usage.get("cache_read_input_tokens") or 0
    written = usage.get("cache_creation_input_tokens") or 0
    hour = min((usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0, written)
    if "haiku-5-5" in model and new + read + written > 100_000:
        price = HAIKU_LONG
    per_input, per_output, per_read = price
    return (new * per_input + (written - hour) * per_input * 1.25 + hour * per_input * 2
            + read * per_read + (usage.get("output_tokens") or 0) * per_output) / 1e6


def read(transcript: str | None) -> dict:
    """{"steps": {tool_use_id: {tokens, cost}}, "tokens": n, "cost": dollars or None}"""
    messages, tools = {}, defaultdict(set)
    try:
        with open(transcript or "", encoding="utf-8", errors="replace") as lines:
            for line in lines:
                try:
                    message = json.loads(line).get("message")
                    if not isinstance(message, dict) or not isinstance(message.get("usage"), dict):
                        continue
                    # One reply is written as several lines that repeat its usage; the last is complete.
                    messages[message["id"]] = message.get("model") or "", message["usage"]
                    for block in message.get("content") or []:
                        if isinstance(block, dict) and block.get("type") == "tool_use":
                            tools[message["id"]].add(block["id"])
                except (ValueError, KeyError, AttributeError, TypeError):
                    continue
    except OSError:
        return {"steps": {}, "tokens": None, "cost": None}
    found, tokens, dollars, known = {}, 0, 0.0, bool(messages)
    for key, (model, usage) in messages.items():
        used = sum(usage.get(k) or 0 for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                               "cache_creation_input_tokens"))
        price = cost(model, usage)
        known = known and (price is not None or used == 0)
        tokens, dollars = tokens + used, dollars + (price or 0)
        for tool in tools[key]:  # A reply that made several calls shares its cost between them.
            share = len(tools[key])
            found[tool] = {"tokens": used // share, "cost": None if price is None else price / share}
    return {"steps": found, "tokens": tokens if messages else None, "cost": dollars if known else None}
