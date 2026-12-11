#!/usr/bin/env python3
"""
video_download.py - Video link downloader distilled from SnapAny (henghengman-desktop).

SnapAny pipeline (reverse-engineered):
    Browser extension (URL + cookies via native messaging)
      -> yt-dlp --dump-single-json  (extract Post/Media metadata)
      -> Go segmented downloader    (HLS/DASH/HTTP, AES-128-CBC, concurrent, resume)
      -> ffmpeg                     (merge video+audio, transcode, convert)

This script reproduces the same pipeline with yt-dlp + ffmpeg, which are the
exact open-source engines SnapAny bundles (see references/snapany-architecture.md).

Subcommands:
    doctor   Check / bootstrap yt-dlp and ffmpeg
    extract  Probe a link and print structured metadata + formats (no download)
    formats  List available formats in a compact table
    download Download one or more links (video / audio / image / best)
    convert  Convert / merge local media files with ffmpeg
    batch    Download many links from a text file (one URL per line)

Examples:
    python video_download.py doctor
    python video_download.py extract "https://www.youtube.com/watch?v=..."
    python video_download.py formats "https://www.youtube.com/watch?v=..."
    python video_download.py download "URL" --media-type video -o ./downloads
    python video_download.py download "URL" --media-type audio --cookies-from-browser chrome
    python video_download.py batch urls.txt -o ./downloads --concurrent-fragments 8
    python video_download.py convert a.mp4 --to mp3
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------- #
# Constants / configuration
# --------------------------------------------------------------------------- #

YTDLP_MIN_VERSION = "2024.01.01"
DEFAULT_OUTPUT_DIR = Path.cwd() / "downloads"
MEDIA_TYPES = ("video", "audio", "image", "best")

# SnapAny default filename template: post title + serial number
DEFAULT_TEMPLATE = "%(title)s [%(id)s].%(ext)s"

# Formats that carry both video and audio in a single file
PROGRESSIVE_KEYS = ("bv*+ba", "bestvideo+bestaudio", "best")


# --------------------------------------------------------------------------- #
# Tool discovery / bootstrap (mirrors SnapAny componentupdate)
# --------------------------------------------------------------------------- #

def _run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=False, text=True,
                          encoding="utf-8", errors="replace", **kw)


def find_yt_dlp_module() -> bool:
    try:
        import yt_dlp  # noqa: F401
        return True
    except ImportError:
        return False


def ensure_yt_dlp() -> None:
    """Install yt-dlp via pip if not importable. SnapAny ships the same binary."""
    if find_yt_dlp_module():
        return
    print("[bootstrap] yt-dlp not found; installing via pip ...", file=sys.stderr)
    proc = _run([sys.executable, "-m", "pip", "install", "-q", "-U", "yt-dlp"])
    if proc.returncode != 0:
        raise SystemExit(
            "[bootstrap] failed to install yt-dlp. "
            "Run manually: python -m pip install -U yt-dlp"
        )
    if not find_yt_dlp_module():
        raise SystemExit("[bootstrap] yt-dlp installed but still not importable.")


def find_ffmpeg() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    # imageio-ffmpeg bundles a static ffmpeg, same trick used by many wrappers
    try:
        import imageio_ffmpeg  # type: ignore
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def ensure_ffmpeg() -> str:
    exe = find_ffmpeg()
    if exe:
        return exe
    print("[bootstrap] ffmpeg not found; installing imageio-ffmpeg ...", file=sys.stderr)
    proc = _run([sys.executable, "-m", "pip", "install", "-q", "-U", "imageio-ffmpeg"])
    if proc.returncode != 0:
        raise SystemExit(
            "[bootstrap] failed to install ffmpeg. "
            "On Windows: winget install Gyan.FFmpeg  |  macOS: brew install ffmpeg"
        )
    try:
        import imageio_ffmpeg  # type: ignore
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # pragma: no cover
        raise SystemExit(f"[bootstrap] ffmpeg still unavailable: {exc}")


def cmd_doctor(args: argparse.Namespace) -> None:
    ensure_yt_dlp()
    import yt_dlp
    print(f"[ok] yt-dlp {yt_dlp.version.__version__}")
    if getattr(args, "install_ffmpeg", False):
        exe = ensure_ffmpeg()
        print(f"[ok] ffmpeg {exe}")
        return
    exe = find_ffmpeg()
    if exe:
        print(f"[ok] ffmpeg {exe}")
    else:
        print("[warn] ffmpeg not found (needed for merge/convert). "
              "Run: python video_download.py doctor --install-ffmpeg")


# --------------------------------------------------------------------------- #
# yt-dlp option builder
# --------------------------------------------------------------------------- #

def build_ydl_opts(args: argparse.Namespace, *, extract_only: bool = False) -> dict[str, Any]:
    """Translate CLI flags into yt-dlp options, mirroring SnapAny's buildPostCmd."""
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,        # SnapAny: --no-warnings
        "ignoreerrors": True,       # SnapAny: --ignore-errors
        "ignoreconfig": True,       # SnapAny: --ignore-config
        "nocache": True,            # SnapAny: --no-cache-dir
        "socket_timeout": getattr(args, "socket_timeout", 20),
        "retries": getattr(args, "retries", 3),
        "noplaylist": not getattr(args, "playlist", False),
    }

    ffmpeg = find_ffmpeg()

    # Cookies: the single most common cause of failure on login-required sites
    if getattr(args, "cookies_from_browser", None):
        opts["cookiesfrombrowser"] = tuple(args.cookies_from_browser.split(":", 1))
    if getattr(args, "cookies", None):
        opts["cookiefile"] = args.cookies

    if getattr(args, "proxy", None):
        opts["proxy"] = args.proxy

    if getattr(args, "headers", None):
        opts["http_headers"] = parse_headers(args.headers)

    # JS challenge runtime (YouTube SABR / newer bot checks)
    if getattr(args, "js_runtime", None):
        opts["js_runtimes"] = {args.js_runtime: {}}

    if getattr(args, "extractor_args", None):
        # repeatable KEY=VAL
        ea: dict[str, dict[str, list[str]]] = {}
        for item in args.extractor_args:
            key, _, val = item.partition("=")
            if key:
                ea.setdefault(key.split(".")[0], {}).setdefault(key, []).append(val)
        opts["extractor_args"] = ea

    if extract_only:
        opts.update({
            "skip_download": True,       # SnapAny: --dump-single-json style
            "extract_flat": "in_playlist" if getattr(args, "playlist", False) else False,
        })
        return opts

    media_type = getattr(args, "media_type", "video")
    concurrent = getattr(args, "concurrent_fragments", 4)
    opts["concurrent_fragments"] = concurrent   # SnapAny downloader: concurrent segments
    if ffmpeg:
        opts["ffmpeg_location"] = ffmpeg

    if media_type == "audio":
        if getattr(args, "keep_source", False):
            # 保留站点原始音轨（m4a/webm），不做有损转码 —— 供后续 ASR 流水线使用
            opts["format"] = "bestaudio/best"
        else:
            opts.update({
                "format": "bestaudio/best",
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": getattr(args, "audio_format", "mp3"),
                    "preferredquality": str(getattr(args, "audio_quality", 192)),
                }],
            })
    elif media_type == "image":
        opts.update({
            "format": "best",
            "postprocessors": [{"key": "FFmpegThumbnailsConvertor", "format": "jpg"}],
            "writethumbnail": True,
            "skip_download": True,
        })
    else:  # video / best -> merge best video + best audio like SnapAny
        height = getattr(args, "height", None)
        fmt = (f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b"
               if height else "bv*+ba/b")
        opts.update({
            "format": fmt,
            "format_sort": ["res", "fps", "ext:mp4:m4a"],
            "merge_output_format": getattr(args, "merge_format", "mp4"),
            "postprocessors": [{
                "key": "FFmpegVideoConvertor",
                "preferedformat": getattr(args, "merge_format", "mp4"),
            }] if ffmpeg else [],
        })

    outtmpl = getattr(args, "output_template", None) or DEFAULT_TEMPLATE
    outdir = Path(getattr(args, "output_dir", DEFAULT_OUTPUT_DIR)).expanduser()
    outdir.mkdir(parents=True, exist_ok=True)
    opts["outtmpl"] = str(outdir / outtmpl)

    if getattr(args, "write_subs", False):
        opts.update({
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": getattr(args, "sub_langs", ["zh", "en"]),
        })
    if getattr(args, "write_info", False):
        opts["writeinfojson"] = True
    if getattr(args, "no_overwrite", False):
        opts["overwrites"] = False
    return opts


