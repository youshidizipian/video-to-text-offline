#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""video_to_text.py — 视频链接 / 本地音视频 / 目录 → 文字稿（一条命令，全本地）

流水线：
    URL ──(video-link-downloader 下载原始音轨)──┐
                                                ├─→ ffmpeg 转 16 kHz / mono / s16 FLAC
    本地文件 / 目录（递归收集）──────────────────┘            ↓
                                        sensevoice-asr 单进程批量转写 → .txt / .md / .json

设计要点：
- 只解码一次、只重采样一次：抽音轨直接产出 ASR 最优的 16k 单声道 FLAC，不做 mp3 二次有损。
- 模型只加载一次：所有音频交给同一次 transcribe.py 调用，批量不付重复冷启动。
- 产物按「视频标题 / 源文件主名」命名；中间文件默认自动清理（--keep-audio / --debug 保留）。
- 依赖解析全部可覆盖：--engine-home / --engine-python / --transcriber / --ffmpeg / --downloader。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# --------------------------------------------------------------------------- #
# 依赖技能与引擎路径（均可用环境变量覆盖，便于搬迁）
# --------------------------------------------------------------------------- #
SKILLS_ROOT = Path(os.environ.get(
    "WORKBUDDY_SKILLS_ROOT", str(Path.home() / ".workbuddy" / "skills")))
DOWNLOADER = Path(os.environ.get(
    "VIDEO_DOWNLOADER_SCRIPT",
    str(SKILLS_ROOT / "video-link-downloader" / "scripts" / "video_download.py")))

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv", ".ts", ".m4v", ".wmv", ".mpg", ".mpeg"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus",
              ".wma", ".amr", ".aiff", ".aif", ".3gp"}
ALL_EXTS = VIDEO_EXTS | AUDIO_EXTS

UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    print(f"[video-to-text] {msg}", file=sys.stderr, flush=True)


def warn(msg: str) -> None:
    print(f"[video-to-text] {msg}", file=sys.stderr, flush=True)


def is_url(s: str) -> bool:
    return s.lower().startswith(("http://", "https://"))


def safe_stem(name: str, maxlen: int = 80) -> str:
    cleaned = UNSAFE.sub("_", name).strip(" .")
    return cleaned[:maxlen] or "transcript"


# --------------------------------------------------------------------------- #
# 引擎与外部依赖定位
# --------------------------------------------------------------------------- #
def resolve_engine_home(explicit: str | None) -> Path:
    raw = explicit or os.environ.get("SENSEVOICE_HOME") or r"D:\models\sensevoice"
    home = Path(raw).expanduser().resolve()
    if not (home / "models" / "SenseVoiceSmall").is_dir():
        raise RuntimeError(
            f"SenseVoice 模型未找到：{home / 'models' / 'SenseVoiceSmall'}\n"
            "请安装 sensevoice-asr 引擎，或用 --engine-home / SENSEVOICE_HOME 指定。")
    return home


def resolve_engine_python(home: Path, explicit: str | None) -> Path:
    raw = explicit or os.environ.get("SENSEVOICE_PYTHON")
    if raw:
        candidate = Path(raw).expanduser().resolve()
        if candidate.is_file():
            return candidate
        raise RuntimeError(f"找不到引擎 Python：{candidate}")
    for candidate in [home / ".venv" / "Scripts" / "python.exe",
                      home / ".venv" / "bin" / "python",
                      home / "venv" / "Scripts" / "python.exe",
                      home / "venv" / "bin" / "python"]:
        if candidate.is_file():
            return candidate
    raise RuntimeError(f"在 {home} 下找不到 venv Python，请用 --engine-python 指定。")


def resolve_transcriber(explicit: str | None, here: Path) -> Path:
    raw = explicit or os.environ.get("SENSEVOICE_TRANSCRIBE")
    if raw:
        candidate = Path(raw).expanduser().resolve()
        if candidate.is_file():
            return candidate
        raise RuntimeError(f"找不到转写脚本：{candidate}")
    for candidate in [SKILLS_ROOT / "sensevoice-asr" / "scripts" / "transcribe.py",
                      here / "transcribe.py"]:
        if candidate.is_file():
            return candidate
    raise RuntimeError("找不到 transcribe.py：请安装 sensevoice-asr 技能，或用 --transcriber 指定。")


