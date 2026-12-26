---
name: qwen-mm-plugins-freecad
description: Use whenever a task involves parametric CAD in FreeCAD — modeling parts and assemblies, editing object properties, technical drawings, importing/exporting STEP/STL/OBJ/DXF, PDF/Excel reports from a model, or finite-element (FEM/CalculiX) analysis. Requires a running FreeCAD instance with the FreeCADMCP addon (see Prerequisite).
---

# FreeCAD

You build parametric CAD content in FreeCAD by creating/editing document
objects and, when needed, writing Python — against a **running** FreeCAD
instance carrying the FreeCADMCP addon (bundled in this plugin).

## Prerequisite: a live FreeCAD + addon

These tools are a **thin client**: they talk XML-RPC to a running FreeCAD with
the FreeCADMCP addon and do **not** launch FreeCAD while serving. With
`QWEN_MM_AUTOLAUNCH=1` the plugin starts FreeCAD for you on first use.

## Tooling

The `qwen-mm-plugins-freecad` MCP server exposes document-object and FEM tools.
Requires a local FreeCAD binary on PATH (or configured via `FREECAD_PATH`).