def parse_headers(raw: str | None) -> dict[str, str]:
    """Parse 'A: b|C: d' into a header dict."""
    if not raw:
        return {}
    headers: dict[str, str] = {}
    for part in raw.split("|"):
        if ":" in part:
            k, _, v = part.partition(":")
            headers[k.strip()] = v.strip()
    return headers


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

class ProgressHook:
    """Human-readable progress, mirroring SnapAny DownloadProgress events."""

    def __init__(self) -> None:
        self._last = ""

    def __call__(self, d: dict[str, Any]) -> None:
        if d.get("status") == "downloading":
            pct = d.get("_percent_str", "?").strip()
            speed = d.get("_speed_str", "?").strip()
            msg = f"\r  downloading {pct} @ {speed}"
            if msg != self._last:
                print(msg, end="", flush=True)
                self._last = msg
        elif d.get("status") == "finished":
            print(f"\r  finished: {Path(d.get('filename', '')).name}")


def _make_status_hook() -> callable:
    def hook(d: dict[str, Any]) -> None:
        if d.get("status") == "error":
            print(f"[error] {d.get('error')}", file=sys.stderr)
    return hook


def cmd_extract(args: argparse.Namespace) -> None:
    ensure_yt_dlp()
    import yt_dlp
    opts = build_ydl_opts(args, extract_only=True)
    opts["quiet"] = True
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(args.url, download=False)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2, default=str))
        return
    _print_summary(info, args.url)


