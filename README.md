# Video to Text / 视频转文字（离线）

**Video to text · 视频转文字 · 视频转字幕底稿 · transcribe video to text**：给一个视频链接或本地视频文件，一条命令出逐字稿。本机 SenseVoice 离线转写，不联网、不上传、不需要 API key，支持批量与整个目录。

> 顺带做好两件配套事：把链接存成本地文件（视频/音频/封面），把本地视频的音轨抽成 mp3/m4a/wav/flac（能流拷贝就绝不重编码）。

三个技能各管一件事，边界写死在各自的 `SKILL.md` 里，不会互相抢活。

| 技能 | 一句话职责 | 输入 → 输出 |
|---|---|---|
| [`video-to-text`](skills/video-to-text/SKILL.md) | 视频/音频/链接 → 逐字稿 | URL、本地文件、整个目录 → txt / md / json |
| [`video-link-downloader`](skills/video-link-downloader/SKILL.md) | 视频链接落成本地文件 | URL → 视频 / 音频 / 封面 |
| [`video-audio-extract`](skills/video-audio-extract/SKILL.md) | 抽音轨，能 copy 就不 encode | 本地视频 → mp3 / m4a / wav / flac |

## 三者关系

```
URL ──(1) video-link-downloader──> 本地视频/音频 ──(2) video-audio-extract──> mp3/m4a/wav/flac
  │                                                          │
  └──────────────────────────────(3) video-to-text ──────────┘
                    内部复用 (1) 取原始音轨 + SenseVoice 离线转写
```

- 只想要文字稿 → 用 (3)，它会自己调用 (1) 拿音轨，不用你手动串联
- 只想要文件、不要文稿 → 用 (1)
- 只想要声音、不要画面 → 用 (2)

`video-to-text` 的转写引擎依赖 [`sensevoice-asr`](https://github.com/) 技能（本仓库不含，见下文「环境依赖」）。

## 安装

```bash
git clone https://github.com/youshidizipian/video-to-text-offline.git
cd video-to-text-offline

# 方式一：复制到 agent 技能目录（默认 ~/.workbuddy/skills）
./install.sh

# 方式二：软链接，改仓库即生效
./install.sh --link

# 方式三：手动
cp -r skills/* ~/.workbuddy/skills/          # Claude Code 用户换成 ~/.claude/skills/
```

`install.sh` 认 `SKILLS_DIR` 覆盖目标目录：`SKILLS_DIR=~/.claude/skills ./install.sh`。

## 环境依赖

| 依赖 | 用途 | 安装 |
|---|---|---|
| Python 3.9+ | 三个脚本只依赖标准库（转写阶段另用引擎 venv） | 系统自带即可 |
| FFmpeg / ffprobe | 抽音轨、合并音视频、转 16k FLAC | 任意发行版；脚本按 `--ffmpeg` → `$FFMPEG_PATH` → `PATH` → 常见安装位置 依次定位 |
| yt-dlp | 链接下载 | `pip install -U yt-dlp`（`video_download.py doctor` 可自动装） |
| SenseVoice 引擎 | 离线转写 | 仅 `video-to-text` 需要，用 `--engine-home` 或 `SENSEVOICE_HOME` 指向引擎根目录 |

自检：

```bash
python skills/video-link-downloader/scripts/video_download.py doctor
python skills/video-audio-extract/scripts/extract_audio.py --help
python skills/video-to-text/scripts/video_to_text.py --dry-run "https://example.com/v"
```

## 快速上手

```bash
# 1. 视频 → 文字稿（最常用）：链接 / 本地文件 / 整个目录都行
python skills/video-to-text/scripts/video_to_text.py "https://www.bilibili.com/video/BVxxxx" --md
python skills/video-to-text/scripts/video_to_text.py "D:/课程/第01讲.mp4" --md
python skills/video-to-text/scripts/video_to_text.py "D:/录音/组会" -o "D:/文稿" --md

# 2. 看链接有哪些清晰度，再下载最高画质（音视频自动合并）
python skills/video-link-downloader/scripts/video_download.py formats "视频URL"
python skills/video-link-downloader/scripts/video_download.py download "视频URL" -o ./downloads

# 3. 本地视频抽音轨：AAC 源直接流拷贝成 m4a，几乎瞬时
python skills/video-audio-extract/scripts/extract_audio.py "D:/课程/第01讲.mp4" -f auto
```

## 设计要点

- **离线优先**：转写用本机 SenseVoice，不上传任何音频，不依赖云端 API、不需要 key，也不吃网络限速。
- **copy 优先**：`video-audio-extract` 先 ffprobe 探测编码，容器兼容就 `-c:a copy`（速度受限于磁盘 I/O），不兼容才重编码，避免 GUI 工具式的无谓转码。
- **不重复加载模型**：`video-to-text` 把一批音频交给同一次转写进程，冷启动的 20–25 s 只付一次。
- **失败不中断**：批量任务里单个链接/文件失败会跳过并汇总，退出码非 0 表示有未完成项。

## 目录结构

```
video-to-text-offline/
├── skills/
│   ├── video-to-text/          SKILL.md + scripts/ + references/
│   ├── video-link-downloader/  SKILL.md + scripts/ + references/
│   └── video-audio-extract/    SKILL.md + scripts/ + references/
├── .claude-plugin/             Claude Code 插件与市场清单
├── install.sh
├── README.md
├── LICENSE                     MIT
└── CHANGELOG.md
```

## 合规

仅处理你拥有或有权保存的内容，遵守目标站点服务条款与版权规定。Cookie 只在本机使用，不要外传或提交进仓库。

## License

MIT
