import subprocess

from midnight_agents.blame import blame
from midnight_agents.demo import build
from midnight_agents.rewind import rewind


def test_the_demo_story_works_through_the_real_hook(tmp_path, monkeypatch):
    monkeypatch.setenv("MIDNIGHT_HOME", str(tmp_path / "data"))
    subprocess.run(["git", "init", "--quiet"], cwd=tmp_path, check=True)
    root = (tmp_path / "shop").resolve()
    session = build(root)
    subprocess.run(["git", "add", "shop"], cwd=tmp_path, check=True)
    tracked = subprocess.check_output(["git", "ls-files"], cwd=tmp_path, text=True)
    assert "shop/cart.py" in tracked.splitlines()
    found = blame(session, "python3 -m unittest -q")
    assert (found.kind, found.step) == ("broke", 5)
    done = rewind(session, found.step, apply=True)
    assert "//" in (root / "cart.py").read_text() and "item_count" in (root / "cart.py").read_text()
    assert "coupons.py" in done.remove and (root / "notes.md").exists()
