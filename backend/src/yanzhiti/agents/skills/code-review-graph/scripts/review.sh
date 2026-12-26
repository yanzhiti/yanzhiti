#!/usr/bin/env bash
# Code Review Graph — one-shot review helper for a change set.
#
# Usage:
#   review.sh <repo_root> <changed_file> [<changed_file> ...]
#
# Builds/increments the graph for the changed files, refines edges with an
# LSP if available, and prints the compact review context (blast radius +
# snippets) — the only payload an AI reviewer should consume.
set -euo pipefail

REPO="${1:?usage: review.sh <repo_root> <file> [<file> ...]}"
shift
FILES=("$@")

if ! command -v yanzhiti >/dev/null 2>&1; then
  echo "error: 'yanzhiti' CLI not on PATH (pip install -e .)" >&2
  exit 1
fi

echo ">> building graph (incremental) for ${#FILES[@]} file(s)"
# shellcheck disable=SC2086
yanzhiti crg build "$REPO" ${FILES[@]/#/--files } >/dev/null

echo ">> refining edges with language server (if available)"
# shellcheck disable=SC2086
yanzhiti crg refine "$REPO" ${FILES[@]/#/--files } || true

echo ">> blast-radius review context:"
# shellcheck disable=SC2086
yanzhiti crg impact "$REPO" ${FILES[@]/#/--files }
