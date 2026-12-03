#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import Any

from yt_client import Settings, YTClient, YTClientError, configure_logging, load_env_file

log = logging.getLogger("cli")


def human_size(value: float | int | None) -> str:
    if not value:
        return "?"
    size = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024 or unit == "TiB":
            return f"{size:.1f}{unit}" if unit != "B" else f"{int(size)}B"
        size /= 1024
    return "?"


def human_duration(seconds: int | float | None) -> str:
    if not seconds:
        return "?"
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def resolution(fmt: dict[str, Any]) -> str:
    if not fmt.get("has_video"):
        return "audio"
    if fmt.get("width") and fmt.get("height"):
        return f"{fmt['width']}x{fmt['height']}"
    if fmt.get("height"):
        return f"{fmt['height']}p"
    return "?"


def render_formats(formats: list[dict[str, Any]]) -> str:
    lines = [f"{'ID':<10} {'EXT':<5} {'RES':<10} {'FPS':>4} {'VCODEC':<14} {'ACODEC':<12} {'SIZE':>10} {'PROTO':<8}"]
    ordered = sorted(
        formats,
        key=lambda item: (item["has_video"], item["height"] or 0, item["fps"] or 0, item["tbr"] or 0),
    )
    for fmt in ordered:
        vcodec = (fmt["vcodec"] or "none") if fmt["has_video"] else "none"
        acodec = (fmt["acodec"] or "none") if fmt["has_audio"] else "none"
        lines.append(
            f"{str(fmt['format_id'] or '?'):<10} {str(fmt['ext'] or '?'):<5} {resolution(fmt):<10} "
            f"{str(int(fmt['fps'])) if fmt['fps'] else '':>4} {vcodec[:14]:<14} {acodec[:12]:<12} "
            f"{human_size(fmt['filesize']):>10} {str(fmt['protocol'] or '')[:8]:<8}"
        )
    return "\n".join(lines)


def make_progress():
    state = {"bucket": -1}
    interactive = sys.stderr.isatty()

    def hook(data: dict[str, Any]) -> None:
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            done = data.get("downloaded_bytes") or 0
            if not total:
                return
            percent = int(done * 100 / total)
            eta = data.get("eta")
            line = (
                f"{percent:3d}% {human_size(done)}/{human_size(total)} "
                f"{human_size(data.get('speed'))}/s eta {eta if eta is not None else '?'}s"
            )
            if interactive:
                sys.stderr.write("\r" + line.ljust(72))
                sys.stderr.flush()
            elif percent // 10 != state["bucket"]:
                state["bucket"] = percent // 10
                print(line, file=sys.stderr)
        elif status == "finished":
            state["bucket"] = -1
            if interactive:
                sys.stderr.write("\n")
            print(f"finished: {os.path.basename(data.get('filename') or '')}", file=sys.stderr)

    return hook


def cmd_info(client: YTClient, url: str, as_json: bool) -> int:
    info = client.inspect_formats(url)
    if as_json:
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return 0
    print(f"title      {info['title']}")
    print(f"id         {info['id']}")
    print(f"uploader   {info['uploader']}")
    print(f"duration   {human_duration(info['duration'])}")
    print(f"client     {info['client']} (cookies: {'yes' if info['cookies_used'] else 'no'})")
    heights = ", ".join(f"{height}p" for height in info["heights"]) or "none"
    print(f"heights    {heights}")
    print(f"audio      {'yes' if info['has_audio'] else 'no'}")
    print()
    print(render_formats(info["formats"]))
    return 0


def cmd_streams(client: YTClient, url: str, max_height: int | None, as_json: bool) -> int:
    result = client.get_stream_urls(url, max_height=max_height)
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    print(f"title   {result['title']}")
    print(f"client  {result['client']} (cookies: {'yes' if result['cookies_used'] else 'no'})")
    for stream in result["streams"]:
        height = f"{stream['height']}p" if stream["height"] else "-"
        print(f"\n[{stream['kind']}] format={stream['format_id']} {height} {stream['vcodec']}/{stream['acodec']}")
        print(stream["url"])
    return 0


def cmd_download(client: YTClient, url: str, output_dir: str | None, max_height: int | None, as_json: bool) -> int:
    result = client.download(url, output_dir=output_dir, max_height=max_height, progress=make_progress())
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        log.info(
            "saved %s (%s, client=%s, cookies=%s)",
            result["path"],
            human_size(result["filesize"]),
            result["client"],
            "yes" if result["cookies_used"] else "no",
        )
        print(result["path"])
    return 0


def qualifies(result: dict[str, Any], height: int) -> bool:
    return bool(result["ok"] and result["has_video"] and result["has_audio"] and (result["best_height"] or 0) >= height)


