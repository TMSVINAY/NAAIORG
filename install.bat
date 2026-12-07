@echo off
cd /d %~dp0\backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
cd ..\frontend
npm install
echo Done