def resolve_ffmpeg(home: Path, explicit: str | None) -> str:
    raw = explicit or os.environ.get("FFMPEG_PATH")
    if raw:
        found = shutil.which(raw) or str(Path(raw).expanduser())
        if Path(found).is_file():
            return found
        raise RuntimeError(f"找不到 ffmpeg：{found}")
    exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    candidates = [home / "tools" / "ffmpeg" / "bin" / exe,
                  Path("C:/Program Files/FormatFactory/ffmpeg.exe"),
                  Path("E:/FormatFactory/ffmpeg.exe")]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise RuntimeError("找不到 ffmpeg：可用 --ffmpeg 指定，或把 ffmpeg 加入 PATH。")


def _has_ytdlp(python: str) -> bool:
    try:
        proc = subprocess.run([python, "-c", "import yt_dlp"], capture_output=True,
                              timeout=20)
        return proc.returncode == 0
    except Exception:
        return False


def resolve_download_python(explicit: str | None) -> str:
    """下载子进程要一个装了 yt-dlp 的解释器。

    本脚本常被引擎 venv 的 python 调用，而那套环境只有 torch/funasr；若直接用
    sys.executable，下载脚本会自动 pip 装 yt-dlp 进 torch 环境——要避免。
    优先级：--python / VIDEO_PYTHON → 当前解释器 → PATH 里的 python/python3。
    """
    raw = explicit or os.environ.get("VIDEO_PYTHON")
    if raw:
        candidate = shutil.which(raw) or str(Path(raw).expanduser())
        if Path(candidate).is_file() and _has_ytdlp(candidate):
            return candidate
        raise RuntimeError(f"{candidate} 里没有 yt-dlp，请换一个解释器或用 --python 指定。")

    if _has_ytdlp(sys.executable):
        return sys.executable
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found and _has_ytdlp(found):
            return found
    warn("没找到装了 yt-dlp 的解释器，下载阶段会自动 pip 安装（装进当前解释器）。")
    return sys.executable


# --------------------------------------------------------------------------- #
# 输入收集
# --------------------------------------------------------------------------- #
def collect_inputs(items: list[str]) -> tuple[list[str], list[Path]]:
    """拆成 (URL 列表, 本地文件列表)。目录递归收集支持的音视频格式，保持顺序并去重。"""
    urls: list[str] = []
    files: list[Path] = []
    cwd = Path.cwd()
    for item in items:
        if is_url(item):
            urls.append(item)
            continue
        p = Path(item).expanduser()
        if not p.is_absolute():
            p = (cwd / p).resolve()
        if p.is_dir():
            files.extend(sorted(q for q in p.rglob("*") if q.suffix.lower() in ALL_EXTS))
        elif p.is_file() and p.suffix.lower() in ALL_EXTS:
            files.append(p)
        elif p.is_file():
            warn(f"[跳过] 不支持的格式：{p.name}")
        else:
            warn(f"[跳过] 找不到：{item}")
    seen: set[Path] = set()
    unique: list[Path] = []
    for f in files:
        key = f.resolve()
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return urls, unique


# --------------------------------------------------------------------------- #
# 阶段 1：拿到原始音轨（下载或本地）
# --------------------------------------------------------------------------- #
def download_audio(url: str, workdir: Path, args: argparse.Namespace, index: int,
                   python: str) -> tuple[Path, str]:
    """调用 video-link-downloader 下载原始音轨，返回 (音轨路径, 视频标题)。"""
    cmd = [python, str(DOWNLOADER), "download", url,
           "--media-type", "audio", "--keep-source",
           "-o", str(workdir),
           "--output-template", f"src_{index:03d}.%(ext)s",
           "--no-overwrite"]
    for attr, flag in [("cookies", "--cookies"),
                       ("cookies_from_browser", "--cookies-from-browser"),
                       ("proxy", "--proxy"), ("headers", "--headers"),
                       ("js_runtime", "--js-runtime")]:
        val = getattr(args, attr, None)
        if val:
            cmd += [flag, val]
    for item in getattr(args, "extractor_args", None) or []:
        cmd += ["--extractor-args", item]

    log(f"[{index}] 下载音轨：{url[:100]}")
    proc = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace",
                          capture_output=True)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1200:]
        raise RuntimeError(f"音轨下载失败（常见原因：需要 Cookie、站点反爬或链接失效）\n{tail}")

    title = ""
    try:
        match = re.search(r"\[\s*\{.*?\}\s*\]", proc.stdout, re.S)
        if match:
            data = json.loads(match.group(0))
            title = (data[0] or {}).get("title") or ""
    except Exception:
        pass

    candidates = sorted(p for p in workdir.glob(f"src_{index:03d}.*")
                        if p.suffix.lower() in ALL_EXTS)
    if not candidates:
        raise RuntimeError("下载完成但未找到音轨文件")
    return candidates[0], title


