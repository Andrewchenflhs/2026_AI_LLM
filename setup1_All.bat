@echo off
title AI 與 ESP32 開發環境一鍵安裝程式
color 0A

:: 切換到腳本所在資料夾
cd /d "%~dp0"

:MENU
cls
echo ======================================================
echo           AI 與 ESP32 開發環境一鍵安裝程式
echo ======================================================
echo.
echo  請選擇您要安裝的模式：
echo.
echo    [1] 全配安裝模式 (Arduino IDE + Python + LM Studio + 函式庫)
echo    [2] 純 AI 環境模式 (Python + LM Studio + 函式庫)
echo    [3] 離開安裝
echo.
echo ======================================================
set /p "CHOICE=請輸入選項號碼 (1, 2 或 3) 並按 Enter: "

if "%CHOICE%"=="1" goto :START_INSTALL_FULL
if "%CHOICE%"=="2" goto :START_INSTALL_AI_ONLY
if "%CHOICE%"=="3" exit /b 0

echo.
echo [錯誤] 輸入無效，請按任意鍵重新選擇...
pause >nul
goto :MENU

:START_INSTALL_FULL
set "INSTALL_ARDUINO=1"
goto :RUN_PROCESS

:START_INSTALL_AI_ONLY
set "INSTALL_ARDUINO=0"
goto :RUN_PROCESS

:RUN_PROCESS
cls
echo ======================================================
echo                 開始執行安裝程序
echo ======================================================
echo.

set "TEMP_DIR=%~dp0installer_temp"
if not exist "%TEMP_DIR%" mkdir "%TEMP_DIR%"

:: ---------------------------------------------------------
:: 選擇性步驟: 下載與安裝 Arduino IDE
:: ---------------------------------------------------------
if "%INSTALL_ARDUINO%"=="0" goto :STEP_PYTHON

echo [*] 正在準備 Arduino IDE 2.3.2 安裝程式...
set "ARDUINO_EXE=%TEMP_DIR%\arduino-ide_setup.exe"

if exist "%ARDUINO_EXE%" goto :RUN_ARDUINO

echo     正在下載 Arduino IDE 2.3.2 (檔案約 150MB，請稍候)...
curl.exe -L --ssl-no-revoke "https://github.com/arduino/arduino-ide/releases/download/2.3.2/arduino-ide_2.3.2_Windows_64bit.exe" -o "%ARDUINO_EXE%"

:RUN_ARDUINO
if not exist "%ARDUINO_EXE%" goto :ARDUINO_FAIL

echo.
echo     正在啟動 Arduino IDE 安裝精靈...
echo     [提示] 請在跳出的視窗中依畫面引導點選「下一步」完成安裝。
start /wait "" "%ARDUINO_EXE%"
echo     Arduino IDE 安裝步驟已完成！
goto :STEP_PYTHON

:ARDUINO_FAIL
echo     [警告] Arduino IDE 下載失敗，跳過此步驟。
goto :STEP_PYTHON

:: ---------------------------------------------------------
:: 步驟 1: 檢查與安裝 Python
:: ---------------------------------------------------------
:STEP_PYTHON
echo.
echo [1/3] 正在檢查與安裝 Python...
python --version >nul 2>&1
if %errorlevel% equ 0 goto :PYTHON_ALREADY_INSTALLED

echo     未偵測到 Python，正在下載 Python 3.11 安裝檔...
curl.exe -L --ssl-no-revoke "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe" -o "%TEMP_DIR%\python_installer.exe"

if not exist "%TEMP_DIR%\python_installer.exe" goto :PYTHON_DOWNLOAD_FAIL

echo     正在靜默安裝 Python 並自動加入環境變數...
"%TEMP_DIR%\python_installer.exe" /quiet InstallAllUsers=1 PrependPath=1 Include_pip=1 Include_test=0
echo     Python 安裝完成！
goto :SETUP_PYTHON_PATH

:PYTHON_ALREADY_INSTALLED
echo     偵測到系統已安裝 Python，跳過下載安裝步驟。

:SETUP_PYTHON_PATH
set "PATH=C:\Program Files\Python311;C:\Program Files\Python311\Scripts;%PATH%"
echo.

:: ---------------------------------------------------------
:: 步驟 2: 下載與啟動 LM Studio Bionic 安裝
:: ---------------------------------------------------------
echo [2/3] 正在下載與準備 LM Studio Bionic 安裝程式...
set "LM_EXE=%TEMP_DIR%\LM-Studio-Setup.exe"

if exist "%LM_EXE%" goto :RUN_LM_STUDIO

echo     正在從指定載點下載 LM Studio Bionic (檔案較大，請耐心稍候)...
curl.exe -L --ssl-no-revoke "https://lmstudio.ai/download/bionic/latest/win32/x64" -o "%LM_EXE%"

:RUN_LM_STUDIO
if not exist "%LM_EXE%" goto :LM_DOWNLOAD_FAIL

echo.
echo     正在啟動 LM Studio Bionic 安裝精靈...
echo     [提示] 請在跳出的視窗中依畫面引導完成安裝。
start /wait "" "%LM_EXE%"
echo     LM Studio 安裝步驟已完成！
goto :INSTALL_LIBRARIES

:LM_DOWNLOAD_FAIL
echo     [警告] LM Studio 下載失敗，請確認網路連線是否正常。
goto :INSTALL_LIBRARIES

:: ---------------------------------------------------------
:: 步驟 3: 安裝 Python 函式庫
:: ---------------------------------------------------------
:INSTALL_LIBRARIES
echo.
echo [3/3] 正在安裝 AI 專案依賴函式庫...

set "PY_EXEC=python"
where python >nul 2>&1
if %errorlevel% neq 0 (
    set "PY_EXEC=C:\Program Files\Python311\python.exe"
)

echo     正在升級 pip...
"%PY_EXEC%" -m pip install --upgrade pip

echo     正在安裝: google-genai, openai, requests, urllib3, httpx...
"%PY_EXEC%" -m pip install google-genai openai requests urllib3 httpx

echo.
echo 正在清理暫存安裝檔...
rd /s /q "%TEMP_DIR%" 2>nul

echo ======================================================
echo                   環境建置作業全部完成！
echo ======================================================
echo.
pause
exit /b 0

:: 錯誤處理
:PYTHON_DOWNLOAD_FAIL
echo     [錯誤] Python 下載失敗，請檢查網路連線。
pause
exit /b 1