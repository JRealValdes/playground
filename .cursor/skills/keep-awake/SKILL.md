---
name: keep-awake
description: >-
  Keeps the Windows PC awake with this repo's `uv run keep-awake` CLI
  (SetThreadExecutionState). Use when the user asks to keep the computer
  awake/alive, prevent sleep/suspend, or stay on for a duration (minutes,
  hours, or until cancelled).
---

# Keep awake

Prevent Windows sleep with this repo's tool. Do **not** invent ad-hoc
PowerShell/`SetThreadExecutionState` scripts.

## Command

From the repo root:

```bash
uv run keep-awake --duration <MINUTES>
```

`--duration` is in **minutes**. Convert user time first (e.g. 3.5 h → `210`).

| Request | Command |
|---------|---------|
| Default (60 min) | `uv run keep-awake` |
| N minutes | `uv run keep-awake --duration N` |
| Until cancelled | `uv run keep-awake --duration 0` |
| Allow display off | add `--allow-display-off` |
| Custom refresh | `--interval SECONDS` (default 30) |

## Agent workflow

1. Convert the requested duration to minutes (use `0` only if they want indefinite).
2. Start in the **background** so the session can outlive the chat turn:
   `uv run keep-awake --duration <MINUTES>`
3. Confirm briefly: duration, until what clock time if known, and how to stop (Ctrl+C in that terminal).
4. To stop early: terminate that background process; do not leave a custom keep-alive running.

## Do not

- Roll your own sleep-prevention one-liners
- Change `powercfg` standby timeouts for a temporary request
- Use `lid-awake` for this (tray app for closed-lid sessions, different tool)
