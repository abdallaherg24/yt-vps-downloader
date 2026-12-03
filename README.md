# yt-vps-downloader

Lightweight YouTube streaming and download toolkit for VPS environments using `yt_client.py`, Cloudflare WARP local SOCKS5 proxy, and the `bgutil` PO token provider.

## Docker

1. Copy `.env.example` to `.env` and configure `PROXY_URL` and `YT_MERGE_FORMAT`.
2. Build and start the container stack:
   ```bash
   docker compose up -d --build
   ```

## Ubuntu

1. Install Python 3.11+, `ffmpeg`, `deno`, `yt-dlp` (`--pre "yt-dlp[default]"`), and `bgutil-ytdlp-pot-provider`.
2. Start Cloudflare WARP in proxy mode (`warp-cli mode proxy && warp-cli connect`) and run the `bgutil` PO token server on `127.0.0.1:4416`.
3. Set `PROXY_URL=socks5://127.0.0.1:40000` and `YT_MERGE_FORMAT=mp4` in `.env`.
4. Start the local web UI:
   ```bash
   python3 web_ui.py
   ```
   Open `http://127.0.0.1:8080` in your browser.

## Windows VPS (RDP)

1. If migrating an existing Linux `yt_client.py`, ensure `cookies_path` defaults to `os.path.join(tempfile.gettempdir(), "cookies.txt")` on Windows (`os.name == "nt"`) instead of `/dev/shm/cookies.txt`.
2. Open PowerShell as Administrator in the repository folder and run:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
   ```
   This installs and configures Cloudflare WARP strictly in Local SOCKS5 Proxy mode (`127.0.0.1:40000`) so your active RDP session does not drop, installs Python 3.11, FFmpeg, Deno, `yt-dlp` nightly, and `bgutil-ytdlp-pot-provider`, starts the `bgutil` PO token server on `127.0.0.1:4416`, writes `.env`, and prints `[OK]`/`[WARN]` connectivity checks.
3. Double-click `Launch_YouTube_Browser.bat` to open Chrome or Edge with `--proxy-server="socks5://127.0.0.1:40000"` and an isolated profile (`%LOCALAPPDATA%\YTProxyBrowser`).
4. Double-click `Start_Web_UI.bat` to launch `web_ui.py` and open `http://127.0.0.1:8080`, where you can check `bgutil`/`PROXY_URL` status, pick a resolution (`Best`, `1080p`, `720p`, `480p`), stream directly, or download merged MP4 files to `downloads/`.
5. See [RDP_TIPS.md](RDP_TIPS.md) for Windows Remote Desktop client settings that reduce local bandwidth usage while streaming or downloading on the VPS.
