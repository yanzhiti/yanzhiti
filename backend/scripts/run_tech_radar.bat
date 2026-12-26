@echo off
REM -*- coding: utf-8 -*-
REM YANZHITI 技术雷达一键运行脚本 (Windows)
REM 
REM 用法:
REM   run_tech_radar.bat           -- 正常模式（搜索 arXiv）
REM   run_tech_radar.bat --dry-run -- 干运行模式（示例数据）
REM   run_tech_radar.bat --llm     -- 启用 LLM 洞察提取
REM   run_tech_radar.bat --integrate REPORT.json -- 集成报告到路线图

setlocal enabledelayedexpansion

REM ── 项目根目录 ──
set "SCRIPT_DIR=%~dp0"
set "PROJECT_ROOT=%SCRIPT_DIR%.."

REM ── Python 路径 ──
REM 优先使用项目 venv
set "VENV_PYTHON=%USERPROFILE%\.yanzhiti\venv\Scripts\python.exe"
if exist "%VENV_PYTHON%" (
    set "PYTHON=%VENV_PYTHON%"
    echo [INFO] 使用项目 venv: %VENV_PYTHON%
) else (
    where python >nul 2>&1
    if %ERRORLEVEL%==0 (
        set "PYTHON=python"
        echo [INFO] 使用系统 Python
    ) else (
        echo [ERROR] 未找到 Python，请安装 Python 3.10+ 或配置 venv
        exit /b 1
    )
)

REM ── 检查依赖 ──
%PYTHON% -c "import yaml" >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [INFO] 安装缺失依赖: pyyaml
    %PYTHON% -m pip install pyyaml --quiet
)

REM ── 运行模式 ──
if "%1"=="" (
    echo ========================================
    echo YANZHITI 技术雷达
    echo ========================================
    echo.
    echo 正在搜索 arXiv 最新论文...
    %PYTHON% "%SCRIPT_DIR%tech_radar.py" --config "%SCRIPT_DIR%tech_radar_config.yaml"
) else if "%1"=="--dry-run" (
    echo ========================================
    echo YANZHITI 技术雷达 [DRY-RUN]
    echo ========================================
    echo.
    echo 使用示例数据测试...
    %PYTHON% "%SCRIPT_DIR%tech_radar.py" --config "%SCRIPT_DIR%tech_radar_config.yaml" --dry-run
) else if "%1"=="--llm" (
    echo ========================================
    echo YANZHITI 技术雷达 [LLM 洞察提取]
    echo ========================================
    echo.
    %PYTHON% "%SCRIPT_DIR%tech_radar.py" --config "%SCRIPT_DIR%tech_radar_config.yaml" --llm
) else if "%1"=="--integrate" (
    if "%2"=="" (
        echo [ERROR] 请指定报告文件路径
        echo 用法: run_tech_radar.bat --integrate REPORT.json
        exit /b 1
    )
    echo ========================================
    echo YANZHITI 路线图集成
    echo ========================================
    echo.
    echo 报告: %2
    %PYTHON% "%SCRIPT_DIR%roadmap_integrator.py" --report "%2" --config "%SCRIPT_DIR%tech_radar_config.yaml"
) else (
    echo [INFO] 未知参数: %1
    echo.
    echo 用法:
    echo   run_tech_radar.bat           -- 正常模式
    echo   run_tech_radar.bat --dry-run -- 干运行模式
    echo   run_tech_radar.bat --llm     -- LLM 洞察提取
    echo   run_tech_radar.bat --integrate REPORT.json -- 集成报告
    exit /b 1
)

echo.
echo 完成！报告保存在 tech_radar_reports/ 目录
endlocal