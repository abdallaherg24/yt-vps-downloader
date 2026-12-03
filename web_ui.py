import inspect
import json
import mimetypes
import os
import re
import socket
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from urllib.request import ProxyHandler, Request, build_opener

BASE_DIR = Path(__file__).resolve().parent
DOWNLOAD_DIR = BASE_DIR / "downloads"
HOST = "127.0.0.1"
PORT = 8080

JOBS_LOCK = threading.Lock()
JOBS = {}

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>yt-vps-downloader</title>
<style>
:root{color-scheme:dark;--bg:#0b0e14;--card:#141923;--line:#252c3b;--txt:#e6edf3;--muted:#8b949e;--acc:#3b82f6;--red:#ef4444;--ok:#22c55e}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:960px;margin:0 auto;padding:24px 16px 48px}
.head{display:flex;justify-content:space-between;align-items:center;gap:12px;margin-bottom:16px;flex-wrap:wrap}
h1{font-size:20px;margin:0}
.badges{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.badge{display:inline-flex;align-items:center;gap:6px;font-size:12px;padding:4px 10px;border:1px solid var(--line);border-radius:999px;color:var(--muted);background:var(--card)}
.dot{width:8px;height:8px;border-radius:50%;background:var(--muted);display:inline-block}
.badge.ok{color:var(--txt);border-color:#14532d}
.badge.ok .dot{background:var(--ok)}
.badge.bad{color:#fca5a5;border-color:#7f1d1d}
.badge.bad .dot{background:var(--red)}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:16px}
.row{display:flex;gap:8px;flex-wrap:wrap}
input[type=url],select{padding:10px 12px;border-radius:8px;border:1px solid var(--line);background:#0d1118;color:var(--txt);outline:none}
input[type=url]{flex:1;min-width:240px}
select{min-width:96px;cursor:pointer}
input[type=url]:focus,select:focus{border-color:var(--acc)}
button{padding:10px 14px;border:0;border-radius:8px;font-weight:600;cursor:pointer;color:#fff;background:var(--acc)}
button.dl{background:var(--red)}
button.sec{background:#232a39;color:var(--txt);padding:6px 10px;font-size:12px}
button:disabled{opacity:.55;cursor:not-allowed}
.status{margin-top:10px;font-size:13px;color:var(--muted);min-height:20px}
.status.err{color:#f87171}
video{width:100%;max-height:520px;border-radius:10px;background:#000;display:block}
.hidden{display:none}
.list{display:grid;gap:8px;margin-top:12px}
.item{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:10px 12px;border:1px solid var(--line);border-radius:8px;background:#0f141d;flex-wrap:wrap}
.meta{min-width:0;flex:1}
.title{font-weight:600;word-break:break-word}
.sub{font-size:12px;color:var(--muted);word-break:break-all}
.actions{display:flex;gap:8px;align-items:center}
a.btn{display:inline-block;padding:6px 10px;border-radius:8px;background:#232a39;color:var(--txt);text-decoration:none;font-size:12px;font-weight:600}
.pill{font-size:11px;padding:2px 8px;border-radius:999px;border:1px solid var(--line);text-transform:uppercase}
.pill.done{color:var(--ok);border-color:#14532d}
.pill.error{color:#f87171;border-color:#7f1d1d}
.pill.running,.pill.queued{color:#60a5fa;border-color:#1e3a8a}
h2{font-size:15px;margin:0 0 10px}
</style>
</head>
<body>
<main>
<div class="head">
<h1>yt-vps-downloader</h1>
<div class="badges">
<span id="bgutilBadge" class="badge"><span class="dot"></span>bgutil: checking</span>
<span id="proxyBadge" class="badge"><span class="dot"></span>Proxy: checking</span>
<span class="badge">http://127.0.0.1:8080</span>
<button id="refreshBtn" type="button" class="sec">Refresh</button>
</div>
</div>
<section class="card">
<div class="row">
<input id="urlInput" type="url" placeholder="https://www.youtube.com/watch?v=..." autocomplete="off">
<select id="resSelect" aria-label="Resolution">
<option value="best">Best</option>
<option value="1080p">1080p</option>
<option value="720p">720p</option>
<option value="480p">480p</option>
</select>
<button id="watchBtn" type="button">Watch / Stream</button>
<button id="dlBtn" class="dl" type="button">Download &amp; Merge</button>
</div>
<div id="status" class="status"></div>
</section>
<section id="playerCard" class="card hidden">
<h2 id="videoTitle">Stream Player</h2>
<video id="videoPlayer" controls playsinline></video>
<audio id="audioPlayer" class="hidden"></audio>
<div id="streamLinks" class="list"></div>
</section>
<section class="card">
<h2>Downloads &amp; Jobs</h2>
<div id="jobsList" class="list"></div>
<div id="filesList" class="list"></div>
</section>
</main>
<script>
const urlInput = document.getElementById("urlInput");
const resSelect = document.getElementById("resSelect");
const watchBtn = document.getElementById("watchBtn");
const dlBtn = document.getElementById("dlBtn");
const refreshBtn = document.getElementById("refreshBtn");
const bgutilBadge = document.getElementById("bgutilBadge");
const proxyBadge = document.getElementById("proxyBadge");
const statusEl = document.getElementById("status");
const playerCard = document.getElementById("playerCard");
const videoTitle = document.getElementById("videoTitle");
const videoEl = document.getElementById("videoPlayer");
const audioEl = document.getElementById("audioPlayer");
const streamLinks = document.getElementById("streamLinks");
const jobsList = document.getElementById("jobsList");
const filesList = document.getElementById("filesList");
let pollTimer = null;
let syncedAudio = false;

function setStatus(msg, isErr) {
    statusEl.textContent = msg || "";
    statusEl.className = isErr ? "status err" : "status";
}

function clearMedia() {
    syncedAudio = false;
    audioEl.pause();
    audioEl.removeAttribute("src");
    videoEl.pause();
    videoEl.removeAttribute("src");
}

function attachAudioSync() {
    videoEl.onplay = () => { if (syncedAudio) audioEl.play().catch(() => {}); };
    videoEl.onpause = () => { if (syncedAudio) audioEl.pause(); };
    videoEl.onseeking = () => { if (syncedAudio) audioEl.currentTime = videoEl.currentTime; };
    videoEl.onratechange = () => { if (syncedAudio) audioEl.playbackRate = videoEl.playbackRate; };
    videoEl.onvolumechange = () => {
        if (syncedAudio) {
            audioEl.muted = videoEl.muted;
            audioEl.volume = videoEl.volume;
        }
    };
}
attachAudioSync();

function playSource(title, playableUrl, audioUrl) {
    clearMedia();
    playerCard.classList.remove("hidden");
    videoTitle.textContent = title || "Stream Player";
    if (playableUrl) {
        videoEl.src = playableUrl;
        if (audioUrl && audioUrl !== playableUrl) {
            audioEl.src = audioUrl;
            syncedAudio = true;
        }
        videoEl.play().catch(() => {});
    }
}

function makeStreamRow(item) {
    const row = document.createElement("div");
    row.className = "item";
    const meta = document.createElement("div");
    meta.className = "meta";
    const t = document.createElement("div");
    t.className = "title";
    t.textContent = item.label || "Stream";
    const s = document.createElement("div");
    s.className = "sub";
    s.textContent = item.url;
    meta.append(t, s);
    const act = document.createElement("div");
    act.className = "actions";
    const playB = document.createElement("button");
    playB.type = "button";
    playB.className = "sec";
    playB.textContent = "Load";
    playB.onclick = () => playSource(videoTitle.textContent, item.url, "");
    const copyB = document.createElement("button");
    copyB.type = "button";
    copyB.className = "sec";
    copyB.textContent = "Copy";
    copyB.onclick = () => navigator.clipboard.writeText(item.url).then(() => setStatus("Stream URL copied."));
    const openA = document.createElement("a");
    openA.className = "btn";
    openA.href = item.url;
    openA.target = "_blank";
    openA.rel = "noopener";
    openA.textContent = "Open";
    act.append(playB, copyB, openA);
    row.append(meta, act);
    return row;
}

async function apiPost(path, payload) {
    const res = await fetch(path, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Request failed");
    return data;
}

watchBtn.onclick = async () => {
    const url = urlInput.value.trim();
    const resolution = resSelect.value;
    if (!url) return setStatus("Paste a YouTube URL first.", true);
    watchBtn.disabled = true;
    setStatus("Extracting stream URLs...");
    try {
        const data = await apiPost("/api/stream", {url, resolution});
        streamLinks.innerHTML = "";
        const streams = data.streams || [];
        streams.forEach(s => streamLinks.appendChild(makeStreamRow(s)));
        playSource(data.title || url, data.playable_url, data.audio_url);
        setStatus(data.playable_url ? "Stream ready." : "Direct links extracted.");
    } catch (err) {
        setStatus(err.message, true);
    } finally {
        watchBtn.disabled = false;
    }
};

dlBtn.onclick = async () => {
    const url = urlInput.value.trim();
    const resolution = resSelect.value;
    if (!url) return setStatus("Paste a YouTube URL first.", true);
    dlBtn.disabled = true;
    setStatus("Starting background download...");
    try {
        await apiPost("/api/download", {url, resolution});
        setStatus("Download queued in background.");
        refreshState();
    } catch (err) {
        setStatus(err.message, true);
    } finally {
        dlBtn.disabled = false;
    }
};

function formatBytes(bytes) {
    if (!bytes) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let i = 0;
    let n = bytes;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return n.toFixed(i ? 1 : 0) + " " + units[i];
}

async function refreshState() {
    try {
        const res = await fetch("/api/jobs");
        const data = await res.json();
        jobsList.innerHTML = "";
        let hasActive = false;
        (data.jobs || []).forEach(job => {
            if (job.status === "queued" || job.status === "running") hasActive = true;
            const row = document.createElement("div");
            row.className = "item";
            const meta = document.createElement("div");
            meta.className = "meta";
            const t = document.createElement("div");
            t.className = "title";
            t.textContent = job.filename || job.url;
            const s = document.createElement("div");
            s.className = "sub";
            s.textContent = (job.resolution ? "[" + job.resolution + "] " : "") + (job.error || job.url);
            meta.append(t, s);
            const pill = document.createElement("span");
            pill.className = "pill " + job.status;
            pill.textContent = job.status;
            row.append(meta, pill);
            jobsList.appendChild(row);
        });
        filesList.innerHTML = "";
        (data.files || []).forEach(f => {
            const row = document.createElement("div");
            row.className = "item";
            const meta = document.createElement("div");
            meta.className = "meta";
            const t = document.createElement("div");
            t.className = "title";
            t.textContent = f.name;
            const s = document.createElement("div");
            s.className = "sub";
            s.textContent = formatBytes(f.size);
            meta.append(t, s);
            const act = document.createElement("div");
            act.className = "actions";
            const playB = document.createElement("button");
            playB.type = "button";
            playB.className = "sec";
            playB.textContent = "Play";
            playB.onclick = () => {
                streamLinks.innerHTML = "";
                playSource(f.name, f.url, "");
            };
            const saveA = document.createElement("a");
            saveA.className = "btn";
            saveA.href = f.url;
            saveA.download = f.name;
            saveA.textContent = "Save";
            act.append(playB, saveA);
            row.append(meta, act);
            filesList.appendChild(row);
        });
        if (hasActive && !pollTimer) {
            pollTimer = setInterval(refreshState, 1500);
        } else if (!hasActive && pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
    } catch {}
}

function setBadge(el, stateClass, label) {
    el.className = "badge" + (stateClass ? " " + stateClass : "");
    el.innerHTML = '<span class="dot"></span>';
    el.appendChild(document.createTextNode(label));
}

async function refreshHealth() {
    try {
        const res = await fetch("/api/health");
        const data = await res.json();
        const bg = data.bgutil || {};
        setBadge(bgutilBadge, bg.ok ? "ok" : "bad", bg.ok ? "bgutil: active (4416)" : "bgutil: offline (4416)");
        const px = data.proxy || {};
        if (!px.configured) {
            setBadge(proxyBadge, "", "Proxy: unset");
        } else if (px.ok) {
            setBadge(proxyBadge, "ok", "Proxy: active (" + (px.label || "ok") + ")");
        } else {
            setBadge(proxyBadge, "bad", "Proxy: offline (" + (px.label || "err") + ")");
        }
    } catch {
        setBadge(bgutilBadge, "bad", "bgutil: unknown");
        setBadge(proxyBadge, "bad", "Proxy: unknown");
    }
}

refreshBtn.onclick = () => {
    refreshHealth();
    refreshState();
};

refreshHealth();
refreshState();
setInterval(refreshHealth, 15000);
</script>
</body>
</html>
"""


def _load_env(env_path=BASE_DIR / ".env"):
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            os.environ.setdefault(key, val)


_load_env()
from yt_client import YTClient


def _make_client():
    params = inspect.signature(YTClient.__init__).parameters
    kwargs = {}
    proxy_url = os.environ.get("PROXY_URL")
    merge_format = os.environ.get("YT_MERGE_FORMAT")
    if proxy_url and "proxy_url" in params:
        kwargs["proxy_url"] = proxy_url
    if merge_format and "merge_format" in params:
        kwargs["merge_format"] = merge_format
    for name in ("output_dir", "download_dir", "downloads_dir"):
        if name in params:
            kwargs[name] = str(DOWNLOAD_DIR)
            break
    return YTClient(**kwargs)


def _is_http_url(value):
    return isinstance(value, str) and value.startswith(("http://", "https://"))


def _check_health():
    bgutil_ok = False
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open(Request("http://127.0.0.1:4416/ping"), timeout=1.5) as resp:
            bgutil_ok = getattr(resp, "status", 200) == 200
    except Exception:
        bgutil_ok = False

    proxy_url = os.environ.get("PROXY_URL", "").strip()
    proxy_ok = False
    proxy_label = ""
    if proxy_url:
        parsed = urlparse(proxy_url)
        host = parsed.hostname
        port = parsed.port
        if host and port:
            proxy_label = f"{parsed.scheme}://{host}:{port}" if parsed.scheme else f"{host}:{port}"
            try:
                with socket.create_connection((host, port), timeout=1.5):
                    proxy_ok = True
            except OSError:
                proxy_ok = False
        else:
            proxy_label = parsed.scheme or "configured"

    return {
        "bgutil": {"ok": bgutil_ok, "url": "http://127.0.0.1:4416"},
        "proxy": {"configured": bool(proxy_url), "ok": proxy_ok, "label": proxy_label},
    }


def _parse_resolution(value):
    raw = str(value or "best").strip().lower()
    if raw in ("1080", "1080p"):
        return "1080p", 1080
    if raw in ("720", "720p"):
        return "720p", 720
    if raw in ("480", "480p"):
        return "480p", 480
    return "best", None


def _resolution_kwargs(params, height, include_format=True):
    if not height:
        return {}
    for name in ("max_height", "height", "max_resolution"):
        if name in params:
            return {name: height}
    for name in ("resolution", "quality"):
        if name in params:
            return {name: f"{height}p"}
    if include_format:
        selector = f"bestvideo[height<={height}]+bestaudio/best[height<={height}]"
        for name in ("format_selector", "format_spec", "yt_format", "format"):
            if name in params:
                return {name: selector}
    return {}


def _extract_height(item, fallback_text=""):
    if isinstance(item, dict):
        h = item.get("height")
        if isinstance(h, int) and h > 0:
            return h
        text = " ".join(str(item.get(k) or "") for k in ("label", "resolution", "quality", "format_note"))
    else:
        h = getattr(item, "height", None)
        if isinstance(h, int) and h > 0:
            return h
        text = fallback_text
    m = re.search(r"(\d{3,4})p\b", text)
    if m:
        return int(m.group(1))
    m = re.search(r"\b\d{3,4}x(\d{3,4})\b", text)
    if m:
        return int(m.group(1))
    return 0


def _entry_from_obj(item, fallback_label):
    if _is_http_url(item):
        return {"label": fallback_label, "url": item, "ext": "", "kind": "", "height": 0}
    if isinstance(item, dict):
        url = item.get("url") or item.get("stream_url") or ""
        if not _is_http_url(url):
            return None
        parts = [
            str(item[k])
            for k in ("label", "quality", "resolution", "format_note", "ext", "format_id")
            if item.get(k)
        ]
        label = " · ".join(parts) if parts else fallback_label
        return {
            "label": label,
            "url": url,
            "ext": str(item.get("ext", "")).lower(),
            "kind": str(item.get("kind", "")).lower(),
            "vcodec": str(item.get("vcodec", "")),
            "acodec": str(item.get("acodec", "")),
            "height": _extract_height(item, label),
        }
    url = getattr(item, "url", None)
    if _is_http_url(url):
        label = getattr(item, "label", None) or getattr(item, "ext", None) or fallback_label
        return {
            "label": str(label),
            "url": url,
            "ext": str(getattr(item, "ext", "")),
            "kind": "",
            "height": _extract_height(item, str(label)),
        }
    return None


def _normalize_streams(raw, target_height=None):
    title = ""
    streams = []
    seen = set()
    video_url = ""
    audio_url = ""
    playable_url = ""

    def add_entry(entry):
        if entry and entry["url"] not in seen:
            seen.add(entry["url"])
            streams.append(entry)

    if _is_http_url(raw):
        add_entry({"label": "Direct Stream", "url": raw, "ext": "", "kind": "", "height": 0})
        playable_url = raw
    elif isinstance(raw, dict):
        title = str(raw.get("title") or "")
        for key in ("muxed_url", "combined_url", "stream_url", "url"):
            if _is_http_url(raw.get(key)):
                if not playable_url:
                    playable_url = raw[key]
                add_entry({"label": key.replace("_", " ").title(), "url": raw[key], "ext": "", "kind": "muxed", "height": 0})
        if _is_http_url(raw.get("video_url")):
            video_url = raw["video_url"]
            add_entry({"label": "Video Stream", "url": video_url, "ext": "", "kind": "video", "height": 0})
        if _is_http_url(raw.get("audio_url")):
            audio_url = raw["audio_url"]
            add_entry({"label": "Audio Stream", "url": audio_url, "ext": "", "kind": "audio", "height": 0})
        for key in ("streams", "formats", "urls"):
            items = raw.get(key)
            if isinstance(items, (list, tuple)):
                for idx, item in enumerate(items, 1):
                    add_entry(_entry_from_obj(item, f"Stream {idx}"))
    elif isinstance(raw, (list, tuple)):
        for idx, item in enumerate(raw, 1):
            add_entry(_entry_from_obj(item, f"Stream {idx}"))
    elif raw is not None:
        title = str(getattr(raw, "title", "") or "")
        for attr in ("muxed_url", "combined_url", "stream_url", "url", "video_url", "audio_url"):
            val = getattr(raw, attr, None)
            if _is_http_url(val):
                if attr == "audio_url":
                    audio_url = val
                elif attr == "video_url":
                    video_url = val
                elif not playable_url:
                    playable_url = val
                add_entry({"label": attr.replace("_", " ").title(), "url": val, "ext": "", "kind": "", "height": 0})
        for attr in ("streams", "formats", "urls"):
            items = getattr(raw, attr, None)
            if isinstance(items, (list, tuple)):
                for idx, item in enumerate(items, 1):
                    add_entry(_entry_from_obj(item, f"Stream {idx}"))

    if target_height:
        candidates = [e for e in streams if 0 < (e.get("height") or 0) <= target_height]
        if candidates:
            muxed = [
                e for e in candidates
                if e.get("kind") == "muxed" or (e.get("vcodec") not in ("", "none") and e.get("acodec") not in ("", "none"))
            ]
            pool = muxed or [e for e in candidates if e.get("kind") != "audio" and e.get("vcodec") != "none"] or candidates
            pool.sort(key=lambda e: (e.get("height") or 0, e.get("ext") == "mp4"), reverse=True)
            playable_url = pool[0]["url"]

    if not playable_url:
        for entry in streams:
            has_v = entry.get("vcodec") not in ("", "none")
            has_a = entry.get("acodec") not in ("", "none")
            if entry.get("kind") == "muxed" or (has_v and has_a):
                playable_url = entry["url"]
                break
    if not playable_url:
        playable_url = video_url or (streams[0]["url"] if streams else "")
    if not audio_url:
        for entry in streams:
            if entry.get("kind") == "audio" or (entry.get("vcodec") == "none" and entry.get("acodec") not in ("", "none")):
                audio_url = entry["url"]
                break

    return {
        "title": title,
        "playable_url": playable_url,
        "video_url": video_url,
        "audio_url": audio_url,
        "streams": streams,
    }


def _call_stream(client, url, height):
    params = inspect.signature(client.get_stream_urls).parameters
    kwargs = _resolution_kwargs(params, height, include_format=True)
    raw = client.get_stream_urls(url, **kwargs)
    normalized = _normalize_streams(raw, target_height=height)
    if height and not kwargs and hasattr(client, "inspect_formats"):
        heights = [e.get("height") for e in normalized["streams"] if e.get("height")]
        if not heights:
            try:
                fmt_raw = client.inspect_formats(url)
                fmt_norm = _normalize_streams(fmt_raw, target_height=height)
                if fmt_norm["playable_url"]:
                    return fmt_norm
            except Exception:
                pass
    return normalized


def _call_download(client, url, height=None):
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    before = {p.name: p.stat().st_mtime_ns for p in DOWNLOAD_DIR.iterdir() if p.is_file()}
    params = inspect.signature(client.download).parameters
    kwargs = {}
    for name in ("output_dir", "out_dir", "download_dir", "downloads_dir", "dest", "directory", "path", "output_path"):
        if name in params:
            kwargs[name] = str(DOWNLOAD_DIR)
            break
    merge_format = os.environ.get("YT_MERGE_FORMAT")
    if merge_format:
        for name in ("merge_format", "ext"):
            if name in params:
                kwargs[name] = merge_format
                break
    for k, v in _resolution_kwargs(params, height, include_format=True).items():
        if k not in kwargs:
            kwargs[k] = v
    result = client.download(url, **kwargs)
    if isinstance(result, (str, Path)):
        return Path(result).name
    if isinstance(result, dict):
        for key in ("filename", "file", "filepath", "path"):
            if result.get(key):
                return Path(str(result[key])).name
    changed = [
        p for p in DOWNLOAD_DIR.iterdir()
        if p.is_file() and (p.name not in before or p.stat().st_mtime_ns > before[p.name])
    ]
    if changed:
        changed.sort(key=lambda p: (p.suffix.lower() == ".mp4", p.stat().st_mtime_ns), reverse=True)
        return changed[0].name
    return ""


def _download_worker(job_id, url, height=None):
    with JOBS_LOCK:
        JOBS[job_id]["status"] = "running"
    try:
        client = _make_client()
        filename = _call_download(client, url, height=height)
        with JOBS_LOCK:
            JOBS[job_id]["status"] = "done"
            JOBS[job_id]["filename"] = filename
    except Exception as exc:
        with JOBS_LOCK:
            JOBS[job_id]["status"] = "error"
            JOBS[job_id]["error"] = str(exc)


def _list_downloads():
    if not DOWNLOAD_DIR.is_dir():
        return []
    files = [p for p in DOWNLOAD_DIR.iterdir() if p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
    return [
        {"name": p.name, "size": p.stat().st_size, "url": f"/downloads/{quote(p.name)}"}
        for p in files
    ]


class WebHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_json(self, status, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0 or length > 65536:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_download(self, req_path):
        rel = unquote(req_path[len("/downloads/"):])
        if not rel or "/" in rel or "\\" in rel:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        root = DOWNLOAD_DIR.resolve()
        target = (root / rel).resolve()
        if target.parent != root or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        size = target.stat().st_size
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        start = 0
        end = size - 1
        status = HTTPStatus.OK
        range_header = self.headers.get("Range")
        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
            if match:
                s_str, e_str = match.groups()
                if s_str:
                    start = int(s_str)
                    end = int(e_str) if e_str else size - 1
                elif e_str:
                    start = max(0, size - int(e_str))
                    end = size - 1
                if s_str or e_str:
                    if start > end or start >= size:
                        self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.end_headers()
                        return
                    end = min(end, size - 1)
                    status = HTTPStatus.PARTIAL_CONTENT
        length = max(0, end - start + 1)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with target.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/health":
            self._send_json(HTTPStatus.OK, _check_health())
            return
        if parsed.path == "/api/jobs":
            with JOBS_LOCK:
                jobs = [
                    dict(j)
                    for j in sorted(JOBS.values(), key=lambda j: j["created_at"], reverse=True)[:20]
                ]
            self._send_json(HTTPStatus.OK, {"jobs": jobs, "files": _list_downloads()})
            return
        if parsed.path.startswith("/downloads/"):
            self._serve_download(parsed.path)
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            payload = self._read_json()
        except Exception:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
            return
        url = str(payload.get("url") or "").strip()
        if not _is_http_url(url):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Valid http/https URL required"})
            return
        res_label, res_height = _parse_resolution(payload.get("resolution"))
        if parsed.path == "/api/stream":
            try:
                client = _make_client()
                self._send_json(HTTPStatus.OK, _call_stream(client, url, res_height))
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return
        if parsed.path == "/api/download":
            job_id = uuid.uuid4().hex[:8]
            job = {
                "id": job_id,
                "url": url,
                "resolution": res_label,
                "status": "queued",
                "filename": "",
                "error": "",
                "created_at": time.time(),
            }
            with JOBS_LOCK:
                JOBS[job_id] = job
                job_copy = dict(job)
            threading.Thread(target=_download_worker, args=(job_id, url, res_height), daemon=True).start()
            self._send_json(HTTPStatus.ACCEPTED, {"job": job_copy})
            return
        self.send_error(HTTPStatus.NOT_FOUND)


def main():
    _load_env()
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), WebHandler)
    print(f"Listening on http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
