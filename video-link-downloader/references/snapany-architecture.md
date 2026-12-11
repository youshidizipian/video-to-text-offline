# SnapAny (henghengman-desktop / meowload) 逆向分析

> 分析对象：`C:\Program Files\SnapAny.rar`
> 解压后文件：`SnapAny.exe`(65MB)、`bin/snapany.exe`(12MB)、`hosts.exe`(10MB)、
> `native-messaging-manifest.json`、`uninstall.exe`
> 分析方式：Go 符号表 + 内嵌字符串 + JSON Schema + 组件下载地址提取
> 结论：这是一个 **Go 桌面应用（Wails/WebView + React 前端）**，核心能力是
> **浏览器插件捕获链接 → yt-dlp 解析元数据 → 自研并发分段下载器 → ffmpeg 合并转码**。

---

## 1. 程序组成

| 组件 | 作用 |
|---|---|
| `SnapAny.exe` | 主程序，Go 后端 + 内嵌 React 前端（Ant Design）+ Swagger UI，监听本地 HTTP 端口 |
| `bin/snapany.exe` | CLI（`meowload`），通过 IPC 与主程序通信；也可独立运行 `download`/`convert` |
| `hosts.exe` | Native Messaging Host，浏览器插件 ↔ 桌面端的 stdio JSON-RPC 桥 |
| `native-messaging-manifest.json` | 注册 `com.snapany.desktop`，允许两个 Chrome 扩展 origin 连接 |

```json
{
  "name": "com.snapany.desktop",
  "path": "hosts.exe",
  "type": "stdio",
  "allowed_origins": [
    "chrome-extension://ekofkmacnfchhjplbkdehdkecjoplckc/",
    "chrome-extension://gcoecfgebkokdbahlhodbkmbmdkdcibj/"
  ]
}
```

CLI 用法（从二进制字符串还原）：
```
snapany download https://www.youtube.com/watch?v=xxxx --media_type video
snapany download https://www.youtube.com/watch?v=xxxx --media_type audio,image
snapany convert video.mkv --to mp4
snapany convert audio.wav --to mp3
snapany convert *.png --to webp
```

---

## 2. 包结构（Go 符号还原）

```
henghengman-desktop/backend
├── services/                       # 业务服务层
│   ├── AppService                  # 应用生命周期、配置、目录、用户信息
│   ├── BrowserService              # 检测/安装浏览器插件
│   ├── BrowserExtensionDownloadService  # 插件侧下载 RPC
│   ├── CliIPCService               # CLI 侧下载 RPC
│   ├── Downloader                  # 下载核心编排
│   ├── ConverterService            # 转码服务
│   └── ChecksumService             # AlterMD5（改文件 MD5，规避二次校验）
├── pkg/
│   ├── ytdlp/                      # yt-dlp 封装：buildPostCmd / buildPlayListCmd / parse
│   │   └── yt_dlp_parse/           # 解析 yt-dlp JSON → Format/Post 结构
│   ├── grab/                       # Grab：PreProcess / IsM3u8 / IsMPD / Filename
│   ├── downloader/                 # 并发分段下载：Download / mergeSegments / decryptFile
│   ├── manifest/                   # HLS/DASH/HTTP 清单解析 + AES-128-CBC 解密
│   ├── converter/                  # ffmpeg 封装：Convert / DownloadConvert / ToAudio
│   ├── browser/ + browser/server/  # 插件安装、native messaging RPC 协议
│   ├── task/                       # 异步任务 + 进度事件（AsyncTask/Executor/Manager）
│   └── httpx / retry / semaphore / progress / escape / componentupdate
├── httphandler/                    # 本地 HTTP 路由（/api/file/read 等）
└── types/                          # Post / Media / FileURL / DownloadProgress 等
```

---

## 3. 「视频链接 → 视频文件」完整数据流（核心答案）

```
用户在网页点下载 (浏览器插件)
        │  当前页面 URL + document.cookie + 页面上下文
        ▼
native messaging (hosts.exe, stdio JSON-RPC)  ──►  BrowserExtensionDownloadService
        │  StartDownloadHandler / BatchStartDownloadHandler / ExtractPostHandler
        ▼
ytdlp.Client.Post(url)   [buildPostCmd]
        │  yt-dlp.exe --dump-single-json --no-warnings --ignore-config
        │              --no-cache-dir --ignore-errors [--cookies ...]
        │              [--js-runtime deno] [--extractor-args ...] [--proxy ...]
        ▼
yt_dlp_parse  →  Post{ medias[], video_url, audio_url, preview_url, formats[] }
        │  关键字段: url / fileURL / fallbackURL / header / language / size
        ▼
grab.Grab.PreProcess()
        │  IsM3u8 / IsMPD / IsDuration / IsLive
        │  manifest.Parse → ParseHLS / ParseDASH / ParseHTTP
        │  ToDownloadSegments() → []Segment{URL, FallbackURL, Header, Key}
        ▼
downloader.Client.Download()
        │  ConcurrentNumber 并发分段 + Range 请求 + 断点续传（meta 文件）
        │  decryptFile()  ← AES-128-CBC（manifest.DecryptConfig，PKCS7 去填充）
        │  reportResumeProgress / GetManifestContentLength
        ▼
converter.Client.DownloadConvert()
        │  ffprobe 探测：hasVideo / hasAudio / hasImage / getTotalDuration
        │  视频+音轨分离时 merge；needTranscode 时转码；videoSupportCopy/audioSupportCopy
        ▼
输出目录（downloadDir / postTitleCreateDirectory）
    Progress 事件通过 RPC 回推插件 UI：DownloadProgress / MediaMergeProgress
```

