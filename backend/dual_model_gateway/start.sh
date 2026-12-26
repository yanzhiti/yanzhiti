#!/bin/bash
# Dual-Model Gateway 启动脚本

cd "$(dirname "$0")"

# 创建日志目录
mkdir -p logs

# 启动服务
echo "Starting Dual-Model Gateway..."
echo "Router model: qwen3.5-0.8b"
echo "Expert model: vibethinker-3b-mlx"
echo "API endpoint: http://localhost:8000/v1/chat/completions"
echo "Web UI: http://localhost:8000/ui"

python3 main.py