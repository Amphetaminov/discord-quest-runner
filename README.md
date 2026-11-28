# Discord Quest Runner (GUI + CLI)

Lightweight, zero-dependency Python tool (GUI & CLI) to automate Discord Quests (`PLAY_ON_DESKTOP`, `WATCH_VIDEO`, `WATCH_VIDEO_ON_MOBILE`, `PLAY_ACTIVITY`).

> [!WARNING]
> **Disclaimer:** Using automation on Discord may violate Discord's Terms of Service and can result in quest restrictions or account penalties. Use at your own risk.

## Features

- **Zero external dependencies** — uses only the Python standard library (`tkinter`, `urllib`, `threading`).
- **Dark-mode GUI (`quest_gui.py`)**:
  - Masked token input (optional local-only `token.txt`).
  - Dynamic quest list with checkboxes, task type, and live progress.
  - **Sequential** (safer) and **Parallel** (~15 min total) execution modes.
  - Live timestamped logs and Stop button.
- **CLI (`quest_runner.py`)** — interactive terminal mode.
- **Protocol details**:
  - Supports both `task_config_v2` and legacy `task_config`.
  - Filters out expired and already-completed quests.
  - Synthesizes 146-byte `executable_fingerprint` payloads and normalized 2-segment `executable_path` for `PLAY_ON_DESKTOP`.
  - Checks `quest_access_suspended_until` before running.

## Requirements

- Python 3.10+ (with `tkinter` included in standard Windows/macOS Python installers).

## Usage

### GUI
```bash
python quest_gui.py
```

### CLI
```bash
python quest_runner.py
```

## Limitations

- `STREAM_ON_DESKTOP` (when no alternative task is offered) and `ACHIEVEMENT_IN_GAME` are not supported via API-only automation and are automatically skipped.
