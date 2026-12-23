@echo off
setlocal
cd /d "%~dp0"
echo Running WoSB Workbench Patch-Day Auto-Sync...
py -3.13 patch_day_sync.py --game "C:\Games\World of Sea Battle\default\game" --wiki "C:\Users\ajtch\.gemini\antigravity\scratch\wosbwiki"
echo.
pause