# --------------------------------------------------------------------------- #
# 阶段 2：统一预处理成 ASR 最优格式
# --------------------------------------------------------------------------- #
def to_asr_flac(ffmpeg: str, src: Path, workdir: Path, index: int, stem: str) -> Path:
    """转 16 kHz / 单声道 / s16 FLAC —— SenseVoice 最佳输入，无损且体积小。"""
    dst = workdir / f"{index:03d}__{stem}.flac"
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(src), "-map", "0:a:0", "-vn", "-dn", "-sn",
           "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", str(dst)]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not dst.is_file():
        raise RuntimeError(f"ffmpeg 转码失败：{(proc.stderr or '').strip()[:300]}")
    return dst


# --------------------------------------------------------------------------- #
# 阶段 3：单进程批量转写
# --------------------------------------------------------------------------- #
def run_transcribe(engine_python: Path, transcriber: Path, flacs: list[Path],
                   workdir: Path, home: Path, args: argparse.Namespace) -> int:
    cmd = [str(engine_python), str(transcriber),
           *[str(f) for f in flacs],
           "--language", args.language,
           "--device", args.device,
           "--outdir", str(workdir),
           "--batch-size-s", str(args.batch_size_s)]
    if args.no_vad:
        cmd.append("--no-vad")
    if args.no_itn:
        cmd.append("--no-itn")
    if args.json:
        cmd.append("--json")
    if args.md:
        cmd.append("--md")
    if args.quiet:
        cmd.append("--quiet")
    env = os.environ.copy()
    env["SENSEVOICE_HOME"] = str(home)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    log(f"本地转写 {len(flacs)} 个音频（SenseVoice，不联网、不上传）…")
    return subprocess.run(cmd, env=env).returncode


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="video_to_text.py",
        description="视频链接 / 本地音视频 / 目录 → 文字稿（下载 → 16k FLAC → SenseVoice 转写）")
    ap.add_argument("inputs", nargs="+", help="视频 URL、本地音视频文件或目录，可多个")
    ap.add_argument("-o", "--outdir", default="transcripts", help="文稿输出目录，默认 ./transcripts")
    ap.add_argument("--in-place", action="store_true",
                    help="本地文件把文稿写回源文件所在目录（URL 仍写 outdir）")
    ap.add_argument("--overwrite", action="store_true",
                    help="覆盖已存在的同名文稿（默认存在则加 -2 / -3 后缀，不破坏旧稿）")
    ap.add_argument("--language", default="auto",
                    choices=["auto", "zh", "en", "yue", "ja", "ko", "nospeech"],
                    help="已知语种时指定更准，默认 auto")
    ap.add_argument("--device", default="cpu", help="cpu 或 cuda:0")
    ap.add_argument("--md", action="store_true", help="额外输出带语种/情感/事件的 .md")
    ap.add_argument("--json", action="store_true", help="额外输出结构化 .json")
    ap.add_argument("--no-vad", action="store_true", help="关闭长音频 VAD 切分（>30s 不要关）")
    ap.add_argument("--no-itn", action="store_true", help="关闭数字/标点归一化")
    ap.add_argument("--batch-size-s", type=int, default=60, help="动态批大小，一般不用改")
    ap.add_argument("--keep-audio", action="store_true", help="保留 16k FLAC 到 outdir/audio/")
    ap.add_argument("--workdir", help="指定中间目录；默认临时目录并自动清理")
    ap.add_argument("--debug", action="store_true", help="保留中间目录，便于排查失败样本")
    ap.add_argument("--dry-run", action="store_true", help="只打印将执行的步骤，不真正运行")
    ap.add_argument("--quiet", action="store_true", help="转写阶段只打印正文")
    # 引擎/依赖覆盖
    ap.add_argument("--engine-home", help=r"SenseVoice 引擎根目录，默认 D:\models\sensevoice")
    ap.add_argument("--engine-python", help="引擎 venv 的 python.exe")
    ap.add_argument("--transcriber", help="transcribe.py 路径")
    ap.add_argument("--ffmpeg", help="ffmpeg 路径；默认优先用引擎自带 ffmpeg")
    ap.add_argument("--downloader", help="video_download.py 路径")
    ap.add_argument("--python", help="下载阶段用的解释器（需已装 yt-dlp）；默认自动探测")
    # 下载透传
    ap.add_argument("--cookies", help="Netscape cookie 文件")
    ap.add_argument("--cookies-from-browser", help="chrome / edge / firefox / safari")
    ap.add_argument("--proxy", help="如 http://127.0.0.1:7890")
    ap.add_argument("--headers", help="'Header: value|Header2: value2'")
    ap.add_argument("--js-runtime", help="deno / node，用于 YouTube 等反爬")
    ap.add_argument("--extractor-args", action="append", default=[])
    return ap.parse_args()


