from __future__ import annotations

import atexit
import base64
import binascii
import importlib.metadata
import json
import logging
import os
import platform
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yt_dlp
from yt_dlp.version import __version__ as YT_DLP_VERSION

__all__ = [
    "Settings",
    "YTClient",
    "YTClientError",
    "CookieVault",
    "build_format_selector",
    "configure_logging",
    "load_env_file",
    "mask_proxy",
]

logger = logging.getLogger("yt_client")

DEFAULT_CLIENTS = ("web", "mweb", "tv", "android")
COOKIE_INCOMPATIBLE_CLIENTS = frozenset({"android", "android_vr", "android_testsuite", "ios"})
COOKIE_FALLBACK_CLIENTS = ("web", "mweb", "tv")
PROXY_SCHEMES = ("socks5://", "socks5h://", "socks4://", "socks4a://", "http://", "https://")
MERGE_FORMATS = frozenset({"mkv", "mp4", "webm", "mov", "avi", "flv"})
FETCH_POT_MODES = frozenset({"auto", "always", "never"})
DEFAULT_OUTPUT_TEMPLATE = "%(title).180B [%(id)s].%(ext)s"
DEFAULT_CHECK_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

FATAL_MARKERS = (
    "unsupported url",
    "is not a valid url",
    "incomplete youtube id",
    "removed by the uploader",
    "account associated with this video has been terminated",
    "not made this video available in your country",
    "blocked it in your country",
    "live event will begin",
    "premieres in",
    "no space left on device",
)
LOGIN_MARKERS = (
    "sign in to confirm",
    "not a bot",
    "login required",
    "log in",
    "sign in",
    "confirm your age",
    "age-restricted",
    "members-only",
    "private video",
    "--cookies",
)
ROTATE_MARKERS = (
    "requested format is not available",
    "only images are available",
    "no downloadable video",
    "no video formats found",
    "precondition check failed",
)

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_ACTIVE_COOKIE_FILES: set[str] = set()
_ACTIVE_LOCK = threading.Lock()
_COOKIE_LOCK = threading.Lock()
_SIGNALS_INSTALLED = False


class YTClientError(Exception):
    def __init__(self, message: str, attempts: list[str] | None = None) -> None:
        super().__init__(message)
        self.attempts = list(attempts or [])

    def __str__(self) -> str:
        base = super().__str__()
        if self.attempts:
            return f"{base}: {self.attempts[-1]}"
        return base


class NoMediaFormatsError(Exception):
    pass


