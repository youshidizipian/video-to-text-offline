---
name: video-to-text
description: 视频转文字（video to text / transcribe video）：B站、YouTube、抖音、小红书等视频链接，或本地 mp4/mkv/mov/音频文件、整个目录，一条命令出逐字稿（txt/md/json）。本机 SenseVoice 离线转写，不联网、不上传、无需 API key，批量只加载一次模型。用户说“视频转文字”“把视频转成文字”“转文稿”“转录”“听写”“整理成逐字稿”“出字幕底稿”“听听这视频说了什么”“transcribe this video”“video to transcript”时使用。只要 mp3/m4a/wav 请用 video-audio-extract；只要能下载视频/音频/封面请用 video-link-downloader。This is the single entry point for turning any video link or media file into a transcript.
agent_created: true
---

# 视频 / 音频 / 链接 → 文字稿

## 定位（这个技能负责什么）

**唯一需要被记住的「转文字」入口**：输入可以是视频链接、本地视频、本地音频、甚至一整个目录；输出是同名文字稿。

不负责的事（各归其位，别在这里硬凑）：

| 用户想要 | 用哪个技能 |
|---|---|
| 只要文字稿（本技能） | `video-to-text` |
| 只要把视频里的声音存成 mp3/m4a/wav | `video-audio-extract` |
| 只要把链接里的视频/音频/封面存下来，不要文稿 | `video-link-downloader` |
| 已有音频、要精细控制转写参数（自定义 VAD、批大小） | `sensevoice-asr`（引擎层，本技能内部也在调用它） |

## 一条命令

```bash
# 视频链接
python scripts/video_to_text.py "https://www.bilibili.com/video/BVxxxx"

# 本地视频 / 音频
python scripts/video_to_text.py "D:/课程/第01讲.mp4"

# 整个目录递归处理，文稿集中放 D:/文稿，并额外出 md
python scripts/video_to_text.py "D:/录音/组会" -o "D:/文稿" --md

# 中文材料 + 要结构化 json + 保留 16k 音频
python scripts/video_to_text.py "URL" --language zh --json --keep-audio -o ./稿件

# 先看会做什么，不真跑
python scripts/video_to_text.py "URL" --dry-run
```

脚本：`scripts/video_to_text.py`（编排器，只需标准库；引擎 Python 由脚本内部调用）。
工作目录任意，路径建议全用绝对路径。

## 处理流程

```
URL ──(video-link-downloader 取原始音轨)──┐
                                          ├─→ ffmpeg: 16kHz / mono / s16 FLAC
本地文件 / 目录（递归收集）───────────────┘            ↓
                              sensevoice-asr 单进程批量转写 → txt / md / json
```

1. **取源**：URL 交 `video-link-downloader` 下原始音轨（`--keep-source`，不做 mp3 有损）；本地文件直接用；目录按支持的音视频后缀递归收集、去重。
2. **预处理**：一步转成 16 kHz 单声道 16-bit FLAC（SenseVoice 最佳输入，无损且约为 WAV 一半体积）。
3. **转写**：所有音频交给**同一次** `transcribe.py`，模型只加载一次；>30 s 自动走 VAD 切分合并。
4. **归位**：产物按「视频标题 / 源文件主名」命名，中间目录默认自动清理。

## 参数速查

| 参数 | 默认 | 说明 |
|---|---|---|
| `-o, --outdir` | `transcripts` | 文稿输出目录（相对当前工作目录） |
| `--in-place` | 关 | 本地文件的文稿写回源文件所在目录；URL 仍写 outdir |
| `--overwrite` | 关 | 默认不覆盖旧稿：同名已存在时自动加 `-2`/`-3` 后缀 |
| `--language` | `auto` | `zh/en/yue/ja/ko/nospeech`，已知语种时指定更准 |
| `--md` / `--json` | 关 | 额外输出带语种/情感/事件的 md / 结构化 json |
| `--keep-audio` | 关 | 保留 16k FLAC 到 `<输出目录>/audio/` |
| `--no-vad` | 关 | 关闭长音频切分；>30 s 的音频**不要**关，否则会丢内容 |
| `--no-itn` | 关 | 关闭数字/标点归一化（默认开启） |
| `--batch-size-s` | `60` | 动态批大小，一般不用改 |
| `--device` | `cpu` | 本机只有 CPU，保持默认 |
| `--dry-run` | 关 | 只打印将执行的步骤 |
| `--workdir` / `--debug` | — | 指定/保留中间目录，用于排查失败样本 |
| `--quiet` | 关 | 转写阶段只打印正文 |
| `--engine-home` / `--engine-python` / `--transcriber` / `--ffmpeg` / `--downloader` / `--python` | — | 依赖路径覆盖；`--python` 指定下载阶段用的解释器（需已装 yt-dlp，默认自动探测） |
| `--cookies` / `--cookies-from-browser` / `--proxy` / `--headers` / `--js-runtime` / `--extractor-args` | — | 原样透传给下载阶段 |

## 使用规则

1. **一次传多个**：`a.mp4 b.mp4 D:/目录` 混着传都行，批量在同一次转写进程里完成，不重复加载模型。
2. **Cookie 是下载失败首因**：报 "Video not found"、只有低清、403 → 加 `--cookies-from-browser chrome`（或 edge/firefox/safari）。
3. **YouTube 反爬**：加 `--js-runtime deno` 和 `--extractor-args "youtube:player_client=android"`。
4. **部分失败不中断**：单个链接/文件失败会被跳过并汇总到最后，其余照常产出；退出码非 0 表示有未完成项。
5. **不覆盖旧稿**：默认加序号后缀，确实要刷新才加 `--overwrite`。
6. **转写边界**：输出是模型原样文本；润色、分段、改写成笔记属于后续加工，不在本技能内做。
7. **不产 SRT**：本流水线不生成字幕时间轴，用户要时如实说明，另议 VAD 分段方案。
8. **合规**：仅处理有权访问/保存的内容，尊重版权与站点 ToS，Cookie 不外传。

## 环境与排错

- 引擎：`D:\models\sensevoice`（含 `models\SenseVoiceSmall`、`.venv\Scripts\python.exe`、自带 ffmpeg）；搬家用 `SENSEVOICE_HOME` 或 `--engine-home`。
- 转写脚本：优先 `~/.workbuddy/skills/sensevoice-asr/scripts/transcribe.py`；下载脚本：优先 `~/.workbuddy/skills/video-link-downloader/scripts/video_download.py`。
- **解释器分工**：编排脚本本身用哪个 python 都行（只需标准库），它会为下载阶段自动找一个装了 yt-dlp 的解释器——避免把 yt-dlp 装进引擎 venv 的 torch 环境；要强制指定就加 `--python`。
- 速度：抽音轨几乎瞬时；转写 RTF ≈ 0.06，但**冷启动约 20–25 s**（Python/torch/funasr 导入），每批次只付一次。
- 详细链路、取舍理由与排错表见 `references/pipeline.md`。

## Resources

### scripts/
- `video_to_text.py` — 唯一执行脚本：取源 → 16k FLAC → 批量转写 → 归位输出。

### references/
- `pipeline.md` — 三阶段细节、为什么不用 `-c:a copy`、依赖定位优先级、耗时基准、常见问题。
