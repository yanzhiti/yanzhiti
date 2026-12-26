@echo off
cd /d D:\GIT\YANZHITI\YANZHITI07
set PYTHONUNBUFFERED=1
start "YanZhiTi Backend" /MIN yanzhiti app --port 8655 --log-level info
