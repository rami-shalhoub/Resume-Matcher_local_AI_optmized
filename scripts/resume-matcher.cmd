@echo off
rem Windows launcher for resume-matcher.py, so `resume-matcher` works from PATH.
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 "%~dp0resume-matcher.py" %*
) else (
  python "%~dp0resume-matcher.py" %*
)
