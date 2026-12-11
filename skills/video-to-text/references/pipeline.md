# 流水线细节与排错

## 三阶段链路

### ① 取源（URL 走 video-link-downloader，本地直接用）

URL 调用 `video_download.py download URL --media-type audio --keep-source -o <tmp> --output-template src_NNN.%(ext)s`。

- `--keep-source` 是关键：保留站点原始音轨（m4a/webm），**不做 mp3 有损转码**，避免「m4a → mp3 → FLAC」的二次有损。
- `--no-overwrite` + 序号模板：批量下载互不覆盖。
- Cookie / 代理 / 反爬参数原样透传：`--cookies-from-browser`、`--cookies`、`--proxy`、`--headers`、`--js-runtime`、`--extractor-args`。
- 视频标题从下载脚本结尾的 JSON 结果里解析，用作最终文件名；本地输入用源文件主名。

本地输入可以是文件、也可以是目录（按支持的音视频后缀递归收集、去重、保持顺序）。

### ② 预处理为 ASR 最优格式（一次解码 + 一次重采样）

用 SenseVoice 自带 ffmpeg：

```bash
ffmpeg -hide_banner -loglevel error -y -i 源 -map 0:a:0 -vn -dn -sn \
  -ac 1 -ar 16000 -sample_fmt s16 <tmp>/NNN__标题.flac
```

**参数为什么这么定：**

| 选择 | 原因 |
|---|---|
| `-map 0:a:0` | 只取第一条音频流，避免字幕/附件/多音轨（评论轨）混入 |
| 16 kHz | SenseVoice 训练采样率；funasr 内部固定按 16k 提特征，否则要再重采样 |
| mono | 模型输入是单声道，提前混缩，避免不可控的混缩方式 |
| s16（16-bit） | 模型精度不需要 24/32 bit；不指定时 ffmpeg 默认 24 bit，体积翻倍无收益 |
| FLAC | 无损压缩、soundfile 原生可读，体积约 WAV 的一半（4 小时会议：FLAC 219 MB / WAV 465 MB） |

**为什么这里不用 `-c:a copy`**：`video-audio-extract` 的「能 copy 就 copy」对「只要音频文件」完全正确，但转文稿的目标不同——SenseVoice 最终要 16 kHz 单声道 PCM。先 copy 出 AAC/M4A，模型内部仍要再解码 + 重采样，等于把解码拆成两段；源容器复杂（MKV/TS/AVI）或多音轨时还多一层容器兼容风险。这里直接一次解码到 ASR 格式，链路更短更稳，速度瓶颈本来也在读盘。

### ③ 本地转写（sensevoice-asr）

所有 FLAC **一次性**传给同一个 `transcribe.py` 进程，模型只加载一次。>30 s 自动走 fsmn-vad 切分再按自然段合并。
输出 `.txt`（正文）+ 可选 `.json`（语种/情感/事件/时长/耗时）+ 可选 `.md`（带元信息）。

转写后按 `NNN__标题.*` 的编号改回「标题.*」并归位，避免同名互撞；同名已存在时默认加 `-2`/`-3`（`--overwrite` 才覆盖）。

## 运行环境

- 引擎根目录：`D:\models\sensevoice`（`models\SenseVoiceSmall` 必须有 `model.pt`）。
- venv 已修复：`.venv\Scripts\python.exe` 可直接运行，torch 2.15.0+cpu / funasr 1.4.19 / numpy 1.26.4 可导入；**不需要**启动器或 PYTHONPATH 注入。
- 引擎搬家：设 `SENSEVOICE_HOME`，或用 `--engine-home` / `--engine-python`。
- 编排脚本调用转写时自动设置 `SENSEVOICE_HOME` 环境变量。

## 依赖定位优先级

**ffmpeg**：`--ffmpeg` → `FFMPEG_PATH` → 引擎自带 `tools\ffmpeg\bin\ffmpeg.exe` → `C:\Program Files\FormatFactory\ffmpeg.exe` / `E:\FormatFactory\ffmpeg.exe` → `PATH`。
优先引擎自带版本，它与 FunASR 环境已验证兼容，避免不同构建的解码差异。

**转写脚本**：`--transcriber` → `SENSEVOICE_TRANSCRIBE` → `~/.workbuddy/skills/sensevoice-asr/scripts/transcribe.py` → 本技能目录下的 `transcribe.py`（若存在）。
单一真相源是 `sensevoice-asr`；本技能不再内置副本，避免两边改版不同步。

**下载脚本**：`--downloader` → `VIDEO_DOWNLOADER_SCRIPT` → `<skills>/video-link-downloader/scripts/video_download.py`。
技能根目录可用 `WORKBUDDY_SKILLS_ROOT` 覆盖。

## 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 下载失败 "Video not found" / 只有低清 | 站点要 Cookie：`--cookies-from-browser chrome` |
| YouTube 403 / bot 校验 | `--js-runtime deno` + `--extractor-args "youtube:player_client=android"` |
| 报找不到 SenseVoice 模型 | 检查 `D:\models\sensevoice\models\SenseVoiceSmall`，或 `--engine-home` 指过去 |
| 找不到 ffmpeg | `--ffmpeg` 指向任一 ffmpeg.exe；抽音轨不需要额外解码库 |
| 某文件「转码失败」 | 源可能没有音轨或已损坏：`ffmpeg -v error -i 文件 -f null -` 检查 |
| 转写结果为空 / 掉字 | 强噪声、远场、多人抢话；确认没误加 `--no-vad` |
| 识别成错误语种 | 已知语种时显式 `--language zh` |
| 中文数字/标点不对 | 别加 `--no-itn`（默认开启归一化） |
| 要字幕时间轴 | 不产 SRT；需另做 VAD 分段逐段转写方案，不要谎报已生成 |
| 旧稿被加了 `-2` | 默认不覆盖；要刷新同一份加 `--overwrite` |

## 速度基准（本机 CPU）

| 环节 | 参考值 |
|---|---|
| 抽 16 kHz FLAC | 几十倍实时，瓶颈在读盘；2 s 音频几乎瞬时 |
| Python/torch/funasr 导入 | 约 20 s（冷启动，每批次只付一次） |
| 模型与 VAD 加载 | 约 2 s |
| 转写 | RTF ≈ 0.06（67 s 约 4 s；5.6 s 约 0.4 s） |
| 首次完整端到端 | 5.6 s 样例实测总耗时约 25 s，几乎全是导入开销 |
| 批量 N 个 | 模型只加载一次，总耗时接近单文件累加，不会 N 倍冷启动 |

## 实测记录

- 官方样例 `zh.mp3`（5.6 s）：输出「开放时间早上9点至下午5点。」与官方 `zh.txt` 完全一致。
- YouTube `dQw4w9WgXcQ`（213 s，英文歌）：下载 3.27 MiB → FLAC → 转写 13–16 s，歌词正确；但唱歌场景的语种/情感标签不准（模型局限）。
- 目录批量（en+zh 两个文件，同一次进程）：模型只加载一次，26 s 完成；重跑自动产出 `-2` 后缀，不破坏旧稿。