def _print_summary(info: dict[str, Any] | None, url: str) -> None:
    if not info:
        print(f"[error] no metadata extracted from {url}")
        return
    print(f"title      : {info.get('title')}")
    print(f"id         : {info.get('id')}")
    print(f"uploader   : {info.get('uploader')}")
    print(f"duration   : {info.get('duration')}s")
    print(f"media_type : {info.get('media_type')}")
    print(f"live       : {info.get('live_status')}")
    print(f"webpage    : {info.get('webpage_url') or url}")
    thumbs = info.get("thumbnails") or []
    if thumbs:
        print(f"thumbnail  : {thumbs[-1].get('url')}")
    formats = info.get("formats") or []
    print(f"formats    : {len(formats)}")
    for f in formats[:15]:
        print(f"  {str(f.get('format_id')):>8}  {str(f.get('ext')):>5}  "
              f"{str(f.get('resolution') or f.get('width', '')):>10}  "
              f"{str(f.get('vcodec'))[:12]:>12}/{str(f.get('acodec'))[:12]:<12}  "
              f"{f.get('format_note') or ''}")


def cmd_formats(args: argparse.Namespace) -> None:
    ensure_yt_dlp()
    import yt_dlp
    opts = build_ydl_opts(args, extract_only=True)
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(args.url, download=False)
    if not info:
        print(f"[error] no formats for {args.url}")
        return
    print(f"{'id':>8} {'ext':>6} {'res':>11} {'fps':>6} {'vcodec':>12} {'acodec':>12} {'size':>12}")
    for f in info.get("formats", []):
        if f.get("format_id") is None:
            continue
        size = f.get("filesize") or f.get("filesize_approx") or 0
        print(f"{str(f.get('format_id')):>8} {str(f.get('ext')):>6} "
              f"{str(f.get('resolution') or ''):>11} {str(f.get('fps') or ''):>6} "
              f"{str(f.get('vcodec') or '')[:12]:>12} {str(f.get('acodec') or '')[:12]:>12} "
              f"{size/1048576:>10.1f}M")


def _download_one(url: str, args: argparse.Namespace) -> dict[str, Any]:
    ensure_yt_dlp()
    import yt_dlp
    opts = build_ydl_opts(args)
    opts["progress_hooks"] = [ProgressHook(), _make_status_hook()]
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    return {
        "url": url,
        "title": (info or {}).get("title"),
        "id": (info or {}).get("id"),
        "status": "ok" if info else "failed",
    }


def cmd_download(args: argparse.Namespace) -> None:
    results = [_download_one(url, args) for url in args.urls]
    print("\n" + json.dumps(results, ensure_ascii=False, indent=2))
    failed = [r for r in results if r["status"] != "ok"]
    if failed:
        raise SystemExit(f"[error] {len(failed)} download(s) failed")


def cmd_batch(args: argparse.Namespace) -> None:
    urls = [ln.strip() for ln in Path(args.file).read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]
    if not urls:
        raise SystemExit("[error] no URLs found in batch file")
    print(f"[batch] {len(urls)} links")
    results = []
    for i, url in enumerate(urls, 1):
        print(f"\n[{i}/{len(urls)}] {url}")
        try:
            results.append(_download_one(url, args))
        except Exception as exc:  # keep going on single failure
            results.append({"url": url, "status": "failed", "error": str(exc)})
    print("\n" + json.dumps(results, ensure_ascii=False, indent=2))
    ok = sum(1 for r in results if r["status"] == "ok")
    print(f"[batch] {ok}/{len(results)} succeeded")


