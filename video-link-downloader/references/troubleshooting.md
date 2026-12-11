# 视频链接下载：决策与排错手册

## 1. 下载失败时的决策树

```
下载报错 / 拿不到视频
│
├─ "Video not found" / "404" / 只有 360p
│   └─ 大概率是 Cookie 问题（SnapAny 的 JSError.WithNeedCookie 就是为此设计）
│       ├─ 有浏览器登录 → --cookies-from-browser chrome|edge|firefox|safari
│       └─ 无登录 → --cookies <Netscape cookie.txt> 或导出 Cookie
│
├─ "Sign in to confirm you're not a bot" / 403（YouTube）
│   ├─ --js-runtime deno   （SnapAny 内置 deno 2.6.7 专门对付此问题）
│   ├─ --extractor-args "youtube:player_client=android"
│   └─ 换代理 --proxy
│
├─ 只有视频没声音 / 只有音频没画面
│   └─ 该站点音视频分离，需合并：--media-type video（默认 bv*+ba 自动合并）
│      确认 ffmpeg 可用：python video_download.py doctor
│
├─ 下载极慢
│   ├─ 提高并发：--concurrent-fragments 8（HLS/DASH 有效）
│   └─ 降低清晰度：--height 720
│
├─ 播放列表只下了第一个
│   └─ 加 --playlist
│
├─ "unsupported URL" / 站点不支持
│   ├─ 先用 extract 确认能否解析
│   └─ 检查 yt-dlp 版本：python -m pip install -U yt-dlp
│
└─ m3u8 直播 / 录播
    ├─ 录播 m3u8：直接 download（yt-dlp 原生支持）
    └─ 直播：yt-dlp 边下边存，Ctrl+C 结束即得到当前已缓冲片段
```

## 2. 参数速查

| 需求 | 命令 |
|---|---|
| 探测链接信息 | `extract URL` |
| 列出清晰度 | `formats URL` |
| 下载最高画质 | `download URL --media-type video` |
| 限 1080p | `download URL --height 1080` |
| 只下音频转 mp3 | `download URL --media-type audio --audio-format mp3` |
| 只封面图 | `download URL --media-type image` |
| 带 Cookie（浏览器） | `--cookies-from-browser chrome` |
| 带 Cookie（文件） | `--cookies cookies.txt` |
| 反爬（YouTube） | `--js-runtime deno --extractor-args "youtube:player_client=android"` |
| 代理 | `--proxy http://127.0.0.1:7890` |
| 并发分段 | `--concurrent-fragments 8` |
| 批量 | `batch urls.txt` |
| 本地转码 | `convert input.mp4 --to mp3` |

## 3. Cookie 导出方法

**浏览器插件自动读取（推荐）**：`--cookies-from-browser chrome`
（Chrome/Edge 可能需在浏览器内授权 WorkBuddy 所在进程）

**手动导出 Netscape 格式**：
1. 安装浏览器扩展 "Get cookies.txt LOCALLY"
2. 登录目标网站
3. 导出 cookies.txt
4. 传给 `--cookies cookies.txt`

## 4. 环境自检与引导

```bash
python video_download.py doctor          # 检查 yt-dlp / ffmpeg
```
- 无 yt-dlp：脚本自动 `pip install -U yt-dlp`
- 无 ffmpeg：脚本自动 `pip install -U imageio-ffmpeg`（内置静态 ffmpeg）
- Windows 也可用 `winget install Gyan.FFmpeg`
- macOS 可用 `brew install ffmpeg`

## 5. 合法与合规提醒

- 仅下载**你有权访问/保存**的内容（自有内容、CC 授权、平台允许离线缓存的内容）。
- 尊重目标网站的 ToS 与版权；不要用于分发受版权保护的内容。
- 处理登录 Cookie 时注意隐私，不要外传。
