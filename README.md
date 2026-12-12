# This is a fork

This repository is my personal fork of [Resume Matcher](https://github.com/srbhr/Resume-Matcher)
(upstream: `srbhr/Resume-Matcher`). All my chnages lives on the `cmd-controle` branch.

It tracks upstream `main` and keeps a small set of local changes on top.
Installation, architecture, deployment and contribution docs are unchanged and
live in the upstream README below, or at
[resumematcher.fyi](https://resumematcher.fyi/).

## What is different in this fork

- **The editor keeps line breaks.** Pressing Enter in the rich text editor
  inserts a hard break, `<br>` survives HTML sanitizing, and summaries, education
  entries and custom text sections render line breaks instead of collapsing them.
- **Bullet lists render as lists.** Custom string lists and languages in the
  two-column resume layouts are shown as bullets, and the list editor preserves
  newlines while you type.
- **Local LLMs can take up to 30 minutes.** The backend and frontend timeouts are
  raised together and can be set from the CLI (`--timeout`) instead of editing
  files by hand.
- **A `resume-matcher` CLI.** One command starts the app, installs dependencies,
  updates from upstream, rolls back to a snapshot and configures the AI timeout.

## The `resume-matcher` command

[`scripts/resume-matcher.py`](scripts/resume-matcher.py) wraps the development
workflow. Launchers are included for POSIX shells
([`scripts/resume-matcher`](scripts/resume-matcher)) and Windows
([`scripts/resume-matcher.cmd`](scripts/resume-matcher.cmd)). It needs
Python 3.9+, Node.js (the version in `apps/frontend/package.json`), `uv` and
`npm`.

### Add it to your PATH

Linux / macOS (zsh or bash):

```sh
export PATH="</path/to/Resume-Matcher>/scripts:$PATH"
```

Windows (PowerShell, persists for the current user):

```powershell
setx PATH "$env:PATH;C:<\path\to\Resume-Matcher>\scripts"
```

Then reopen the terminal.

### Usage

| Command | What it does |
| --- | --- |
| `resume-matcher` | Install missing dependencies, start backend (`:8000`) and frontend, stop both on Ctrl+C. |
| `resume-matcher --logs` | Same, and stream both logs to the terminal. |
| `resume-matcher --timeout 20` | Allow AI operations to run for up to 20 minutes (1–30), then start. |
| `resume-matcher --update` | Fetch `upstream`, snapshot the current branch, fast-forward `main`, rebase the current branch onto `upstream/main`, reinstall dependencies. |
| `resume-matcher --rollback` | Restore the newest snapshot (asks for confirmation). |
| `resume-matcher --rollback 20261211` | Restore a snapshot by timestamp or unique name fragment. |
| `resume-matcher --rollback --yes` | Restore without the prompt. |
| `resume-matcher --backups` | List snapshots, newest first. |
| `resume-matcher --port 3002` | Start the frontend on another port (keep `FRONTEND_BASE_URL` in sync). |
| `resume-matcher --no-sync` | Skip the dependency check when starting. |

`--update` refuses to run with uncommitted changes. Every update creates a
snapshot branch named `rm-backup/<timestamp>/<branch>`; `--rollback` checks that
branch out, resets it to the snapshot, and reinstalls the dependencies.

### Timeout

`--timeout <minutes>` writes the same limit to the layers that must agree:

- `apps/backend/.env`: `REQUEST_TIMEOUT_SECONDS` and `LOCAL_LLM_TIMEOUT_SECONDS`
- `apps/frontend/.env.local`: `NEXT_PUBLIC_REQUEST_TIMEOUT_MS`

The valid range is 1–30 minutes. A running dev server must be restarted to pick
up the frontend value; when you don't pass `--update` or `--rollback`, the script
starts it for you.

### Environment overrides

- `RM_ROOT` — repository path (defaults to the folder containing `scripts/`).
- `RM_LOG_DIR` — where `resume-matcher-backend.log` and
  `resume-matcher-frontend.log` are written.
