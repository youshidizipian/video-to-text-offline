---
name: video-link-downloader
description: 把视频链接保存成本地文件：视频、音频、封面，可选清晰度、批量下载、处理 m3u8/mp4 流。当用户给出视频网址（YouTube、B站、抖音、小红书、微博、Vimeo、Twitter/X、TikTok 等 yt-dlp 支持的站点）并要求下载/保存/离线/只要音频只要封面/选 1080p 时使用。基于 SnapAny 逆向出的「解析元数据 → 并发分段下载 → ffmpeg 合并转码」流水线，自动引导 yt-dlp 与 ffmpeg。只要文字稿请用 video-to-text；本地文件抽音轨请用 video-audio-extract。This skill should be used when downloading a video/audio from a URL, choosing a resolution, batch downloading links, or troubleshooting a failed download.
agent_created: true
---

# Video Link Downloader

## 分工边界（先看这里）

本技能只负责一件事：**URL → 本地文件**（视频 / 音频 / 封面）。判断输入是什么，再决定用谁：

| 用户的输入与诉求 | 用哪个技能 |
|---|---|
| 链接，想把视频/音频/封面存下来 | **本技能** |
| 链接，想要文字稿 | `video-to-text`（它会内部调用本技能取音轨） |
| 本地视频，只想要 mp3/m4a/wav | `video-audio-extract` |
| 本地视频/音频，想要文字稿 | `video-to-text` |

`convert` 子命令仅用于下载产物或任意文件的轻量转封装，不做「copy 还是 encode」的决策；本地文件要抽音频/转格式，优先走 `video-audio-extract`。

## Overview

把任意受支持的视频链接变成本地文件（视频、音频、封面），并按需选清晰度、并发分段、合并音轨、转码、批量下载。

本技能是对 `SnapAny`（内部代号 henghengman-desktop / meowload）逆向分析后的工程化提炼。SnapAny 的真实链路是：
**浏览器插件捕获 URL + Cookie → yt-dlp 取元数据 → 自研 Go 并发分段下载器 → ffmpeg 合并转码**。
本技能用 `yt-dlp` + `ffmpeg` 复现同一流程（两者正是 SnapAny 内嵌并自动更新的开源引擎）。

## Quick Start

```bash
# 0) 自检并自动安装依赖（yt-dlp 缺失自动 pip 安装；ffmpeg 需加 --install-ffmpeg）
python scripts/video_download.py doctor --install-ffmpeg

# 1) 先看这个链接能不能解析、有哪些清晰度
python scripts/video_download.py extract "视频URL"
python scripts/video_download.py formats "视频URL"

# 2) 下载最高画质（视频+音轨自动合并为 mp4）
python scripts/video_download.py download "视频URL" -o ./downloads

# 3) 只下音频并转 mp3
python scripts/video_download.py download "视频URL" --media-type audio --audio-format mp3
```

脚本路径：`scripts/video_download.py`（所有命令用 `python <脚本路径> <子命令>` 调用）。

## Workflow Decision Tree

```
用户给了视频链接
├─ 只是想知道信息 / 有哪些清晰度 → extract 或 formats
├─ 下载视频
│   ├─ 要指定最高清晰度 → --height 1080/720
│   └─ 默认 → --media-type video（bv*+ba 自动合并）
├─ 只要音频 → --media-type audio --audio-format mp3
├─ 只要封面 → --media-type image
├─ 多个链接 → 写入 urls.txt，用 batch
├─ 本地文件要转码 → convert
└─ 下载报错 → 读 references/troubleshooting.md 的决策树
```

## Commands

| 子命令 | 用途 | 关键参数 |
|---|---|---|
| `doctor` | 检查/引导 yt-dlp、ffmpeg | `--install-ffmpeg` |
| `extract URL` | 打印元数据+格式，不下载 | `--json` 输出原始 JSON |
| `formats URL` | 紧凑表格列出所有清晰度 | — |
| `download URL...` | 下载一个或多个链接 | `--media-type`, `--height`, `-o`, `--cookies-from-browser`, `--proxy` |
| `batch urls.txt` | 批量下载（每行一个 URL） | 同 download |
| `convert FILE` | 本地转码/合并 | `--to mp3/mp4/...`, `-o` |

完整参数：`python scripts/video_download.py <子命令> --help`，或读脚本顶部 docstring。

## 关键使用规则

1. **先 extract 再 download**：遇到陌生站点或奇怪链接，先用 `extract` 确认可解析，避免浪费时间。
2. **Cookie 是失败首因**： SnapAny 专门用 `needCookie` 标记此类站点。若报 "Video not found"/只有低清/403，优先加 `--cookies-from-browser chrome`（或 edge/firefox/safari），或 `--cookies cookies.txt`。
3. **反爬（YouTube bot 校验）**：加 `--js-runtime deno` 和 `--extractor-args "youtube:player_client=android"`。SnapAny 内置 deno 2.6.7 正是为此。
4. **音视频分离**：站点若视频/音轨分离，`--media-type video` 用 `bv*+ba` 自动合并；必须确保 ffmpeg 可用（先 `doctor`）。
5. **并发与限速**：HLS/DASH 用 `--concurrent-fragments 8` 提速；超大文件用 `--height 720` 降清晰度。
6. **输出路径**：默认 `./downloads`；用 `-o` 指定。文件名模板默认 `%(title)s [%(id)s].%(ext)s`，可用 `--output-template` 覆盖。
7. **网络代理**：`--proxy http://127.0.0.1:7890`。
8. **遵守合规**：仅下载有权保存的内容，尊重站点 ToS 与版权，Cookie 不外传。

调用约定：脚本以子进程运行，依赖自动引导；退出码非 0 表示失败（batch 会继续处理其余链接并汇总）。

## Resources

### scripts/
- `video_download.py` — 唯一执行脚本，六个子命令覆盖全流程；自动 pip 引导 yt-dlp / imageio-ffmpeg。

### references/
- `snapany-architecture.md` — SnapAny 逆向分析全文：程序组成、Go 包结构、完整数据流、内嵌组件版本、yt-dlp 参数、数据结构。需要理解「为什么这么做」或改造流水线时读取。
- `troubleshooting.md` — 下载失败的决策树、参数速查、Cookie 导出方法、环境引导与合规提醒。遇到任何下载报错时读取。
