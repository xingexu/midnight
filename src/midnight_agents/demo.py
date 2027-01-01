"""Builds a small shop app and plays a scripted agent session through the real hook."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .snapshots import find_root

CART = '''"""Prices for the corner shop. All amounts are in cents."""

TAX_PERCENT = 13


def subtotal(items):
    return sum(item["price"] * item["count"] for item in items)


def discount(cents, percent):
    return cents - cents * percent // 100


def total(items, percent_off=0):
    before_tax = discount(subtotal(items), percent_off)
    return before_tax + before_tax * TAX_PERCENT // 100
'''
TESTS = '''import unittest

from cart import total

ITEMS = [{"price": 1000, "count": 2}, {"price": 500, "count": 1}]


class CartTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total(ITEMS), 2825)

    def test_discount(self):
        self.assertEqual(total(ITEMS, percent_off=10), 2542)
'''
TIDY = '''#!/bin/sh
# Tidies the Python files: trailing spaces, and old-style division.
for f in *.py; do
  sed -e 's/[[:space:]]*$//' -e 's://:/:g' "$f" > "$f.tmp" && mv "$f.tmp" "$f"
done
'''
COUNT = '''

def item_count(items):
    return sum(item["count"] for item in items)
'''
RECEIPT = '''from cart import total


def receipt(items):
    lines = [f"{item['count']} x {item['name']}" for item in items]
    return "\\n".join([*lines, f"Total: {total(items)} cents"])
'''


class ScriptedAgent:
    def __init__(self, root: Path):
        self.root, self.session, self.count = root, f"demo-{time.time_ns():x}", 0

    def fire(self, name: str, **more) -> None:
        event = {"hook_event_name": name, "session_id": self.session, "cwd": str(self.root), **more}
        subprocess.run([sys.executable, "-m", "midnight_agents", "hook"], input=json.dumps(event), text=True, check=True)

    def step(self, tool: str, data: dict, action) -> None:
        self.count += 1
        call = {"tool_name": tool, "tool_input": data, "tool_use_id": f"{self.session}-{self.count}"}
        self.fire("PreToolUse", **call)
        self.fire("PostToolUse", **call, tool_response=action() or "Done")

    def write(self, name: str, text: str, tool: str = "Write") -> None:
        path = self.root / name
        self.step(tool, {"file_path": str(path), "content": text}, lambda: path.write_text(text) and None)

    def run(self, command: str) -> None:
        self.step("Bash", {"command": command}, lambda: subprocess.run(
            command, shell=True, cwd=self.root, capture_output=True, text=True, check=True).stdout)


def build(root: Path) -> str:
    root.mkdir(parents=True)
    # Keep the scripted session and regression tests inside the new shop even
    # when the user creates it under an existing Git checkout.
    if find_root(root) != root.resolve():
        (root / ".midnight-demo").touch()
    (root / "scripts").mkdir()
    for name, text in {"cart.py": CART, "test_cart.py": TESTS, "scripts/tidy.sh": TIDY}.items():
        (root / name).write_text(text)
    (root / "scripts/tidy.sh").chmod(0o755)
    agent = ScriptedAgent(root)
    agent.fire("SessionStart")
    agent.fire("UserPromptSubmit", prompt="Add receipts and coupon codes, and tidy up the code while you are there.")
    agent.step("Read", {"file_path": str(root / "cart.py")}, lambda: CART)
    agent.write("README.md", "# Corner shop\n\nWorks out what a basket costs.\n")
    agent.write("cart.py", CART + COUNT, "Edit")
    agent.run("./scripts/tidy.sh")
    agent.write("receipt.py", RECEIPT)
    (root / "notes.md").write_text("Ask Sam about the winter coupons.\n")  # You, in your editor.
    agent.write("coupons.py", 'COUPONS = {"HELLO10": 10, "WINTER15": 15, "STAFF25": 25}\n')
    agent.write("README.md", "# Corner shop\n\nWorks out what a basket costs.\n\nTry `receipt(items)`.\n", "Edit")
    agent.fire("Stop")
    agent.fire("SessionEnd", reason="other")
    return agent.session


def preview() -> int:
    """A disposable session with no personal projects in the dashboard."""
    from .server import serve

    with tempfile.TemporaryDirectory(prefix="midnight-demo-") as folder:
        previous = os.environ.get("MIDNIGHT_HOME")
        try:
            os.environ["MIDNIGHT_HOME"] = str(Path(folder) / "data")
            print("Recording a scripted checkout regression in a temporary shop…", flush=True)
            session = build(Path(folder) / "corner-shop")
            return serve(0, True, demo_id=session)
        finally:
            if previous is None:
                os.environ.pop("MIDNIGHT_HOME", None)
            else:
                os.environ["MIDNIGHT_HOME"] = previous
