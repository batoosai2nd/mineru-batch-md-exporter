@echo off
setlocal
cd /d "%~dp0"
python "%~dp0mineru_batch_md_exporter.py"
if errorlevel 1 pause
