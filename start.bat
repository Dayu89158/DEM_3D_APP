@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================
echo   DEM 3D 地形模型生成器
echo   从高程图(TIFF)生成 3D 打印模型
echo ========================================
echo.
py main.py
pause
