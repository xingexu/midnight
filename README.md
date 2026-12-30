# Midnight

**Don't let your agents go dark.**

Your AI agent broke something 30 steps ago. Find the exact step, and undo it.

Midnight records Claude Code while it works. When your tests fail, it runs them against past versions of your project and names the step that broke them. Then you can go back to just before it without losing your own edits.

Everything stays on your computer.

## Try it in a minute

Needs Python 3.10+, git, and macOS or Linux. Install it with [pipx](https://pipx.pypa.io):

```bash
pipx install git+https://github.com/xingexu/midnight
```

Then:

```bash
midnight demo ~/midnight-demo
cd ~/midnight-demo
midnight blame --test "python3 -m unittest -q"
```

The demo is a small shop app with a scripted agent session, so you don't need Claude for it. A cleanup script in the middle quietly breaks the prices:

```
  step 9    fail
  start     pass
  step 5    fail
  step 3    pass
  step 4    pass

Step 5 broke the tests: Bash ./scripts/tidy.sh
```

Run `midnight open` to see the same thing as a timeline.

## Use it on your project

```bash
cd your-project
midnight install
```

Start a new Claude Code session and work as usual. Then:

| Command | What it does |
|---|---|
| `midnight open` | Opens the timeline in your browser |
| `midnight blame --test "npm test"` | Finds the step that broke your tests |
| `midnight show 12` | Shows what step 12 changed |
| `midnight rewind 12` | Goes back to just before step 12, after asking |
| `midnight undo` | Undoes the last rewind |
| `midnight log`, `midnight sessions` | Lists steps, lists sessions |
| `midnight forget ID` | Deletes a recorded session |
| `midnight uninstall` | Stops recording |

`install` adds hooks to `.claude/settings.local.json` in the project. Use `--everywhere` to record all projects.

## How it differs from Claude Code's own rewind

[Claude Code's checkpoints](https://code.claude.com/docs/en/checkpointing) track edits made with its file tools. By their own documentation they miss most changes made by shell commands and subagents, and restoring can discard edits you made yourself. Midnight snapshots the whole project around each step, so it sees those too, and it leaves alone any file you edited.

Other tools also record and replay agent sessions, such as [rewindx](https://pypi.org/project/rewindx/). The focus here is finding the step that broke your tests.

## How it works

- **Recording.** Hooks fire before and after each step. Each one stores a snapshot in a separate git store under `~/.midnight`. Your own `.git` is never touched.
- **Credit.** A change that no running step can explain is recorded as made outside the agent, usually by you.
- **Finding the step.** It searches by halves, so 100 changes take about 7 test runs, plus 2 to confirm. If the confirmation disagrees, it says the tests may be flaky and blames nobody.
- **Rewinding.** Only files the agent changed are put back. Files you also edited since then are kept and listed. A rewind is itself a step, so it can be undone.

## Limits

- Claude Code only, and no Windows yet.
- Files ignored by git are not recorded, nor are `.env` files, common key files, or files over 20 MB when recording first starts.
- Likely secrets in commands and output are hidden, but this is pattern matching and can miss some. Treat `~/.midnight` as private.
- If you save a file while a shell command is running, that change is credited to the command.
- Rewinding undoes everything the agent did from that step on. It can't yet undo one step alone.
- It can't undo things outside the project, such as a database change or a sent request.
- Tests run in a temporary copy that borrows your `node_modules` or `.venv`. Tests that need other ignored files, or a database, use whatever your command points them at.
- Costs are estimates from list prices and leave out subagents. They come from Claude Code's transcript, whose format can change.

## Development

```bash
git clone https://github.com/xingexu/midnight
cd midnight
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

MIT licensed.
