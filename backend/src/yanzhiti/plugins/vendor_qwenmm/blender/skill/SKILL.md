---
name: qwen-mm-plugins-blender
description: Use whenever a task involves building or editing a 3D scene or asset in Blender — modeling, characters/people, architecture/interiors, terrain/landscapes, props, materials, lighting, or rendering. Covers discovering installed add-ons, using generators, importing and REFINING ready-made assets, and matching the result to the spec. Requires a running Blender instance with the blender-mcp addon (see Prerequisite).
---

# Blender

You build 3D content in Blender by writing Python (via the `execute_blender_code`
tool) against a **running** Blender instance carrying the blender-mcp addon
(bundled in this plugin). Quality bar: the result must actually match the
request — not a rough pile of primitives, and not a bare unedited import.

## Prerequisite: a live Blender + addon

These tools are a **thin client**: they run Python against a running Blender
with the blender-mcp addon and do **not** launch Blender while serving. With
`QWEN_MM_AUTOLAUNCH=1` the plugin starts Blender for you on first use.

## Tooling

The `qwen-mm-plugins-blender` MCP server exposes `execute_blender_code` and
related scene tools. Requires a local Blender binary on PATH (or configured
via `BLENDER_PATH`).
