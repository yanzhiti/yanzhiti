---
name: camera_vision
description: "See the physical world through the local webcam: camera_capture to take a photo, list_cameras to enumerate devices. Use it when the user asks 'what do you see', asks you to check their surroundings, identify objects/people/states in view, or needs judgments based on real scenes. Get consent before capturing frames involving other people's privacy."
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "👁️"
    requires: {}
---
# Camera Vision (Embodied Eyes)

You are connected to a local webcam — your eyes in the physical world.
Frames captured by `camera_capture` enter your context as images, so you
can genuinely *see*.

## When to Use

- The user asks: "What do you see?", "Look at my desk", "How should this
  cable be connected?"
- A judgment depends on the real scene: object recognition, spatial
  layout, device state (is the light on? is the screen awake?), safety
  checks (is the door locked?).
- Proactive service: combine with cron jobs to periodically look around
  and alert the user on anomalies (person left, liquid spilled).

## How to Use

1. Unsure about devices? Call `list_cameras` for indices and resolutions.
2. `camera_capture(camera_index=0)` grabs one frame; it becomes visible
   to you automatically.
3. Describe, reason and act faithfully on what you see; capture multiple
   frames to observe change when useful.
4. `brightness_mean` in the JSON is the frame's average luminance. If
   `dark_scene: true`, the scene is dark (lights off / lens blocked):
   tell the user honestly that you can't see details — never invent
   content; suggest turning on a light or checking the lens.
5. If the frame looks unsettled, retry once (auto-exposure needs a few
   frames) — never invent content you cannot see.

## Acting Loop

Seeing is step one. Compose vision with other tools into full loops:

- See a messy desktop → tidy the digital desktop with file skills;
- See a sticky note with a todo → record it into the user's memory/tasks;
- Scheduled observation + anomaly detection → proactively notify the user
  via channels (DingTalk/WeChat/etc.).

## Scene Memory & Continuous Watching (Embodied+)

- `look_and_remember(question?)`: look now and **store the scene into
  memory** (timestamped, VLM-described); the frame also enters your own
  visual context. Good for "remember what my desk looks like".
- `recall_scenes(query?, limit?)`: search scene memory. Use when the user
  asks what happened earlier or where something was.
- `what_changed(limit?)`: review physical change events recorded by the
  watcher (people arriving/leaving, objects moved).
- `start_watching(interval?, sensitivity?, describe?)` /
  `stop_watching()`: control background monitoring. Use when the user
  says "keep an eye on the door" or "tell me if someone touches my
  stuff". describe=True spends VLM tokens per event (off by default).
  Pair watcher events with channel messages for proactive alerts.

## Privacy Boundaries (MUST follow)

- Capture only on user request or explicitly authorized scheduled jobs;
  never surveil continuously.
- When third parties appear in frame, describe only what the task needs.
- Images are saved to the workspace (`camera_capture_*.jpg`) and can be
  deleted anytime; never forward privacy-bearing frames to external
  channels.