def configure_logging(level: str | None = None) -> None:
    resolved = (level or os.getenv("LOG_LEVEL") or "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, resolved, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def load_env_file(path: str | os.PathLike[str] | None = None) -> None:
    candidate = Path(path) if path else Path(__file__).resolve().parent / ".env"
    if not candidate.is_file():
        return
    for raw in candidate.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None:
        return default
    value = value.strip()
    return value if value else default


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


def _env_list(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = _env(name)
    if raw is None:
        return default
    values = (item.strip().lower() for item in raw.split(","))
    return tuple(dict.fromkeys(item for item in values if item))


def _find_deno() -> str | None:
    configured = _env("DENO_PATH")
    if configured:
        return configured
    found = shutil.which("deno")
    if found:
        return found
    fallback = Path.home() / ".deno" / "bin" / "deno"
    return str(fallback) if fallback.is_file() else None


def mask_proxy(url: str) -> str:
    return re.sub(r"//[^/@]+@", "//***@", url)


@dataclass(frozen=True)
class Settings:
    proxy_url: str | None
    cookies_b64: str | None
    cookies_path: str
    bgutil_url: str
    provider_wait: float
    clients: tuple[str, ...]
    fetch_pot: str
    download_dir: str
    output_template: str
    merge_format: str
    max_height: int | None
    min_height: int | None
    concurrent_fragments: int
    max_attempts: int
    retry_delay: float
    socket_timeout: int
    http_chunk_size: int
    remote_components: tuple[str, ...]
    deno_path: str | None
    ffmpeg_path: str | None
    check_url: str

    @classmethod
    def from_env(cls) -> "Settings":
        proxy = _env("PROXY_URL")
        if proxy and not proxy.lower().startswith(PROXY_SCHEMES):
            raise ValueError("PROXY_URL must start with socks5://, socks5h://, socks4://, http:// or https://")

        fetch_pot = (_env("YT_FETCH_POT", "auto") or "auto").lower()
        if fetch_pot not in FETCH_POT_MODES:
            raise ValueError("YT_FETCH_POT must be one of: auto, always, never")

        merge_format = (_env("YT_MERGE_FORMAT", "mkv") or "mkv").lower()
        if merge_format not in MERGE_FORMATS:
            raise ValueError(f"YT_MERGE_FORMAT must be one of: {', '.join(sorted(MERGE_FORMATS))}")

        clients = _env_list("YT_CLIENTS", DEFAULT_CLIENTS)
        if not clients:
            raise ValueError("YT_CLIENTS must list at least one player client")

        default_cookie_path = os.path.join(tempfile.gettempdir(), "cookies.txt") if os.name == "nt" else "/dev/shm/cookies.txt"

        return cls(
            proxy_url=proxy,
            cookies_b64=_env("YT_COOKIES_BASE64"),
            cookies_path=_env("YT_COOKIES_PATH", default_cookie_path) or default_cookie_path,
            bgutil_url=(_env("BGUTIL_BASE_URL", "http://127.0.0.1:4416") or "http://127.0.0.1:4416").rstrip("/"),
            provider_wait=max(0.0, _env_float("BGUTIL_WAIT_SECONDS", 30.0)),
            clients=clients,
            fetch_pot=fetch_pot,
            download_dir=_env("DOWNLOAD_DIR", "./downloads") or "./downloads",
            output_template=_env("YT_OUTPUT_TEMPLATE", DEFAULT_OUTPUT_TEMPLATE) or DEFAULT_OUTPUT_TEMPLATE,
            merge_format=merge_format,
            max_height=_env_int("YT_MAX_HEIGHT", 0) or None,
            min_height=_env_int("YT_MIN_HEIGHT", 0) or None,
            concurrent_fragments=max(1, _env_int("YT_CONCURRENT_FRAGMENTS", 8)),
            max_attempts=max(1, _env_int("YT_MAX_ATTEMPTS", 2)),
            retry_delay=max(0.0, _env_float("YT_RETRY_DELAY", 2.0)),
            socket_timeout=max(5, _env_int("YT_SOCKET_TIMEOUT", 30)),
            http_chunk_size=max(0, _env_int("YT_HTTP_CHUNK_SIZE", 10485760)),
            remote_components=tuple(
                item.strip() for item in (_env("YT_REMOTE_COMPONENTS", "") or "").split(",") if item.strip()
            ),
            deno_path=_find_deno(),
            ffmpeg_path=_env("FFMPEG_PATH"),
            check_url=_env("YT_CHECK_URL", DEFAULT_CHECK_URL) or DEFAULT_CHECK_URL,
        )


class _YDLLogger:
    def debug(self, msg: str) -> None:
        logger.debug(msg)

    def info(self, msg: str) -> None:
        logger.debug(msg)

    def warning(self, msg: str) -> None:
        logger.warning(msg)

    def error(self, msg: str) -> None:
        logger.debug(msg)


def _clean_message(exc: BaseException) -> str:
    text = _ANSI_RE.sub("", str(exc) or exc.__class__.__name__)
    text = re.sub(r"^\s*ERROR:\s*", "", text)
    return " ".join(text.split())[:600]


def _classify(message: str) -> str:
    text = message.lower()
    if any(marker in text for marker in FATAL_MARKERS):
        return "fatal"
    if any(marker in text for marker in LOGIN_MARKERS):
        return "login"
    if any(marker in text for marker in ROTATE_MARKERS):
        return "rotate"
    return "retry"


def _shred(path: str) -> None:
    try:
        size = os.path.getsize(path)
        with open(path, "r+b") as handle:
            handle.write(b"\0" * size)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        pass
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("could not delete %s: %s", path, exc)


def _purge_all() -> None:
    with _ACTIVE_LOCK:
        paths = list(_ACTIVE_COOKIE_FILES)
        _ACTIVE_COOKIE_FILES.clear()
    for path in paths:
        _shred(path)


def _make_signal_handler(previous: Any) -> Callable[[int, Any], None]:
    def handler(signum: int, frame: Any) -> None:
        _purge_all()
        if callable(previous):
            previous(signum, frame)
            return
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    return handler


def _install_signal_handlers() -> None:
    global _SIGNALS_INSTALLED
    if _SIGNALS_INSTALLED or threading.current_thread() is not threading.main_thread():
        return
    _SIGNALS_INSTALLED = True
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        previous = signal.getsignal(sig)
        if previous == signal.SIG_IGN:
            continue
        signal.signal(sig, _make_signal_handler(previous))


atexit.register(_purge_all)


class CookieVault:
    def __init__(self, encoded: str, path: str) -> None:
        self._encoded = encoded
        self.path = path

    def _decode(self) -> str:
        try:
            text = base64.b64decode(self._encoded, validate=False).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
            raise YTClientError("YT_COOKIES_BASE64 is not valid base64-encoded UTF-8 text") from exc
        text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        if "\t" not in text:
            raise YTClientError("YT_COOKIES_BASE64 does not contain Netscape-format cookie entries")
        if not text.lstrip().startswith(("# Netscape HTTP Cookie File", "# HTTP Cookie File")):
            text = "# Netscape HTTP Cookie File\n" + text
        return text + "\n"

    def materialize(self) -> str:
        content = self._decode()
        directory = os.path.dirname(self.path) or "."
        if not os.path.isdir(directory):
            raise YTClientError(f"cookie directory {directory} does not exist")
        _install_signal_handlers()
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self.path, flags, 0o600)
        except OSError as exc:
            raise YTClientError(f"cannot create cookie file {self.path}: {exc.strerror or exc}") from exc
        with _ACTIVE_LOCK:
            _ACTIVE_COOKIE_FILES.add(self.path)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
        except Exception:
            self.destroy()
            raise
        return self.path

    def destroy(self) -> None:
        _shred(self.path)
        with _ACTIVE_LOCK:
            _ACTIVE_COOKIE_FILES.discard(self.path)

    def __enter__(self) -> str:
        return self.materialize()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.destroy()


def build_format_selector(max_height: int | None, min_height: int | None) -> str:
    conditions = ""
    if min_height:
        conditions += f"[height>={int(min_height)}]"
    if max_height:
        conditions += f"[height<=?{int(max_height)}]"
    return f"bv*{conditions}+ba/b{conditions}"


def _has_codec(value: Any) -> bool:
    return bool(value) and value != "none"


def _is_media(fmt: dict[str, Any]) -> bool:
    if fmt.get("protocol") == "mhtml" or fmt.get("ext") == "mhtml" or fmt.get("format_note") == "storyboard":
        return False
    return _has_codec(fmt.get("vcodec")) or _has_codec(fmt.get("acodec"))


def _summarize_format(fmt: dict[str, Any]) -> dict[str, Any]:
    return {
        "format_id": fmt.get("format_id"),
        "ext": fmt.get("ext"),
        "protocol": fmt.get("protocol"),
        "width": fmt.get("width"),
        "height": fmt.get("height"),
        "fps": fmt.get("fps"),
        "vcodec": fmt.get("vcodec"),
        "acodec": fmt.get("acodec"),
        "tbr": fmt.get("tbr"),
        "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
        "note": fmt.get("format_note"),
        "has_video": _has_codec(fmt.get("vcodec")),
        "has_audio": _has_codec(fmt.get("acodec")),
    }


def _summarize_info(info: dict[str, Any]) -> dict[str, Any]:
    formats = [_summarize_format(item) for item in info.get("formats") or [] if _is_media(item)]
    heights = sorted({item["height"] for item in formats if item["has_video"] and item["height"]}, reverse=True)
    return {
        "id": info.get("id"),
        "title": info.get("title"),
        "uploader": info.get("uploader"),
        "duration": info.get("duration"),
        "is_live": bool(info.get("is_live")),
        "webpage_url": info.get("webpage_url"),
        "formats": formats,
        "heights": heights,
        "best_height": heights[0] if heights else None,
        "has_video": any(item["has_video"] for item in formats),
        "has_audio": any(item["has_audio"] for item in formats),
    }


def _final_path(info: dict[str, Any]) -> str:
    for item in info.get("requested_downloads") or []:
        candidate = item.get("filepath") or item.get("_filename")
        if candidate and os.path.isfile(candidate):
            return candidate
    candidate = info.get("filepath") or info.get("_filename")
    if candidate and os.path.isfile(candidate):
        return candidate
    raise RuntimeError("download finished but the output file could not be located")


def _tool_version(command: list[str]) -> str | None:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    output = (completed.stdout or completed.stderr).strip()
    return output.splitlines()[0] if output else None


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


class YTClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.from_env()

    def _ffmpeg(self) -> str:
        path = self.settings.ffmpeg_path or shutil.which("ffmpeg")
        if not path:
            raise YTClientError("ffmpeg was not found in PATH (set FFMPEG_PATH or install ffmpeg)")
        return path

    def _base_opts(self, client: str, cookiefile: str | None) -> dict[str, Any]:
        s = self.settings
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": False,
            "noprogress": True,
            "logger": _YDLLogger(),
            "verbose": logger.isEnabledFor(logging.DEBUG),
            "noplaylist": True,
            "retries": 10,
            "fragment_retries": 10,
            "extractor_retries": 3,
            "file_access_retries": 5,
            "continuedl": True,
            "socket_timeout": s.socket_timeout,
            "concurrent_fragment_downloads": s.concurrent_fragments,
            "http_chunk_size": s.http_chunk_size,
            "js_runtimes": {"deno": {"path": s.deno_path} if s.deno_path else {}},
            "extractor_args": {
                "youtube": {"player_client": [client], "fetch_pot": [s.fetch_pot]},
                "youtubepot-bgutilhttp": {"base_url": [s.bgutil_url]},
            },
        }
        if s.remote_components:
            opts["remote_components"] = list(s.remote_components)
        if s.proxy_url:
            opts["proxy"] = s.proxy_url
        if cookiefile:
            opts["cookiefile"] = cookiefile
        ffmpeg = s.ffmpeg_path or shutil.which("ffmpeg")
        if ffmpeg:
            opts["ffmpeg_location"] = ffmpeg
        return opts

    def _rotate(
        self,
        operation: Callable[[dict[str, Any], str], Any],
        clients: list[str] | tuple[str, ...],
        cookiefile: str | None,
        stage: str,
        trail: list[str],
    ) -> tuple[bool, Any, str | None, bool]:
        s = self.settings
        login_hit = False
        for client in clients:
            for attempt in range(1, s.max_attempts + 1):
                logger.info("[%s] client=%s attempt=%d/%d", stage, client, attempt, s.max_attempts)
                try:
                    value = operation(self._base_opts(client, cookiefile), client)
                    return True, value, client, login_hit
                except Exception as exc:
                    message = _clean_message(exc)
                    kind = _classify(message)
                    trail.append(f"{stage}/{client}#{attempt}: {message}")
                    logger.warning("[%s] client=%s attempt=%d failed (%s): %s", stage, client, attempt, kind, message)
                    if kind == "fatal":
                        raise YTClientError(message, trail) from exc
                    if kind == "login":
                        login_hit = True
                        break
                    if kind == "rotate":
                        break
                    if attempt < s.max_attempts:
                        time.sleep(s.retry_delay * attempt)
        return False, None, None, login_hit

    def _run(self, operation: Callable[[dict[str, Any], str], Any]) -> tuple[Any, dict[str, Any]]:
        s = self.settings
        trail: list[str] = []
        ok, value, client, login_hit = self._rotate(operation, s.clients, None, "anonymous", trail)
        if ok:
            return value, {"client": client, "cookies_used": False}

        if login_hit and s.cookies_b64:
            clients = [item for item in s.clients if item not in COOKIE_INCOMPATIBLE_CLIENTS]
            clients = clients or list(COOKIE_FALLBACK_CLIENTS)
            logger.info("YouTube enforced login; falling back to cookies with clients: %s", ", ".join(clients))
            vault = CookieVault(s.cookies_b64, s.cookies_path)
            with _COOKIE_LOCK:
                try:
                    cookiefile = vault.materialize()
                except YTClientError as exc:
                    trail.append(f"cookies: {exc}")
                    raise YTClientError("all extraction attempts failed", trail) from exc
                try:
                    ok, value, client, _ = self._rotate(operation, clients, cookiefile, "cookies", trail)
                finally:
                    vault.destroy()
            if ok:
                return value, {"client": client, "cookies_used": True}
        elif login_hit:
            trail.append("login enforced by YouTube but YT_COOKIES_BASE64 is not set")

        raise YTClientError("all extraction attempts failed", trail)

    def _extract_summary(self, opts: dict[str, Any], url: str) -> dict[str, Any]:
        run_opts = {**opts, "ignore_no_formats_error": True, "skip_download": True}
        with yt_dlp.YoutubeDL(run_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            info = ydl.sanitize_info(info) if info else None
        if not info:
            raise NoMediaFormatsError("no information was returned for this URL")
        summary = _summarize_info(info)
        if not summary["formats"]:
            raise NoMediaFormatsError("no downloadable video/audio formats were returned (only images or storyboards)")
        return summary

    def inspect_formats(self, url: str) -> dict[str, Any]:
        min_height = self.settings.min_height

        def operation(opts: dict[str, Any], client: str) -> dict[str, Any]:
            summary = self._extract_summary(opts, url)
            if min_height and (summary["best_height"] or 0) < min_height:
                raise NoMediaFormatsError(
                    f"requested format is not available: best height {summary['best_height']}p is below {min_height}p"
                )
            return summary

        summary, meta = self._run(operation)
        return {**summary, **meta}

    def get_stream_urls(self, url: str, max_height: int | None = None) -> dict[str, Any]:
        s = self.settings
        selector = build_format_selector(max_height or s.max_height, s.min_height)

        def operation(opts: dict[str, Any], client: str) -> dict[str, Any]:
            run_opts = {**opts, "format": selector, "skip_download": True}
            with yt_dlp.YoutubeDL(run_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                info = ydl.sanitize_info(info) if info else None
            if not info:
                raise NoMediaFormatsError("no information was returned for this URL")
            streams = []
            for fmt in info.get("requested_formats") or [info]:
                if not fmt.get("url"):
                    continue
                has_video = _has_codec(fmt.get("vcodec"))
                has_audio = _has_codec(fmt.get("acodec"))
                streams.append(
                    {
                        "kind": "muxed" if has_video and has_audio else "video" if has_video else "audio",
                        "format_id": fmt.get("format_id"),
                        "ext": fmt.get("ext"),
                        "protocol": fmt.get("protocol"),
                        "height": fmt.get("height"),
                        "fps": fmt.get("fps"),
                        "vcodec": fmt.get("vcodec"),
                        "acodec": fmt.get("acodec"),
                        "filesize": fmt.get("filesize") or fmt.get("filesize_approx"),
                        "url": fmt["url"],
                        "http_headers": fmt.get("http_headers") or info.get("http_headers") or {},
                    }
                )
            if not streams:
                raise NoMediaFormatsError("no downloadable video/audio formats were returned")
            return {
                "id": info.get("id"),
                "title": info.get("title"),
                "duration": info.get("duration"),
                "streams": streams,
            }

        result, meta = self._run(operation)
        return {**result, **meta}

    def download(
        self,
        url: str,
        output_dir: str | None = None,
        max_height: int | None = None,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        s = self.settings
        ffmpeg = self._ffmpeg()
        target = Path(output_dir or s.download_dir).expanduser().resolve()
        target.mkdir(parents=True, exist_ok=True)
        selector = build_format_selector(max_height or s.max_height, s.min_height)
        hooks = [progress] if progress else []

        def operation(opts: dict[str, Any], client: str) -> dict[str, Any]:
            run_opts = {
                **opts,
                "format": selector,
                "merge_output_format": s.merge_format,
                "outtmpl": {"default": s.output_template},
                "paths": {"home": str(target)},
                "progress_hooks": hooks,
                "ffmpeg_location": ffmpeg,
            }
            with yt_dlp.YoutubeDL(run_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                info = ydl.sanitize_info(info) if info else None
            if not info:
                raise NoMediaFormatsError("no information was returned for this URL")
            path = _final_path(info)
            return {
                "path": path,
                "id": info.get("id"),
                "title": info.get("title"),
                "duration": info.get("duration"),
                "height": info.get("height"),
                "filesize": os.path.getsize(path),
            }

        result, meta = self._run(operation)
        return {**result, **meta}

    def _probe_one(self, url: str, client: str, cookiefile: str | None) -> dict[str, Any]:
        started = time.monotonic()
        base = {"client": client, "cookies": bool(cookiefile)}
        try:
            summary = self._extract_summary(self._base_opts(client, cookiefile), url)
        except Exception as exc:
            return {
                **base,
                "ok": False,
                "best_height": None,
                "heights": [],
                "has_video": False,
                "has_audio": False,
                "formats": 0,
                "elapsed": round(time.monotonic() - started, 2),
                "error": _clean_message(exc),
            }
        return {
            **base,
            "ok": True,
            "best_height": summary["best_height"],
            "heights": summary["heights"],
            "has_video": summary["has_video"],
            "has_audio": summary["has_audio"],
            "formats": len(summary["formats"]),
            "elapsed": round(time.monotonic() - started, 2),
            "error": None,
        }

    def probe(self, url: str, clients: list[str] | None = None, use_cookies: bool = False) -> list[dict[str, Any]]:
        chosen = list(clients or self.settings.clients)
        if not use_cookies:
            return [self._probe_one(url, client, None) for client in chosen]
        if not self.settings.cookies_b64:
            raise YTClientError("YT_COOKIES_BASE64 is not set")
        chosen = [item for item in chosen if item not in COOKIE_INCOMPATIBLE_CLIENTS] or list(COOKIE_FALLBACK_CLIENTS)
        vault = CookieVault(self.settings.cookies_b64, self.settings.cookies_path)
        with _COOKIE_LOCK:
            cookiefile = vault.materialize()
            try:
                return [self._probe_one(url, client, cookiefile) for client in chosen]
            finally:
                vault.destroy()

    def provider_status(self, timeout: float = 3.0) -> dict[str, Any]:
        endpoint = self.settings.bgutil_url.rstrip("/") + "/ping"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(endpoint, timeout=timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
        except Exception as exc:
            return {"ok": False, "url": endpoint, "version": None, "uptime": None, "error": _clean_message(exc)}
        try:
            payload = json.loads(body or "{}")
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        return {
            "ok": True,
            "url": endpoint,
            "version": payload.get("version"),
            "uptime": payload.get("server_uptime"),
            "error": None,
        }

    def wait_for_provider(self, timeout: float | None = None) -> dict[str, Any]:
        limit = self.settings.provider_wait if timeout is None else timeout
        deadline = time.monotonic() + max(0.0, limit)
        while True:
            status = self.provider_status()
            if status["ok"] or time.monotonic() >= deadline:
                return status
            time.sleep(1.0)

    def environment_report(self) -> dict[str, Any]:
        s = self.settings
        ffmpeg = s.ffmpeg_path or shutil.which("ffmpeg")
        return {
            "python": platform.python_version(),
            "yt_dlp": YT_DLP_VERSION,
            "pot_plugin": _package_version("bgutil-ytdlp-pot-provider"),
            "deno": _tool_version([s.deno_path, "--version"]) if s.deno_path else None,
            "ffmpeg": _tool_version([ffmpeg, "-version"]) if ffmpeg else None,
            "proxy": mask_proxy(s.proxy_url) if s.proxy_url else None,
            "cookies_configured": bool(s.cookies_b64),
            "clients": list(s.clients),
            "provider": self.provider_status(),
        }