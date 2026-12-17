@echo off
rem Thin wrapper around remove-quality-review-word.ps1 (same pattern as
rem Risk_Score/scripts/open-word-debug.bat). Registry data is parsed safely
rem in PowerShell instead of fragile batch text-parsing.
cd /d "%~dp0"
powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0remove-quality-review-word.ps1"