def print_environment(env: dict[str, Any]) -> None:
    provider = env["provider"]
    if provider["ok"]:
        provider_line = f"OK (version {provider['version'] or '?'}, {provider['url']})"
    else:
        provider_line = f"UNREACHABLE ({provider['url']}: {provider['error']})"
    print("== Environment ==")
    print(f"python         {env['python']}")
    print(f"yt-dlp         {env['yt_dlp']}")
    print(f"pot plugin     {env['pot_plugin'] or 'MISSING'}")
    print(f"pot server     {provider_line}")
    print(f"deno           {env['deno'] or 'MISSING'}")
    print(f"ffmpeg         {env['ffmpeg'] or 'MISSING'}")
    print(f"proxy          {env['proxy'] or 'none'}")
    print(f"cookies        {'configured' if env['cookies_configured'] else 'not configured'}")
    print(f"clients        {', '.join(env['clients'])}")


def print_probes(title: str, results: list[dict[str, Any]]) -> None:
    print(f"\n== {title} ==")
    for item in results:
        if item["ok"]:
            heights = ",".join(f"{height}p" for height in item["heights"][:4]) or "-"
            print(
                f"{item['client']:<8} OK    best={item['best_height'] or 0}p "
                f"audio={'yes' if item['has_audio'] else 'no'} formats={item['formats']} "
                f"heights={heights} ({item['elapsed']}s)"
            )
        else:
            print(f"{item['client']:<8} FAIL  {item['error']} ({item['elapsed']}s)")


def cmd_check(client: YTClient, url: str, as_json: bool) -> int:
    env = client.environment_report()
    anonymous = client.probe(url)
    with_cookies: list[dict[str, Any]] = []
    if not any(qualifies(item, 720) for item in anonymous) and env["cookies_configured"]:
        try:
            with_cookies = client.probe(url, use_cookies=True)
        except YTClientError as exc:
            with_cookies = [
                {
                    "client": "cookies",
                    "cookies": True,
                    "ok": False,
                    "best_height": None,
                    "heights": [],
                    "has_video": False,
                    "has_audio": False,
                    "formats": 0,
                    "elapsed": 0.0,
                    "error": str(exc),
                }
            ]

    combined = anonymous + with_cookies
    best = max((item["best_height"] or 0 for item in combined if qualifies(item, 1)), default=0)
    ffmpeg_missing = env["ffmpeg"] is None
    passed = best >= 720 and not ffmpeg_missing
    if ffmpeg_missing:
        verdict = "FAIL: ffmpeg is missing, video and audio cannot be merged"
    elif best >= 1080:
        verdict = f"PASS: {best}p video and audio streams are accessible"
    elif best >= 720:
        verdict = f"PASS: {best}p video and audio streams are accessible (1080p not offered)"
    else:
        verdict = "FAIL: no 720p+ video with audio is accessible from this host"

    if as_json:
        print(
            json.dumps(
                {
                    "url": url,
                    "environment": env,
                    "anonymous": anonymous,
                    "cookies": with_cookies,
                    "best_height": best,
                    "passed": passed,
                    "verdict": verdict,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0 if passed else 1

    print_environment(env)
    print(f"\ntest url       {url}")
    print_probes("Client probe (no cookies)", anonymous)
    if with_cookies:
        print_probes("Client probe (cookie fallback)", with_cookies)
    print(f"\nRESULT: {verdict}")
    if not env["provider"]["ok"]:
        print("WARNING: PO token server is unreachable; web/mweb formats may be missing", file=sys.stderr)
    if env["deno"] is None:
        print("WARNING: deno was not found; JS challenges cannot be solved", file=sys.stderr)
    return 0 if passed else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cli.py",
        description="Inspect, stream and download YouTube videos with PO tokens, client rotation and cookie fallback.",
    )
    parser.add_argument("--url", help="YouTube video URL")
    parser.add_argument("--info", action="store_true", help="list available formats for --url")
    parser.add_argument("--streams", action="store_true", help="print direct best video and audio stream URLs for --url")
    parser.add_argument("--check", action="store_true", help="verify connectivity and 1080p/720p video + audio access")
    parser.add_argument("--output-dir", help="download directory (default: DOWNLOAD_DIR)")
    parser.add_argument("--max-height", type=int, help="cap video height, for example 1080")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--verbose", action="store_true", help="debug logging")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.check and not args.url:
        parser.print_usage(sys.stderr)
        print("error: provide --check or --url URL", file=sys.stderr)
        return 2
    if (args.info or args.streams) and not args.url:
        print("error: --info and --streams require --url", file=sys.stderr)
        return 2
    if args.info and args.streams:
        print("error: use either --info or --streams, not both", file=sys.stderr)
        return 2

    load_env_file()
    configure_logging("DEBUG" if args.verbose else None)

    try:
        settings = Settings.from_env()
    except ValueError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    client = YTClient(settings)

    try:
        status = client.wait_for_provider(settings.provider_wait)
        if not status["ok"]:
            log.warning("PO token server not reachable at %s: %s", status["url"], status["error"])
        if args.check:
            return cmd_check(client, args.url or settings.check_url, args.json)
        if args.info:
            return cmd_info(client, args.url, args.json)
        if args.streams:
            return cmd_streams(client, args.url, args.max_height, args.json)
        return cmd_download(client, args.url, args.output_dir, args.max_height, args.json)
    except YTClientError as exc:
        print(f"error: {exc}", file=sys.stderr)
        for line in exc.attempts[-6:]:
            print(f"  - {line}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())