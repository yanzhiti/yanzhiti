---
name: qwen-mm-plugins-video-memory
description: Long-video memory and QA skill — digest hours of video into a layered memory (chapter/segment/clip/index) so you can answer questions about any moment, find specific clips, and verify claims against the source. Uses Qwen-VL understanding; requires DASHSCOPE_API_KEY.
---

# Video Memory

You build **layered memory** over long videos so the model can later answer
questions about any timestamp, retrieve specific clips, and fact-check claims
against the source footage.

## Layers

- **Chapter**: coarse segmentation by topic/section.
- **Segment**: finer scenes within a chapter.
- **Clip**: short, retrievable units (with start/end timestamps).
- **Index**: searchable transcript + visual tags per clip.

## Tooling

The `qwen-mm-plugins-video-memory` MCP server exposes ingest/query tools.
Requires `DASHSCOPE_API_KEY` (Qwen-VL). Always run `media_info` first (see
core skill's Metadata First) to know duration/fps before ingestion.

## When to use

- "What did the speaker say around 32:10?"
- "Find every clip where the product appears."
- "Did the video claim X? Verify against the source."