def unique_target(target_dir: Path, stem: str, suffix: str, args: argparse.Namespace,
                  reserved: set[str]) -> Path:
    """同名冲突时加 -2 / -3，避免一次批处理里互相覆盖，也避免默认覆盖用户旧稿。"""
    base = target_dir / f"{stem}{suffix}"
    if args.overwrite:
        return base
    candidate = base
    n = 1
    while candidate.exists() or str(candidate).lower() in reserved:
        n += 1
        candidate = target_dir / f"{stem}-{n}{suffix}"
    return candidate


def move_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    shutil.move(str(src), str(dst))


def main() -> int:
    global DOWNLOADER
    args = parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except AttributeError:
        pass
    if args.downloader:
        DOWNLOADER = Path(args.downloader).expanduser().resolve()

    here = Path(__file__).resolve().parent
    started = time.time()

    # ---- 依赖预检 ----
    try:
        home = resolve_engine_home(args.engine_home)
        engine_python = resolve_engine_python(home, args.engine_python)
        transcriber = resolve_transcriber(args.transcriber, here)
        ffmpeg = resolve_ffmpeg(home, args.ffmpeg)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    urls, local_files = collect_inputs(args.inputs)
    if not urls and not local_files:
        print("ERROR: 没有找到可处理的输入（URL / 音视频文件 / 目录）。", file=sys.stderr)
        return 2
    if urls and not DOWNLOADER.is_file():
        print(f"ERROR: 找不到下载脚本 {DOWNLOADER}（请安装 video-link-downloader，"
              "或用 --downloader 指定）。", file=sys.stderr)
        return 2

    dl_python = args.python or "<自动探测>"
    if urls and not args.dry_run:
        try:
            dl_python = resolve_download_python(args.python)
        except RuntimeError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    outdir = Path(args.outdir).expanduser().resolve()
    if not args.dry_run:
        outdir.mkdir(parents=True, exist_ok=True)

    print(f"引擎     : {home}")
    print(f"转写脚本 : {transcriber}")
    print(f"FFmpeg   : {ffmpeg}")
    if urls:
        print(f"下载器   : {DOWNLOADER}（解释器 {dl_python}）")
    print(f"输入     : {len(urls)} 个链接 + {len(local_files)} 个本地文件")
    print(f"输出目录 : {outdir}{'（本地文件改为源目录）' if args.in_place else ''}")

    if args.dry_run:
        for i, url in enumerate(urls, 1):
            print(f"[dry-run] [{i}] 下载音轨 {url}")
            print("[dry-run]   " + subprocess.list2cmdline(
                [dl_python, str(DOWNLOADER), "download", url,
                 "--media-type", "audio", "--keep-source", "-o", "<tmp>",
                 "--output-template", f"src_{i:03d}.%(ext)s"]))
        for i, path in enumerate(local_files, 1):
            print(f"[dry-run] [{i}] 抽音轨 → 16k FLAC：{path.name}")
        print(f"[dry-run] 一次转写 {len(urls) + len(local_files)} 个音频：")
        print("[dry-run]   " + subprocess.list2cmdline(
            [str(engine_python), str(transcriber), "<flac...>",
             "--language", args.language, "--outdir", "<tmp>"]))
        return 0

    own_workdir = not args.workdir
    if args.workdir:
        workdir = Path(args.workdir).expanduser().resolve()
        workdir.mkdir(parents=True, exist_ok=True)
    else:
        workdir = Path(tempfile.mkdtemp(prefix="v2t_"))

    tasks: list[dict] = []
    failures: list[str] = []
    used_stems: set[str] = set()
    total = len(urls) + len(local_files)
    cursor = 0

    def make_stem(raw: str) -> str:
        stem = safe_stem(raw)
        candidate, n = stem, 1
        while candidate.lower() in used_stems:
            n += 1
            candidate = f"{stem}-{n}"
        used_stems.add(candidate.lower())
        return candidate

    try:
        # ---- 阶段 1+2：逐个拿到源 → 转 16k FLAC ----
        for url in urls:
            cursor += 1
            try:
                audio, title = download_audio(url, workdir, args, cursor, dl_python)
                stem = make_stem(title or f"video_{cursor}")
                flac = to_asr_flac(ffmpeg, audio, workdir, cursor, stem)
                log(f"[{cursor}/{total}] 已就绪：{stem}.flac")
                tasks.append({"stem": stem, "flac": flac,
                              "src_dir": outdir, "origin": url})
            except Exception as exc:
                failures.append(f"{url[:80]} → {exc}")
                warn(f"[{cursor}/{total}] 跳过：{exc}")

        for path in local_files:
            cursor += 1
            try:
                stem = make_stem(path.stem)
                flac = to_asr_flac(ffmpeg, path, workdir, cursor, stem)
                log(f"[{cursor}/{total}] 已就绪：{path.name} → 16k FLAC")
                tasks.append({"stem": stem, "flac": flac,
                              "src_dir": path.parent if args.in_place else outdir,
                              "origin": str(path)})
            except Exception as exc:
                failures.append(f"{path.name} → {exc}")
                warn(f"[{cursor}/{total}] 跳过：{exc}")

        if not tasks:
            print("\nERROR: 没有任何输入成功抽出音轨。", file=sys.stderr)
            for f in failures:
                print(f"  - {f}", file=sys.stderr)
            return 1

        # ---- 阶段 3：一次进程批量转写 ----
        print("")
        t1 = time.time()
        rc = run_transcribe(engine_python, transcriber,
                            [t["flac"] for t in tasks], workdir, home, args)
        took = time.time() - t1
        if rc != 0:
            warn(f"[警告] 转写进程退出码 {rc}，尝试收集已生成的结果。")

        # ---- 归位输出 ----
        outputs: list[Path] = []
        reserved: set[str] = set()
        for task in tasks:
            stem = task["flac"].stem  # 形如 003__标题
            target_dir = task["src_dir"]
            for suffix in (".txt", ".md", ".json"):
                generated = workdir / f"{stem}{suffix}"
                if not generated.is_file():
                    continue
                target = unique_target(target_dir, task["stem"], suffix, args, reserved)
                move_file(generated, target)
                reserved.add(str(target).lower())
                outputs.append(target)
            if args.keep_audio:
                audio_dir = (target_dir / "audio")
                target_flac = unique_target(audio_dir, task["stem"], ".flac", args, reserved)
                move_file(task["flac"], target_flac)
                reserved.add(str(target_flac).lower())
                outputs.append(target_flac)
            if not args.keep_audio and args.debug:
                kept = target_dir / f"{task['stem']}.flac"
                shutil.copy2(task["flac"], kept)
                outputs.append(kept)

        # ---- 汇总 ----
        print(f"\n完成 {len(tasks)}/{total} 个，转写耗时 {took:.1f}s，"
              f"总耗时 {time.time() - started:.1f}s")
        for output in outputs:
            print(f"输出：{output}")
        if failures:
            print(f"\n未完成 {len(failures)} 个：", file=sys.stderr)
            for f in failures:
                print(f"  - {f}", file=sys.stderr)
            return 1
        return 0
    finally:
        if own_workdir and not args.debug:
            shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
