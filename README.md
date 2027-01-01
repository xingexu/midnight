# midnight

**don't let your agents go dark.**

you know when claude code has been going for 30 steps, everything looks fine, and then your tests are broken and you have no idea when it happened?

midnight records the whole session. it finds the exact step that broke your tests, and lets you go back to right before it. your own edits stay put.

midnight is free. your timeline stays on your computer. claude sends prompts and context to your model provider.

**before recording** · Midnight saves file contents, tool inputs, prompts and results in `~/.midnight`. Snapshots skip project gitignored files, files over 20 MiB and patterns in `.midnightignore`. Text masking is best effort. Snapshots contain raw bytes. No telemetry. [What gets recorded and how to delete it](https://github.com/xingexu/midnight/blob/main/docs/privacy.md)

## try it

Midnight supports macOS and Linux with Python 3.10+ and Git. Native Windows is unsupported. WSL users can try the Linux instructions inside one distribution, including Claude Code and the project. WSL is untested. install it with [pipx](https://pipx.pypa.io):

```bash
pipx install git+https://github.com/xingexu/midnight
```

Try the browser demo without Claude or an API key:

```bash
midnight demo --open
```

Click **Find the step** to trace a broken checkout total. Review the diff, preview the rewind, then run the tests again. The scripted shop and its timeline live in a temporary folder until you stop the server with Ctrl+C. Your own projects stay out of the demo.

To keep a copy and try it in the terminal:

```bash
midnight demo ~/midnight-demo
cd ~/midnight-demo
midnight blame --test "python3 -m unittest -q"
```

and it tells you who did it:

```
step 5 broke the tests: bash ./scripts/tidy.sh
```

![Midnight demo and blame](docs/demo.gif)

want to see it as a timeline? run `midnight open`.

## use it on your own stuff

```bash
cd your-project
midnight install
midnight doctor
```

Installation updates only `.claude/settings.local.json` by default and takes the first snapshot, which can take a while on a large project. Add `.midnightignore` first if you have private folders. Keep this file out of commits. Repeat the command after moving your Python environment.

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
| `midnight doctor` | check prerequisites and hook wiring |
| `midnight report-bug` | print diagnostics to review before sharing |
| `midnight forget --all` | delete recorded data for all projects after confirmation |
| `midnight forget <session>` | delete a session |
| `midnight uninstall` | stop recording |

want it on for every project? `midnight install --everywhere`.

## interrupt claude mid-prompt

for a new conversation you can control directly, install the optional live mode and run it in your project:

```bash
pipx install --force 'midnight-agents[live] @ git+https://github.com/xingexu/midnight'
midnight live
```

this opens a local dashboard and starts a fresh claude agent sdk session. it uses the sdk's authentication (for example, an `ANTHROPIC_API_KEY` in your environment) and normal claude usage charges apply. live mode uses its own recording hooks and the sdk's default permission mode. it skips user, project and local claude settings.

- **send** a prompt and watch the reply stream in. pick a previous prompt in the timeline to read its response.
- **interrupt & redirect** stops the current turn and sends your new instruction in the same conversation. **stop turn** interrupts without sending anything else. changes already made stay on disk.
- when claude requests permission, review the tool and inputs and choose **allow once** or **deny**. midnight declines requests it can't display in full, including inputs that trigger secret masking or exceed 8,000 characters.
- **reference step** inserts a step summary into your draft for you to edit before sending.

filter open sessions by project, path, session id, prompt title or running tool. press escape in the filter to clear it. **review requests** jumps back to pending live permissions and questions from any session.

Use **Compare steps** to see the net changes between two recorded snapshots. Choose the session start or any completed step on each side. Select a file to inspect its diff, or swap the steps to reverse the comparison. The file list flags changes that included edits outside Claude.

press `/` from the timeline to search commands, file paths, prompts, replies and subagent ids. type `#12` to find step 12. enter and shift+enter cycle through matches. escape clears the search. **next failure** cycles through failed tools and failing snapshots, and **latest step** takes you back to the end.

keep the terminal running. ctrl+c closes the session. use the link from that terminal for live controls.

## steer an existing session

run `midnight open` and pick an open session by project and session id. the cards refresh every three seconds and show running tools and recent activity. an open session can be idle.

After **Find the step** confirms a regression, click **Draft a fix**. Review the test command, failure output and diff excerpt. **Add to draft** appends the text to the selected session without sending it. **Copy prompt** also works for ended sessions and the demo. Check excerpts for sensitive content before sharing.

type a new direction and click **Queue redirect**. you can cancel it until the next main-agent hook picks it up.

- before a tool starts, midnight blocks that call and gives claude your instruction.
- if a tool is already running, it can finish. midnight adds your instruction to the result.
- if claude is finishing its turn, midnight asks it to continue with your instruction. if it's already idle, the redirect waits for your next prompt.

subagents have their own labels in the timeline. only the main agent gets redirects. “sent to hook” means midnight returned the instruction to claude code. check the next steps to see how claude responded. midnight stores the latest redirect locally and expires pending instructions when the session ends.

## doesn't claude code already have rewind?

yep, and it's good. but [its docs](https://code.claude.com/docs/en/checkpointing) say it misses most changes made by shell commands and subagents, and going back can wipe out edits you made yourself.

midnight takes a snapshot of the project around every step, so it catches those too. and if you touched a file, it leaves that file alone.

there are other tools that record sessions, like [rewindx](https://pypi.org/project/rewindx/). midnight is mostly about finding the step that broke things.

## how it works

- **recording:** it saves a snapshot before and after each step in `~/.midnight`. it never touches your own git history.
- **finding the bad step:** it runs your tests on old versions of your project, cutting the search in half each time. 100 changes takes about 11 test runs, not 100. this happens in a temporary copy, not your real folder.
- **flaky tests:** it double checks before blaming anything. if the answer changes, it tells you the tests might be flaky.
- **going back:** it only puts back files the agent changed. if you edited one of them too, it keeps yours and tells you.

## FAQ

**Why is my timeline empty?** Run `midnight doctor` from the project, fix any missing prerequisites, and start a fresh Claude Code session. If you installed in a virtual environment, activate it first. Only Claude Code is supported. Check that your organization allows hooks.

**What if a recorder stalls?** Installed hooks stop waiting after about two seconds. Claude can continue, but the timeline may have a gap. Run `midnight report-bug` for recent error categories. Rerun `midnight install` to refresh older hook commands.

**What does rewind change?** It previews files to restore, remove and keep from the selected step onward. Confirm to apply. Use `midnight undo` to preview and reverse the latest rewind. Stop the agent and save your work first. An edit you make during a shell command can be attributed to the agent.

**Can I undo an email or database update?** Rewind only handles project files. Blame can reach any database your test command uses.

**What should I exclude?** Put private paths such as `secrets/` in `.midnightignore` before recording. [Privacy guide](docs/privacy.md)

**Why does the price differ from my bill?** Prices are estimates and exclude subagents.

**How do I get help?** Review `midnight report-bug` and include its JSON with a [bug report](https://github.com/xingexu/midnight/issues/new?template=bug.md).

## want to help?

```bash
git clone https://github.com/xingexu/midnight
cd midnight
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,live]'
.venv/bin/pytest
```

mit license, so use it however you like. just keep the license note.

## preview the homepage

run `python3 -m http.server 3000 --bind 127.0.0.1 --directory site` from this checkout and visit http://127.0.0.1:3000.

the homepage renders an [Unsplash photograph of the Toronto skyline](https://images.unsplash.com/photo-1507992781348-310259076fe0) as ASCII characters. the [Unsplash license](https://unsplash.com/license) covers the photograph.
