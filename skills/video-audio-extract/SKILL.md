---
name: video-audio-extract
description: 视频转音频 / 提取音轨（extract audio, video to mp3）：把本地 mp4/mkv/mov/flv 里的声音单独存成 mp3、m4a、wav、flac。先 ffprobe 探测编码，容器兼容就 stream copy（-c:a copy，速度到磁盘 I/O 上限），不兼容才重编码；支持多音轨选择、批量、纯命令行绕开 GUI。用户说“提取视频音轨”“视频转音频”“视频转 MP3”“抽人声/配乐”“只要声音不要画面”“FormatFactory 转音频太慢”时使用。要文字稿请用 video-to-text；要从链接下载请用 video-link-downloader。
agent_created: true
---

# 视频音轨极速提取

## 分工边界（先看这里）

本技能只负责一件事：**本地音视频 → 音频文件**（提取音轨 / 转 MP3、M4A、WAV、FLAC），核心价值是「能 copy 就绝不 encode」。

| 用户的输入与诉求 | 用哪个技能 |
|---|---|
| 本地视频，要 mp3/m4a/wav/flac | **本技能** |
| 本地视频/音频，要文字稿 | `video-to-text`（它故意不用 copy，直接转 16 kHz 单声道 FLAC 喂 ASR） |
| 链接，要下载成文件 | `video-link-downloader` |
| 已有音频，只要转文字 | `sensevoice-asr` 或 `video-to-text` |

## 概述

把"视频转音频"统一为一条可复用的工作流：先探测音轨编码，再按容器兼容性选择最快的路径——能直接拷贝编码包就 stream copy，不能才重编码。目标是避免 GUI 工具常见的"无谓重编码"，把速度提升到磁盘 I/O 上限。

本技能只处理**音频流提取/转码**，不做语音识别、字幕生成或文字转语音。若用户要"视频转文字"或"AI 人声分离"，明确说明本技能不覆盖，并参考 `references/ffmpeg_audio.md` 中的边界说明。

## 何时使用

- 用户要把 MP4/MKV/MOV/FLV 等视频里的声音单独保存成 M4A、MP3、WAV、FLAC。
- 用户抱怨 FormatFactory/格式工厂转音频慢，想知道有没有更快方法。
- 用户需要批量处理视频音轨，或想绕过 GUI 直接命令行。
- 用户说"抽音轨""提人声""视频转音频""视频转 mp3""只要声音不要画面"。

## 核心决策：copy 还是 encode

先探测，再决策。不要一上来就重编码。

| 目标格式 | 源音轨编码 | 最快方式 | FFmpeg 参数 |
|---|---|---|---|
| M4A | AAC / ALAC | 流拷贝 | `-c:a copy` |
| MP3 | MP3 | 流拷贝 | `-c:a copy` |
| FLAC | FLAC | 流拷贝 | `-c:a copy` |
| WAV | PCM | 流拷贝/仅解封装 | `-c:a copy`（按需转 PCM） |
| M4A | AC3/DTS/其他 | 重编码 AAC | `-c:a aac -b:a 192k` |
| MP3 | AAC/AC3/其他 | 重编码 MP3 | `-c:a libmp3lame -b:a 192k` |
| WAV | 任意有损 | 仅解码 | `-c:a pcm_s16le` |

**原则：stream copy 的速度上限是磁盘读写，不是 CPU；重编码会降到几十倍实时。能 copy 就绝不要 encode。**

## 推荐工作流

### 第 1 步：定位 FFmpeg

优先使用内置脚本 `scripts/extract_audio.py`，它按以下顺序自动定位：

1. 命令行 `--ffmpeg` / `--ffprobe` 显式指定
2. 环境变量 `FFMPEG_PATH`
3. `PATH` 中的 `ffmpeg` / `ffprobe`
4. 常见安装位置：
   - `C:\Program Files\FormatFactory\ffmpeg.exe`
   - `E:\FormatFactory\ffmpeg.exe`
   - 当前工作目录下的 `ffmpeg.exe`

如果都找不到，提示用户提供 FFmpeg 路径，或下载官方静态版，不要用其他库硬凑。

### 第 2 步：探测音轨

脚本内部调用 ffprobe 读取：

- `codec_name`
- `bit_rate`
- `sample_rate`
- `channels`
- 时长（用于最后计算加速比）

