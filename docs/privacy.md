# What Midnight records

Midnight stores its SQLite timeline, Git snapshot objects and error log in
`~/.midnight` (or `MIDNIGHT_HOME`). Keep this directory private, including in
backups. The dashboard listens on loopback. Its link grants access to local
controls. Midnight sends no telemetry. Claude sends prompts and context to
your model provider.

## Before installing hooks

- Snapshots contain **actual file bytes**, including uncommitted and untracked
  files. They are neither redacted nor encrypted by Midnight.
- `midnight install` takes the first snapshot right away. Add `.midnightignore`
  before running it.
- Each snapshot skips files excluded by project gitignore rules, common dependency
  directories, files it has no permission to read, local Claude settings, `.env` and `.env.*`, common key files and files
  larger than 20 MiB. Global Git excludes and your repository's private
  `.git/info/exclude` belong to a separate Git store.
- Add a plain `.midnightignore` at the project root. Use one Git ignore pattern
  per line. Lines beginning with `!` are ignored. Example:

  ```gitignore
  secrets/
  /private-data/
  *.sqlite
  ```

- The timeline includes session and agent IDs, project and transcript paths,
  prompts, tool arguments, results, failure messages, live replies, redirect
  text, file changes, test commands and test results. Midnight reads Claude's
  transcript for cost estimates. It attempts to mask common secrets in text.
  Direct excluded file operations omit tool payloads. Shell commands, prompts,
  replies and multi-file tool output can still contain sensitive material.
  Exclusions affect future snapshots. Earlier copies remain in history.
- Blame executes your command in a temporary project copy with access to your
  environment, linked dependency directories, databases and network. Use trusted
  commands and test resources.

## Remove data

Stop Claude sessions and dashboards first. Run `midnight uninstall` for the project
or `midnight uninstall --everywhere` for global hooks. New events can start
recording again while hooks remain installed.

`midnight forget SESSION_ID` removes that timeline. Snapshots can be shared across
sessions in a project and stay until its last session is removed.
`midnight forget --all` asks you to type DELETE before removing all projects'
recordings, snapshots, test history and diagnostic logs. Project files, backups
and Claude's own transcripts are separate. This is ordinary filesystem deletion.

`midnight report-bug` prints versions, OS, boolean setup checks and up to ten
timestamped error categories. Review it before sharing. It never uploads a report.