def cmd_convert(args: argparse.Namespace) -> None:
    ffmpeg = ensure_ffmpeg()
    out = args.output or str(Path(args.input).with_suffix(".") + args.to)
    cmd = [ffmpeg, "-y", "-i", args.input]
    if args.to == "mp3":
        cmd += ["-vn", "-acodec", "libmp3lame", "-q:a", "2"]
    elif args.to in ("mp4", "mkv", "mov", "webm"):
        cmd += ["-c", "copy"]
    else:
        cmd += ["-c:v", "libx264", "-c:a", "aac"]
    cmd.append(out)
    print(f"[convert] {' '.join(cmd)}")
    proc = _run(cmd)
    if proc.returncode != 0:
        print(proc.stderr[-2000:], file=sys.stderr)
        raise SystemExit("[error] ffmpeg conversion failed")
    print(f"[ok] {out}")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--proxy", help="proxy URL, e.g. http://127.0.0.1:7890")
    p.add_argument("--cookies", help="Netscape cookie file (SnapAny injects browser cookies)")
    p.add_argument("--cookies-from-browser", help="e.g. chrome, edge, firefox, safari")
    p.add_argument("--headers", help="'Header: value|Header2: value2'")
    p.add_argument("--js-runtime", help="JS runtime for challenges (deno / node)")
    p.add_argument("--extractor-args", action="append", default=[],
                   help="yt-dlp extractor arg KEY=VALUE, repeatable")
    p.add_argument("--socket-timeout", type=int, default=20)
    p.add_argument("--retries", type=int, default=3)
    p.add_argument("--playlist", action="store_true", help="process playlist, not just one video")
    p.add_argument("--json", action="store_true", help="emit raw JSON (extract only)")


def add_download_opts(p: argparse.ArgumentParser) -> None:
    p.add_argument("--media-type", choices=MEDIA_TYPES, default="video")
    p.add_argument("-o", "--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    p.add_argument("--output-template", help="yt-dlp outtmpl, e.g. '%%(uploader)s/%%(title)s.%%(ext)s'")
    p.add_argument("--height", type=int, help="max video height, e.g. 1080")
    p.add_argument("--audio-format", default="mp3")
    p.add_argument("--audio-quality", type=int, default=192)
    p.add_argument("--keep-source", action="store_true",
                   help="audio only: keep original codec (m4a/webm), no lossy transcode")
    p.add_argument("--merge-format", default="mp4")
    p.add_argument("--concurrent-fragments", type=int, default=4,
                   help="parallel HLS/DASH segments (mirrors SnapAny concurrent downloader)")
    p.add_argument("--write-subs", action="store_true")
    p.add_argument("--sub-langs", nargs="+", default=["zh", "en"])
    p.add_argument("--write-info", action="store_true")
    p.add_argument("--no-overwrite", action="store_true")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="video_download.py",
        description="Download videos from links (SnapAny-style extract → download → merge).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_doc = sub.add_parser("doctor", help="check/bootstrap yt-dlp and ffmpeg")
    p_doc.add_argument("--install-ffmpeg", action="store_true")
    p_doc.set_defaults(func=cmd_doctor)

    p_ext = sub.add_parser("extract", help="probe a link, print metadata (no download)")
    p_ext.add_argument("url")
    common(p_ext)
    p_ext.set_defaults(func=cmd_extract)

    p_fmt = sub.add_parser("formats", help="list available formats")
    p_fmt.add_argument("url")
    common(p_fmt)
    p_fmt.set_defaults(func=cmd_formats)

    p_dl = sub.add_parser("download", help="download one or more links")
    p_dl.add_argument("urls", nargs="+")
    common(p_dl)
    add_download_opts(p_dl)
    p_dl.set_defaults(func=cmd_download)

    p_bat = sub.add_parser("batch", help="download links from a text file")
    p_bat.add_argument("file")
    common(p_bat)
    add_download_opts(p_bat)
    p_bat.set_defaults(func=cmd_batch)

    p_cv = sub.add_parser("convert", help="convert/merge a local media file")
    p_cv.add_argument("input")
    p_cv.add_argument("--to", default="mp3", help="mp3/mp4/mkv/webm/mov")
    p_cv.add_argument("-o", "--output")
    p_cv.set_defaults(func=cmd_convert)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