### 关键机制逐条说明

1. **解析与下载分离**：yt-dlp 只用来「取信息」（`--dump-single-json`），不负责下载。
   真正的下载由自研 Go `downloader` 完成——这是它能做并发分段、断点续传、
   备用 URL（`fallbackURL`）、自定义 header、直播停止（`StopLiveStream`）的原因。

2. **清单（manifest）统一处理**：无论 HLS(`.m3u8`)、DASH(`.mpd`) 还是普通 HTTP，
   都先 `manifest.Parse` 成统一的 `[]Segment`，再交给同一个下载器分段并发拉取。
   `AutoChunkSize` 自动分块，`splitHTTPSegments` 处理 HTTP 分段。

3. ** AES-128-CBC 解密**：`manifest.DecryptConfig.CreateDecoder` /
   `createAES128CBCDecoder` / `downloadKey` / `parseIV` / `removePKCS7Padding`
   ——对加密的 HLS 分片落地解密。

4. **Cookie 是硬性依赖**：`JSError.WithNeedCookie` + `needCookie` 字段说明
   很多站点（会员/登录可见）必须注入浏览器 Cookie，否则失败。
   Cookie 从插件侧经 native messaging 传入（`json:"cookies"` / `"cookie"`）。

5. **两段式媒体合并**：`video_url` 与 `audio_url` 分离时，
   `converter` 用 ffmpeg merge（`-c copy` 优先，必要时重编码）；
   `MediaMergeProgress` 回推进度。

6. **附加能力**：`ChecksumService.AlterMD5` 可改写文件 MD5；
   `componentupdate` 从 CDN 自动更新组件；`ytdlp.IsOversea` 区分国内外线路。

---

## 4. 内嵌组件及版本（可直接复用）

| 组件 | 版本 | 下载地址 |
|---|---|---|
| yt-dlp | 651112 | `https://files.feeprint.com/components/yt-dlp/651112/yt-dlp.exe` |
| ffmpeg | 8.0 | `https://files.feeprint.com/components/ffmpeg/ffmpeg-win-8.0.zip` |
| ffprobe | 8.0 | `https://files.feeprint.com/components/ffprobe/ffprobe-win-8.0.zip` |
| deno | 2.6.7 | `https://files.feeprint.com/components/deno/2.6.7/deno-win-2.6.7.zip` |

备用域名：`https://s3.smilelikeyou.com/components/...`

> 本 skill 选择 `pip install yt-dlp` + `imageio-ffmpeg` 作为等价替代：
> yt-dlp 本身已内置 HLS/DASH 分段并发（`--concurrent-fragments`）、
> AES-128 解密、ffmpeg 合并，功能覆盖 SnapAny 自研下载器的绝大部分场景。

---

## 5. yt-dlp 命令参数（从二进制还原）

SnapAny `buildPostCmd` 使用的关键参数：
```
--dump-single-json      # 只输出元数据 JSON，不下载
--no-warnings           # 静默警告
--ignore-config         # 忽略用户 yt-dlp 配置
--no-cache-dir          # 禁用缓存
--ignore-errors         # 忽略单条错误继续
--flat-playlist         # 扁平播放列表（列表解析）
--playlist-end N        # 限制列表条数
--yes-playlist / --no-playlist
--cookies <file>        # Cookie 注入
--extractor-args <k:v>  # 站点专属参数
--socket-timeout N
--retries N
--js-runtime deno       # JS 挑战运行时
--proxy <url>
```

---

## 6. 数据结构（JSON Schema 字段还原）

- **请求**：`url`(required) / `media_type`(video|audio|image) / `cookies` / `downloadDir` /
  `maxDownloadTaskNumber` / `videoDefaultResolution` / `postTitleCreateDirectory`
- **Post**：`post_url` / `post_title` / `post_text` / `avatar_url` / `banner_url` /
  `video_url` / `video_proxy_url` / `audio_url` / `audio_proxy_url` /
  `preview_url` / `resource_url` / `medias[]` / `needCookie`
- **Format**（yt-dlp 解析）：`format_id` / `format_name` / `format_note` /
  `ext` / `resolution` / `vcodec` / `acodec` / `filesize` / `filesize_approx` /
  `audio_ext` / `video_ext` / `_format_sort_fields`
- **FileURL**：`url` / `fallbackURL` / `header{}` / `language` / `size`
- **进度**：`DownloadProgress` / `MediaMergeProgress` / `ConverterProgress` / `TestResult`

---

## 7. 对本 skill 的启示（已落地）

| SnapAny 机制 | 本 skill 对应实现 |
|---|---|
| 插件传 Cookie | `--cookies-from-browser` / `--cookies` |
| yt-dlp 取元数据 | `extract` 子命令（`--dump-single-json` 等价） |
| 并发分段下载 | `--concurrent-fragments N` |
| 清单统一处理 | yt-dlp 内置 HLS/DASH 支持 |
| 视频+音轨合并 | `format=bv*+ba` + ffmpeg merge |
| 转码 | `convert` 子命令 / `postprocessors` |
| 批量下载 | `batch` 子命令 |
| 插件 RPC 进度回推 | `ProgressHook` 终端进度 |
