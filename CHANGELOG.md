# Changelog

## 1.1.0 — 2026-12-11

- 仓库更名为 `video-to-text-offline`，名字里保留 `video to text` 完整短语，并点明「离线」这一差异点
- 目录重组为 `skills/<slug>/` 平铺结构，兼容按 `skills/` 扫描的安装器与插件市场
- 三个 `SKILL.md` 的 `description` 重写：把英文触发词与中文口语触发词前置，明确「什么场景该用我」
- README 首段前置检索关键词（video to text / 视频转文字 / 逐字稿），补安装方式与依赖表
- `install.sh` 支持 `SKILLS_DIR` 指定目标目录、`--link` 软链接安装
- 新增 `.claude-plugin/` 插件与市场清单，支持 `claude plugin marketplace add` 安装

## 1.0.0 — 2026-12-11

- 首次发布：`video-to-text`、`video-link-downloader`、`video-audio-extract` 三个技能
