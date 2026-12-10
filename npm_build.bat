@echo off
npm --prefix "%~1" run build
exit /b 0
