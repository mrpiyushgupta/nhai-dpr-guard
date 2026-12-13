@echo off
cd /d "%~dp0"
echo Starting NHAI DPR-Guard Appraisal Portal...
".venv\Scripts\python.exe" -m streamlit run app.py
pause
