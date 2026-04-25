@echo off
chcp 65001 >nul
title 语音输入工具 - 打包

echo ================================
echo  语音输入工具 一键打包脚本
echo  目标: 生成单个 exe 文件
echo ================================
echo.

:: 1. 安装依赖
echo [1/3] 安装依赖...
python -m pip install -r requirements.txt -q
if %errorlevel% neq 0 (
    echo [错误] 依赖安装失败！
    pause
    exit /b %errorlevel%
)
echo 完成！
echo.

:: 2. 清理旧的构建
echo [2/3] 清理旧的构建文件...
if exist dist rmdir /s /q dist
if exist build rmdir /s /q build
if exist *.spec del /f /q *.spec
echo 完成！
echo.

:: 3. 打包
echo [3/3] 正在打包为 exe（请耐心等待）...
set TCL_LIBRARY=
set TK_LIBRARY=
python -m PyInstaller ^
    --onefile ^
    --noconsole ^
    --name "语音输入" ^
    --hidden-import keyboard ^
    --hidden-import pystray._win32 ^
    --hidden-import PIL._tkinter_finder ^
    --hidden-import tkinter ^
    --hidden-import tkinter.messagebox ^
    --noconfirm ^
    main.py

if %errorlevel% neq 0 (
    echo [错误] 打包失败！
    pause
    exit /b %errorlevel%
)

if %errorlevel% equ 0 (
    copy /Y config.json dist\config.json >nul
)

echo.
echo ================================
echo  ✅ 打包成功！
echo  输出文件: %CD%\dist\语音输入.exe
echo  配置文件: %CD%\dist\config.json
echo.
echo ================================
echo.
echo 📋 使用说明：
echo  1. 将 dist\ 目录下所有文件复制到任意文件夹
echo  2. 打开 [阿里云]-[智能语音交互] 开通服务并创建项目
echo  3. 将项目 AppKey 填写到 config.json 中
echo  4. 运行 语音输入.exe
echo  5. 在桌面右下角托盘图标右键可进行设置
echo.
pause
