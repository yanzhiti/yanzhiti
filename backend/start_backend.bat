@echo off
cd /d D:\GIT\YANZHITI\YANZHITI_DESK\backend
set PYTHONUNBUFFERED=1
start "YanZhiTi Backend" /MIN yanzhiti app --port 8655 --log-level info
