@echo off
echo ========================================
echo WeChat MCP Agent - 启动脚本
echo ========================================
echo.

echo [1] 检查依赖...
pip list | findstr fastmcp >nul 2>&1
if errorlevel 1 (
    echo 正在安装 fastmcp...
    pip install fastmcp
)

pip list | findstr wxauto >nul 2>&1
if errorlevel 1 (
    echo 正在安装 wxauto...
    pip install wxauto
)

pip list | findstr uvicorn >nul 2>&1
if errorlevel 1 (
    echo 正在安装 uvicorn...
    pip install uvicorn[standard]
)

echo [2] 启动后端服务...
echo.
echo 后端 API: http://localhost:8000
echo 前端界面: 请在浏览器打开 wechat_mcp_frontend.html
echo API 文档: http://localhost:8000/docs
echo.
echo ========================================
echo 提示:
echo 1. 确保 PC 微信客户端已登录
echo 2. 如果使用云端模型，请在前端输入 API Key
echo 3. 按 Ctrl+C 可停止服务
echo ========================================
echo.

cd /d E:\项目code\衍智体\YANZHITI04\YANZHITI04\src\yanzhiti
python wechat_mcp_backend.py

pause