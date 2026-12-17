@echo off
setlocal EnableExtensions

rem Quality Review (DEV) Word add-in launcher - no Node.js/npm required.
rem Keep this file and manifest.xml in the same folder.
rem
rem How it works: Word can sideload any manifest.xml found in a folder that is
rem registered under HKCU\...\WEF\Developer. This is the same mechanism the
rem "office-addin-debugging" CLI uses on Windows; this script does that
rem registry edit directly with reg.exe, which ships with Windows.

set "SCRIPT_DIR=%~dp0"
set "MANIFEST=%SCRIPT_DIR%manifest.xml"

if not exist "%MANIFEST%" if exist "%SCRIPT_DIR%..\office_manifests\manifest.xml" (
    set "MANIFEST=%SCRIPT_DIR%..\office_manifests\manifest.xml"
    set "SCRIPT_DIR=%SCRIPT_DIR%..\office_manifests\"
)

if not exist "%MANIFEST%" (
    echo ERROR: manifest.xml was not found beside this BAT file.
    echo Expected: "%SCRIPT_DIR%manifest.xml"
    echo.
    pause
    exit /b 1
)

rem Word caches sideloaded add-in state in a local folder separate from the
rem registry (the same folder FD_Draft_Creation's clear-cache:win script
rem targets). That cache can only be safely cleared while Word is closed, and
rem clearing it is what makes a freshly re-registered add-in reappear after a
rem cleanup - so refuse to continue if Word is still running.
tasklist /FI "IMAGENAME eq WINWORD.EXE" 2>nul | find /I "WINWORD.EXE" >nul
if not errorlevel 1 (
    echo Microsoft Word is currently running.
    echo Please save your work and close ALL Word windows completely
    echo ^(check the taskbar for any lingering Word icon^), then run this
    echo file again.
    echo.
    pause
    exit /b 1
)

echo Clearing Word's local add-in cache for a fresh scan...
rd /s /q "%LOCALAPPDATA%\Microsoft\Office\16.0\Wef" >nul 2>&1

echo.
echo Quality Review (DEV) - registering add-in folder with Word
echo Folder:   "%SCRIPT_DIR%"
echo Manifest: "%MANIFEST%"
echo.

rem reg.exe (via CommandLineToArgvW) treats a backslash right before the closing
rem quote as an escaped quote, corrupting every argument after it - which can
rem silently swallow /f and leave reg.exe waiting on a hidden overwrite prompt.
rem Strip the trailing backslash before quoting the path for this call.
set "REG_FOLDER=%SCRIPT_DIR%"
if "%REG_FOLDER:~-1%"=="\" set "REG_FOLDER=%REG_FOLDER:~0,-1%"

reg add "HKCU\Software\Microsoft\Office\16.0\WEF\Developer" /v "QualityReviewAgentDev" /t REG_SZ /d "%REG_FOLDER%" /f
if errorlevel 1 (
    echo ERROR: Could not write the registry key.
    echo Close Word and any elevated prompts, then run this file again.
    echo.
    pause
    exit /b 1
)

echo Registered. Starting Microsoft Word...
echo.
echo IMPORTANT - one-time manual step (Word cannot auto-open add-ins):
echo   1. In Word, open a document (or use the blank one Word starts with).
echo   2. Home tab -^> "Add-ins" button -^> "More Add-ins" / "My Add-ins".
echo   3. Under "Developer Add-ins", click the "Quality Review (DEV)" tile.
echo   4. The task pane opens and a "Validate CSR (DEV)" button is added to
echo      the Home tab ribbon for this document going forward.
echo If you don't see it under Developer Add-ins, close Word completely and
echo run this script again, then reopen Word.
echo.

start "" winword.exe

echo.
pause
exit /b 0
