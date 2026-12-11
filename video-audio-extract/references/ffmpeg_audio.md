# FFmpeg 音轨提取参考

## 1. 核心原则

"视频转音频"在 FFmpeg 里只是**流选择 + 解封装**，与语音识别无关。速度差异只来自一件事：是否重编码。

- **stream copy（`-c:a copy`）**：不解压缩、不重新压缩，只把压缩后的音频包从视频容器搬进音频容器。CPU 几乎不参与，速度上限是磁盘吞吐。
- **重编码（`-c:a aac` / `libmp3lame` 等）**：先解码成 PCM，再编码成目标格式。音频编码本身很轻，通常仍有 10–50 倍实时，但比 copy 慢一个数量级。

## 2. 容器/编码兼容矩阵

| 源编码 | → M4A | → MP3 | → WAV | → FLAC |
|---|---|---|---|---|
| AAC | copy | 转 MP3 | 解码 PCM | 转 FLAC |
| ALAC | copy | 转 MP3 | 解码 PCM | 转 FLAC |
| MP3 | 转 AAC | copy | 解码 PCM | 转 FLAC |
| AC3 / E-AC3 | 转 AAC | 转 MP3 | 解码 PCM | 转 FLAC |
| DTS | 转 AAC | 转 MP3 | 解码 PCM | 转 FLAC |
| FLAC | 转 AAC | 转 MP3 | 解码 PCM | copy |
| PCM | 转 AAC | 转 MP3 | copy/转码 | 转 FLAC |

注意：M4A 是 MP4 容器的音频专用扩展名，常见兼容编码是 AAC/ALAC。把 AC3/DTS 强行 copy 进 M4A 会生成播放器无法识别的文件。

## 3. 常用命令模板

```bash
# 探测音轨
ffprobe -v error -select_streams a:0 \
  -show_entries stream=codec_name,bit_rate,sample_rate,channels:format=duration \
  -of json input.mp4

# 最快路径：AAC → M4A
ffmpeg -i input.mp4 -map 0:a:0 -vn -dn -sn -c:a copy output.m4a

# MP3 直接抽
ffmpeg -i input.mp4 -map 0:a:0 -vn -c:a copy output.mp3

# 必须转码：AAC/AC3 → MP3
ffmpeg -i input.mp4 -map 0:a:0 -vn -c:a libmp3lame -b:a 192k output.mp3

# 必须转码：任意 → AAC/M4A
ffmpeg -i input.mp4 -map 0:a:0 -vn -c:a aac -b:a 192k output.m4a

# 只解码，不编码：→ WAV
ffmpeg -i input.mp4 -map 0:a:0 -vn -c:a pcm_s16le output.wav

# 无损重编码：→ FLAC
ffmpeg -i input.mp4 -map 0:a:0 -vn -c:a flac -compression_level 5 output.flac
```

### 参数细节

- `-map 0:a:0`：只选第一条音频流。比 `-vn` 更精确，能避开字幕、附件、数据流。
- `-vn -dn -sn`：显式关闭视频/数据/字幕，防止容器自动带入。
- `-n` / `-y`：不覆盖 / 覆盖。批量脚本默认用 `-n` 更安全。
- `-avoid_negative_ts make_zero`：stream copy 后偶尔出现负时间戳，加上可修正。
- `-map_metadata -1 -map_chapters -1`：丢弃元数据和章节，略微减少开销；需要保留时不要加。
- `-movflags +faststart`：只影响 MP4/M4A 的在线播放首帧体验，对本地提取速度无帮助。

## 4. 速度预期

| 场景 | 典型速度 | CPU 占用 | 瓶颈 |
|---|---|---|---|
| MP4(AAC) → M4A，copy | 几十到几百倍实时 | < 5% | 磁盘 |
| MKV(AC3) → M4A，转 AAC | 10–50 倍实时 | 中等 | 编码 |
| 任意 → WAV | 10–50 倍实时 | 低到中 | 写盘（PCM 体积大） |
| 大文件在机械硬盘 | 显著下降 | 低 | 随机/顺序读盘 |

判断当前流程是否走了 copy：看 CPU 是否接近 0，以及输出音轨码率是否与源一致。两者都满足就是 copy。

## 5. 改进空间排序

1. **确保能 copy 就 copy**——唯一的数量级提升。
2. **绕过 GUI**——Qt 启动、MediaInfo 探测、进程调度有小幅但确定的开销。
3. **多文件并行**——用 shell 批量并跑多个 ffmpeg 进程；单文件内部无并行空间。
4. **减少元数据/章节复制**——收益很小，非必要不做。
5. **音频硬件加速**——基本无效，不要为此增加复杂度。

## 6. FormatFactory 拆包结论（来源：FormatFactory 5.22 安装包静态分析）

- 更新日志 V5.20 明确写有 "Update the encoder core to the latest ffmpeg 7.1"。
- 包内包含 `ffmpeg.exe`（约 362 KB，动态链接）、`ffprobe.exe`，以及 `avcodec.dll`（约 39 MB）、`avformat.dll`、`avutil.dll`、`swresample.dll`、`swscale.dll`、`MediaInfo.dll`。
- 由此可知其视频转音频能力完全建立在 FFmpeg 之上，不是自研解码器。
- V5.22 新增"文档转 MD"，因此包内另有 Python 3.12 + markitdown；`markitdown/converters/_audio_converter.py` 与 `_transcribe_audio.py` 是语音转文字链路（pydub 转 WAV + `recognize_google()`），与音频提取不是同一功能，且该包缺少 `speech_recognition` 依赖，开箱不会产出文字稿。
- "Split Music"（V5.11 人声分离）未携带 demucs/spleeter 等模型，推断为 FFmpeg 声道运算（中置抵消），不是 AI 分离。

结论：用随包或直接调用的 FFmpeg `-c:a copy` 提取音轨，在原理上已经达到 FormatFactory GUI 能做到或应做到的最快路径；GUI 只是额外壳层。

## 7. 验证与排错

```bash
# 检查源文件是否有音频流、编码是什么
ffprobe -v error -show_streams -select_streams a input.mp4

# 校验输出是否和预期一致
ffprobe -v error -select_streams a:0 \
  -show_entries stream=codec_name,bit_rate,sample_rate,channels -of default=nw=1 output.m4a

# 源文件是否本身损坏
ffmpeg -v error -i input.mp4 -f null -
```

常见报错含义：

- `Unknown encoder 'libmp3lame'`：该 FFmpeg 构建未编入 MP3 编码器，换用官方静态版或改用 AAC。
- `Could not find tag for codec ac3 in stream #0`：目标容器不支持该编码，必须重编码。
- `Output file already exists. Exiting.`：脚本默认 `-n`；确认后加 `--overwrite`。

## 8. 边界

- 不做语音识别、字幕生成、翻译或 TTS。
- 不修复损坏文件。
- 不上传任何音频，全程本地处理。
- WAV/FLAC 的无损输出体积远大于有损源，属正常现象。
