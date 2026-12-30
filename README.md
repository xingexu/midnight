# midnight

**don't let your agents go dark.**

you know when claude code has been going for 30 steps, everything looks fine, and then your tests are broken and you have no idea when it happened?

midnight records the whole session. it finds the exact step that broke your tests, and lets you go back to right before it. your own edits stay put.

it's free, and everything stays on your computer.

## try it

you need python 3.10 or newer, git, and a mac or linux machine. install it with [pipx](https://pipx.pypa.io):

```bash
pipx install git+https://github.com/xingexu/midnight
```

there's a little demo, and you don't need claude for it. it's a tiny shop app where a cleanup script quietly messes up the prices:

```bash
midnight demo ~/midnight-demo
cd ~/midnight-demo
midnight blame --test "python3 -m unittest -q"
```

and it tells you who did it:

```
step 5 broke the tests: bash ./scripts/tidy.sh
```

want to see it as a timeline? run `midnight open`.

## use it on your own stuff

```bash
cd your-project
midnight install
```

start a new claude code session and work like you normally do. when something breaks:

| run this | and it will |
|---|---|
| `midnight open` | show the timeline in your browser |
| `midnight blame --test "npm test"` | find the step that broke your tests |
| `midnight show 12` | show what step 12 changed |
| `midnight rewind 12` | go back to right before step 12 (it asks first) |
| `midnight undo` | take back the last rewind |
| `midnight log` | list every step |
| `midnight sessions` | list your sessions |
| `midnight forget <session>` | delete a session |
| `midnight uninstall` | stop recording |

want it on for every project? `midnight install --everywhere`.

## doesn't claude code already have rewind?

yep, and it's good. but [its docs](https://code.claude.com/docs/en/checkpointing) say it misses most changes made by shell commands and subagents, and going back can wipe out edits you made yourself.

midnight takes a snapshot of the project around every step, so it catches those too. and if you touched a file, it leaves that file alone.

there are other tools that record sessions, like [rewindx](https://pypi.org/project/rewindx/). midnight is mostly about finding the step that broke things.

## how it works

- **recording:** it saves a snapshot before and after each step in `~/.midnight`. it never touches your own git history.
- **finding the bad step:** it runs your tests on old versions of your project, cutting the search in half each time. 100 changes takes about 11 test runs, not 100. this happens in a temporary copy, not your real folder.
- **flaky tests:** it double checks before blaming anything. if the answer changes, it tells you the tests might be flaky.
- **going back:** it only puts back files the agent changed. if you edited one of them too, it keeps yours and tells you.

## stuff to know

- it only works with claude code for now. no windows yet.
- rewinding undoes everything the agent did from that step on, not just that one step.
- it can't undo things outside your project, like a database change or an email that got sent.
- if you save a file while the agent is running a shell command, midnight thinks the agent did it. rewinding could undo that edit.
- it skips files git ignores, `.env` files, common key files, and anything over 20 mb when recording first starts.
- it tries to hide passwords and keys, but it can miss some. keep `~/.midnight` private.
- tests that need a database will use whatever database your command points to, so be careful with that.
- costs are estimates, and they don't count subagents.

## want to help?

```bash
git clone https://github.com/xingexu/midnight
cd midnight
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

mit license, so use it however you like. just keep the license note.
