#!/usr/bin/env bash
# Build Docker image (includes console frontend build in multi-stage).
# Run from repo root: bash scripts/docker_build.sh [IMAGE_TAG] [EXTRA_ARGS...]
# Example: bash scripts/docker_build.sh yanzhiti:latest
#          bash scripts/docker_build.sh myreg/yanzhiti:v1 --no-cache
#
# By default the Docker image excludes imessage (macOS-only).
# Override via:
#   YANZHITI_DISABLED_CHANNELS=imessage,voice bash scripts/docker_build.sh
#   YANZHITI_ENABLED_CHANNELS=discord,telegram  bash scripts/docker_build.sh
set -e

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

DOCKERFILE="${DOCKERFILE:-$REPO_ROOT/deploy/Dockerfile}"
TAG="${1:-yanzhiti:latest}"
shift || true

# Channels to exclude from the image (default: imessage).
DISABLED_CHANNELS="${YANZHITI_DISABLED_CHANNELS:-imessage}"

echo "[docker_build] Building image: $TAG (Dockerfile: $DOCKERFILE)"
docker build -f "$DOCKERFILE" \
    --build-arg YANZHITI_DISABLED_CHANNELS="$DISABLED_CHANNELS" \
    ${YANZHITI_ENABLED_CHANNELS:+--build-arg YANZHITI_ENABLED_CHANNELS="$YANZHITI_ENABLED_CHANNELS"} \
    -t "$TAG" "$@" .
echo "[docker_build] Done."
echo "[docker_build] YanZhiTi app port: 8665 (default). Override with -e YANZHITI_PORT=<port>."
echo "[docker_build] Run: docker run -p 127.0.0.1:8665:8665 $TAG"
echo "[docker_build] Or:  docker run -e YANZHITI_PORT=3000 -p 127.0.0.1:3000:3000 $TAG"
