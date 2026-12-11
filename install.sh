#!/usr/bin/env bash
# 把本仓库 skills/ 下的技能安装到 agent 技能根目录。
#   ./install.sh                              → 装到 ~/.workbuddy/skills
#   SKILLS_DIR=~/.claude/skills ./install.sh  → 装到 Claude Code
#   ./install.sh --link                       → 建软链接（改仓库即生效，Windows 需开发者模式）

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${SKILLS_DIR:-$HOME/.workbuddy/skills}"
MODE="copy"
[ "${1:-}" = "--link" ] && MODE="link"

SRC_ROOT="$HERE/skills"
[ -d "$SRC_ROOT" ] || { echo "找不到 $SRC_ROOT" >&2; exit 1; }

SKILLS=(video-to-text video-link-downloader video-audio-extract)

mkdir -p "$TARGET"

for s in "${SKILLS[@]}"; do
  src="$SRC_ROOT/$s"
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
