@echo off
setlocal
set "BROWSER="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "BROWSER=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not defined BROWSER if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "BROWSER=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not defined BROWSER if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" set "BROWSER=%LocalAppData%\Google\Chrome\Application\chrome.exe"
if not defined BROWSER if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" set "BROWSER=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not defined BROWSER if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" set "BROWSER=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if not defined BROWSER (
    echo Neither Google Chrome nor Microsoft Edge was found.
    pause
    exit /b 1
)
if not exist "%LOCALAPPDATA%\YTProxyBrowser" mkdir "%LOCALAPPDATA%\YTProxyBrowser"
start "" "%BROWSER%" --proxy-server="socks5://127.0.0.1:40000" --user-data-dir="%LOCALAPPDATA%\YTProxyBrowser" --no-first-run "https://www.youtube.com"
