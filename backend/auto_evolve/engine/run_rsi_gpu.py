# -*- coding: utf-8 -*-
"""RSI GPU加速启动脚本 — 设置环境变量后启动RSI循环。"""
import os
import sys

# 设置环境变量
os.environ["PYTHONUNBUFFERED"] = "1"
os.environ["YZT_LLM_MODE"] = "in-process"
os.environ["YZT_LLM_N_GPU_LAYERS"] = "-1"
os.environ["YZT_LLM_N_CTX"] = "32768"

# 启动RSI
if __name__ == "__main__":
    # 确保项目根目录在sys.path中
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if project_root not in sys.path:
        sys.path.insert(0, project_root)
    from auto_evolve.engine.start_rsi import main
    sys.argv = ["run_rsi_gpu.py", "--cycles", "3"]
    main()