同时检查是否存在音频流；没有音频流时直接报错退出。

### 第 3 步：选择模式并执行

运行脚本（示例）：

```bash
python scripts/extract_audio.py "D:\视频.mp4"
```

常用参数：

```bash
# 指定输出格式/路径
python scripts/extract_audio.py input.mp4 -f mp3 -o output.mp3

# 只要最快，目标随源编码自动选（AAC→M4A，MP3→MP3）
python scripts/extract_audio.py input.mkv -f auto

# 强制流拷贝（若编码不兼容，FFmpeg 会失败，用于验证）
python scripts/extract_audio.py input.mp4 --copy -o out.m4a

# 强制重编码，覆盖已有文件
python scripts/extract_audio.py input.mp4 -f mp3 --force-encode --overwrite

# 只打印将执行的命令，不真正运行
python scripts/extract_audio.py input.mp4 -f wav --dry-run

# 多音频轨时选第 2 条
python scripts/extract_audio.py input.mkv --track 1
```

脚本会打印：探测到的编码、选择的模式、完整命令、耗时与相当于多少倍实时。

### 第 4 步：验证结果

对输出文件再跑一次 ffprobe，确认编码、码率、声道与预期一致。若用户关心速度，对比源文件时长与脚本报告的耗时。

## 手写命令速查

当脚本不可用、需要临时给命令时，直接用下面这些模板：

```bash
# 最快：AAC 音轨直接抽成 M4A
ffmpeg -i input.mp4 -map 0:a:0 -vn -dn -sn -c:a copy output.m4a

# MP3 源直接抽
ffmpeg -i input.mp4 -map 0:a:0 -vn -c:a copy output.mp3

# AAC/AC3 → MP3，必须重编码
ffmpeg -i input.mp4 -map 0:a:0 -vn -c:a libmp3lame -b:a 192k output.mp3

# 任意音轨 → WAV（只解码，不编码）
ffmpeg -i input.mp4 -map 0:a:0 -vn -c:a pcm_s16le output.wav

# 任意音轨 → FLAC（无损重编码）
ffmpeg -i input.mp4 -map 0:a:0 -vn -c:a flac output.flac
```

参数说明：

- `-map 0:a:0`：明确只取第一条音频流，避免字幕/附件/数据流混入
- `-vn -dn -sn`：关闭视频、数据、字幕流
- `-c:a copy`：不解码不编码，只搬包，速度最快
- `-b:a 192k`：重编码时的目标码率，语音类内容 128k 足够，音乐类建议 192k 以上
- `--overwrite` 对应 `-y`；不加则脚本用 `-n` 防止误覆盖

## 性能判断

- **极快（几十到几百倍实时）**：CPU 占用接近 0，输出码率与源一致 → stream copy。
- **中等（10–50 倍实时）**：CPU 明显占用，输出码率等于你设的值 → 重编码。
- 大文件在机械硬盘上主要是读盘瓶颈；SSD 上 stream copy 基本等于文件复制速度。

## 常见坑

- **MP4 里的 AC3/DTS**：M4A 容器通常不兼容，必须转 AAC；不要强行 `-c:a copy`，会得到无法播放的文件。
- **多音频轨**：用 `--track N` 或 `-map 0:a:N` 明确指定，否则可能抽到评论音轨。
- **时间戳告警**：stream copy 后偶尔出现负值时间戳，可加 `-avoid_negative_ts make_zero`。
- **WAV 体积**：PCM 未压缩，1 小时立体声 44.1kHz/16bit 约 370 MB，别误以为出了错。
- **隐私**：本技能全程本地处理，不上传音频；不要把它和在线语音识别混为一谈。

## 资源

- `scripts/extract_audio.py`：主执行脚本，负责探测、决策、执行、计时。
- `references/ffmpeg_audio.md`：FFmpeg 音轨处理详细参考，包括兼容矩阵、参数副作用、FormatFactory 拆包结论、基准预期与验证命令。

## 边界说明

- 不生成字幕、不做语音转文字、不做文字转语音。
- 不做基于 AI 模型的人声/伴奏分离；`Split Music` 类功能属于声道运算，不在本技能范围。
- 不修复损坏视频；输入文件无法解复用时，先让用户用 `ffmpeg -v error -i input -f null -` 检查。
