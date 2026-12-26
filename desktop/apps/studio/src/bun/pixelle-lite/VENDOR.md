# Pixelle-Video Lite (vendored)

- upstream: AIDC-AI/Pixelle-Video @ 848b054 (2026-06-14)
- 裁剪范围：删 web/（Streamlit）、api/（FastAPI）、comfykit 相关、moviepy、fastmcp；
  保留 standard pipeline 最小链路（LLM 文案 → TTS → 帧合成 → ffmpeg 拼接）。
- 补丁收敛：worker.py（新增 stdio 薄壳）、frame_processor.py（drawtext 替代 frame_html）、
  standard.py（\_persist_task_data 改 no-op）、service.py / services/**init**.py / pipelines/**init**.py（精简）。
- 协议版本：v:1（stdio JSON-lines）；宿主拒收未知版本。
- 升级方式：重新裁剪一次 + 跑 pixelle-smoke，不做自动同步。
