---
name: screen-memory
description: "Use this skill when the user wants YanZhiTi to incorporate 'what I was recently doing on screen / saying in the mic' — personal activity memory. It treats a locally running ScreenPIPE (https://github.com/mediar-ai/screenpipe) 24/7 screen+audio capture as an external data source, pulling accessibility tree, OCR and whisper transcripts from its local SQLite/API into proactive memory, without uploading any screenshot to the cloud."
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🧠"
    requires: {}
---
# Screen Memory (ScreenPIPE data source)

Wire ScreenPIPE's local-first personal activity recording into YanZhiTi proactive
memory. ScreenPIPE captures screen + mic 24/7 locally and emits a unified temporal
memory: `(timestamp, app, window, ocr_text, a11y_tree, audio_transcript)` in a
local SQLite DB.

YanZhiTi does NOT re-implement capture — it is a **consumer** of ScreenPIPE's local
data, borrowing its mature capture pipeline while keeping data local-first (privacy
friendly).

## Prerequisites

- ScreenPIPE installed & running: `https://github.com/mediar-ai/screenpipe`
  (`brew install screenpipe` or desktop app; serves API on `localhost:3030` and
  stores DB at `~/.screenpipe/db.sqlite`).
- When not installed/running, this skill degrades safely: the script returns a
  clear error and nothing is sent externally.

## Capabilities

1. **Search recent context**: `search` — keyword search across a11y/OCR/transcript.
2. **Timeline回顾**: `timeline` — recent N minutes of screen activity snippets.
3. **Status check**: `status` — confirm ScreenPIPE is online.

## Usage (call the script via execute_shell_command)

Check online first:

```bash
python "skills/screen-memory-en/scripts/screenpipe_client.py" status
```

Search last 2h for "meeting":

```bash
python "skills/screen-memory-en/scripts/screenpipe_client.py" search \
  --query "meeting" --since-minutes 120 --limit 10
```

Or use ScreenPIPE local HTTP API (requires running service):

```bash
python "skills/screen-memory-en/scripts/screenpipe_client.py" search \
  --query "meeting" --use-api
```

Timeline of last 1h:

```bash
python "skills/screen-memory-en/scripts/screenpipe_client.py" timeline \
  --since-minutes 60 --limit 20
```

## Feed proactive memory

Pull results can be injected via `proactive_responder`: use `timeline` output as
evidence of "user's current context" when generating proactive reminders/summaries.
Typical flow:

1. Call `timeline` for recent snippets.
2. Summarize `app`/`window`/`text` and write into the workspace memory dir
   (ReMe `daily_dir` / `watch_dirs`) so later retrieval naturally includes screen
   context.
3. Tell the user: screen data stays fully local; YanZhiTi only reads it locally.

## Security & privacy

- Read-only against local SQLite/API by default; never uploads screenshots/text.
- Screen memory is highly sensitive: only read when the user explicitly asks to
  "use what I was recently doing".
- Under strict privacy mode (e.g. `macos_sandbox` enabled, or user declared no
  screen capture), do NOT call this skill; state the limitation instead.
- Redact obvious sensitive OCR (password fields, banking windows) before writing
  to memory.
