#!/usr/bin/env python3
"""Extract an audio track from a video with the fastest safe FFmpeg mode.

The script probes the source audio codec, then uses stream copy when the
target container supports that codec; otherwise it re-encodes. It reports
elapsed time and an approximate realtime multiplier.

Requires only the Python standard library plus ffmpeg/ffprobe.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import shlex
import subprocess
import sys
import time
from pathlib import Path

# Audio codecs that can be moved into the target container without re-encoding.
COPY_CODECS = {
    "m4a": {"aac", "alac"},
    "mp3": {"mp3"},
    "flac": {"flac"},
    "wav": {"pcm_s16le", "pcm_s24le", "pcm_f32le"},
}

# Encoder arguments used when stream copy is not possible.
ENCODE_ARGS = {
    "m4a": ["-c:a", "aac"],
    "mp3": ["-c:a", "libmp3lame"],
    "wav": ["-c:a", "pcm_s16le"],
    "flac": ["-c:a", "flac"],
}

EXT = {
    "m4a": ".m4a",
    "mp3": ".mp3",
    "wav": ".wav",
    "flac": ".flac",
}


def find_binary(name: str, explicit: str | None) -> str | None:
    """Locate ffmpeg/ffprobe binaries in a predictable priority order."""
    if explicit:
        found = shutil.which(explicit) or str(Path(explicit).expanduser())
        return found if Path(found).is_file() else None

    env_key = "FFMPEG_PATH" if name == "ffmpeg" else "FFPROBE_PATH"
    env_value = os.environ.get(env_key)
    if env_value:
        found = shutil.which(env_value) or str(Path(env_value).expanduser())
        if Path(found).is_file():
            return found

    found = shutil.which(name)
    if found:
        return found

    exe = f"{name}.exe" if os.name == "nt" else name
    search_dirs = [
        Path.cwd(),
        Path("C:/Program Files/FormatFactory"),
        Path("C:/Program Files (x86)/FormatFactory"),
        Path("E:/FormatFactory"),
        Path.home() / ".workbuddy" / "binaries" / "ffmpeg",
    ]
    for directory in search_dirs:
        candidate = directory / exe
        if candidate.is_file():
            return str(candidate)
    return None


def probe_audio(ffprobe: str, source: Path, track: int) -> dict:
    """Return codec, bitrate, sample rate, channels and duration for one audio stream."""
    cmd = [
        ffprobe,
        "-v", "error",
        "-select_streams", f"a:{track}",
        "-show_entries", "stream=codec_name,bit_rate,sample_rate,channels:format=duration",
        "-of", "json",
        str(source),
    ]
    result = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr.strip()}")

    data = json.loads(result.stdout or "{}")
    streams = data.get("streams") or []
    if not streams:
        raise RuntimeError(f"No audio stream found at index {track} in {source}")

    stream = streams[0]
    duration_raw = (data.get("format") or {}).get("duration") or 0
    try:
        duration = float(duration_raw)
    except (TypeError, ValueError):
        duration = 0.0

    return {
        "codec": stream.get("codec_name", "unknown"),
        "bitrate": stream.get("bit_rate", "unknown"),
        "sample_rate": stream.get("sample_rate", "unknown"),
        "channels": stream.get("channels", "unknown"),
        "duration": duration,
    }


def choose_format(requested: str, codec: str) -> str:
    """Resolve 'auto' into a concrete target format based on the source codec."""
    if requested != "auto":
        return requested
    if codec in COPY_CODECS["m4a"]:
        return "m4a"
    if codec == "mp3":
        return "mp3"
    if codec.startswith("pcm_"):
        return "wav"
    if codec == "flac":
        return "flac"
    return "m4a"


def build_command(
    ffmpeg: str,
    source: Path,
    output: Path,
    track: int,
    fmt: str,
    mode: str,
    bitrate: str,
    overwrite: bool,
    strip_metadata: bool,
    avoid_negative_ts: bool,
) -> list[str]:
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel", "warning",
        "-y" if overwrite else "-n",
        "-i", str(source),
        "-map", f"0:a:{track}",
        "-vn", "-dn", "-sn",
    ]

    if mode == "copy":
        cmd += ["-c:a", "copy"]
        if avoid_negative_ts:
            cmd += ["-avoid_negative_ts", "make_zero"]
    else:
        cmd += ENCODE_ARGS[fmt]
        if fmt in ("m4a", "mp3"):
            cmd += ["-b:a", bitrate]
        elif fmt == "flac":
            cmd += ["-compression_level", "5"]

    if strip_metadata:
        cmd += ["-map_metadata", "-1", "-map_chapters", "-1"]

    cmd += [str(output)]
    return cmd


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract a video's audio track using the fastest safe FFmpeg mode."
    )
    parser.add_argument("input", help="Source video/audio file")
    parser.add_argument("-o", "--output", help="Output file path")
    parser.add_argument(
        "-f", "--format", default="auto",
        choices=["auto", "m4a", "mp3", "wav", "flac"],
        help="Target format (default: auto, chosen from source codec)",
    )
    parser.add_argument("--ffmpeg", help="Path to ffmpeg executable")
    parser.add_argument("--ffprobe", help="Path to ffprobe executable")
    parser.add_argument("--track", type=int, default=0,
                        help="Audio stream index to extract (default: 0)")
    parser.add_argument("--bitrate", default="192k",
                        help="Bitrate for MP3/AAC re-encode (default: 192k)")
    parser.add_argument("--overwrite", action="store_true",
                        help="Overwrite existing output (FFmpeg -y)")
    parser.add_argument("--strip-metadata", action="store_true",
                        help="Drop metadata and chapters for slightly faster startup")
    parser.add_argument("--avoid-negative-ts", action="store_true",
                        help="Add -avoid_negative_ts make_zero for stream copy")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the resolved command without executing it")

    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--copy", action="store_true",
                            help="Force stream copy; fail if codec is incompatible")
    mode_group.add_argument("--force-encode", action="store_true",
                            help="Force re-encoding even when copy is possible")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    source = Path(args.input).expanduser()
    if not source.is_file():
        print(f"ERROR: input file not found: {source}", file=sys.stderr)
        return 2

    ffmpeg = find_binary("ffmpeg", args.ffmpeg)
    ffprobe = find_binary("ffprobe", args.ffprobe)
    if not ffmpeg or not ffprobe:
        print(
            "ERROR: ffmpeg/ffprobe not found. Pass --ffmpeg/--ffprobe, set "
            "FFMPEG_PATH, or install FFmpeg (FormatFactory bundles it).",
            file=sys.stderr,
        )
        return 2

    try:
        info = probe_audio(ffprobe, source, args.track)
    except (RuntimeError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    fmt = choose_format(args.format, info["codec"])
    copy_ok = info["codec"] in COPY_CODECS[fmt]

    if args.copy and not copy_ok:
        print(
            f"ERROR: --copy requested but codec '{info['codec']}' cannot be "
            f"copied into {fmt}. Remove --copy or use --force-encode.",
            file=sys.stderr,
        )
        return 2

    mode = "encode" if args.force_encode or not copy_ok else "copy"

    if args.output:
        output = Path(args.output).expanduser()
    else:
        output = source.with_suffix(EXT[fmt])
    if output.resolve() == source.resolve():
        print("ERROR: output path must differ from input path.", file=sys.stderr)
        return 2
    output.parent.mkdir(parents=True, exist_ok=True)

    cmd = build_command(
        ffmpeg, source, output, args.track, fmt, mode, args.bitrate,
        args.overwrite, args.strip_metadata, args.avoid_negative_ts,
    )

    print(f"Source codec : {info['codec']}")
    print(f"Source bitrate: {info['bitrate']} bps")
    print(f"Duration     : {info['duration']:.1f} s")
    print(f"Target       : {fmt}  Mode: {mode.upper()}")
    print(f"Output       : {output}")
    print(f"Command      : {shlex.join(cmd)}")

    if args.dry_run:
        return 0

    start = time.perf_counter()
    try:
        result = subprocess.run(cmd)
    except OSError as exc:
        print(f"ERROR: failed to run ffmpeg: {exc}", file=sys.stderr)
        return 2
    elapsed = time.perf_counter() - start

    if result.returncode != 0:
        print(f"ERROR: ffmpeg exited with code {result.returncode}", file=sys.stderr)
        return result.returncode

    ratio = info["duration"] / elapsed if elapsed > 0 and info["duration"] else 0
    print(f"Done in {elapsed:.2f} s" + (f"  (~{ratio:.1f}x realtime)" if ratio else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
