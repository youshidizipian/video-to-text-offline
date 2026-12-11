#!/usr/bin/env bash
# 把本仓库的三个技能安装到 agent 技能根目录。
#   ./install.sh                 → 装到 ~/.workbuddy/skills
#   SKILLS_DIR=/path ./install.sh → 装到指定目录
#   ./install.sh --link         → 建软链接（改仓库即生效，Windows 需开发者模式）

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${SKILLS_DIR:-$HOME/.workbuddy/skills}"
MODE="copy"
[ "${1:-}" = "--link" ] && MODE="link"

SKILLS=(video-link-downloader video-audio-extract video-to-text)

mkdir -p "$TARGET"

for s in "${SKILLS[@]}"; do
  src="$HERE/$s"
  dst="$TARGET/$s"
  [ -f "$src/SKILL.md" ] || { echo "跳过 $s：缺少 SKILL.md" >&2; continue; }

  if [ -e "$dst" ] || [ -L "$dst" ]; then
    if [ "$MODE" = "copy" ]; then
      echo "更新 $s"
      rm -rf "$dst"
    else
      echo "跳过 $s：目标已存在，先删除 $dst"
      continue
    fi
  fi

  if [ "$MODE" = "link" ]; then
    ln -s "$src" "$dst" && echo "已链接 $s -> $dst"
  else
    cp -r "$src" "$dst" && echo "已复制 $s -> $dst"
  fi
done

echo
echo "完成。目标目录：$TARGET"
