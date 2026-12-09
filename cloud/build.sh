#!/bin/bash
# 组装一份可以直接部署的目录：app.py + web/ + data/。
#
# 数据来源是**私有仓库** vocabcross-data（正文和译文不跟公开代码一起放）。
# 顺序：本地已有 clone 就直接用 → 没有就浅克隆一份到缓存目录。
# 想要一份暖数据（首访不用现拉分片），就把 clone 留着，别每次都删。
#
# 用法：
#   ./cloud/build.sh                      # 产出到 ../vocabcross-cloud/dist
#   DIST=/tmp/x ./cloud/build.sh
#   DATA_SRC=/path/to/data ./cloud/build.sh
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
DIST="${DIST:-$SRC/../vocabcross-cloud/dist}"
DATA_REPO="${DATA_REPO:-https://github.com/Johns18104/vocabcross-data.git}"
DATA_CACHE="${DATA_CACHE:-$SRC/../.data-cache}"

# 1) 找数据
DATA_SRC="${DATA_SRC:-}"
if [ -z "$DATA_SRC" ]; then
  if [ -d "$SRC/../vocabcross-data/data" ]; then
    DATA_SRC="$SRC/../vocabcross-data/data"
  else
    if [ ! -d "$DATA_CACHE/.git" ]; then
      echo "本地没有数据副本，浅克隆私有仓库到 $DATA_CACHE"
      GIT_TERMINAL_PROMPT=0 git -c http.version=HTTP/1.1 clone -q --depth 1 "$DATA_REPO" "$DATA_CACHE"
    else
      GIT_TERMINAL_PROMPT=0 git -C "$DATA_CACHE" -c http.version=HTTP/1.1 pull -q --ff-only || true
    fi
    DATA_SRC="$DATA_CACHE/data"
  fi
fi

if [ ! -f "$DATA_SRC/index.json" ]; then
  echo "找不到数据：$DATA_SRC/index.json" >&2
  exit 1
fi

# 2) 组装
rm -rf "$DIST"
mkdir -p "$DIST"
cp "$HERE/app.py" "$DIST/app.py"

# web/data 是本地预览用的数据副本（含 4.7MB 的 local.js，分片还是旧版），
# 部署时一律不要：数据只走 dist/data 这一份。
rsync -a --exclude ".DS_Store" --exclude "data/" "$SRC/web/" "$DIST/web/"
rsync -a --exclude ".DS_Store" --exclude "_fails.json" "$DATA_SRC/" "$DIST/data/"
# 词典在前端是按 data/dict.json 取的，数据仓库里有就优先用它，没有再退回仓库副本
if [ -f "$DATA_SRC/dict.json" ]; then
  cp "$DATA_SRC/dict.json" "$DIST/data/dict.json"
else
  cp "$SRC/web/data/dict.json" "$DIST/data/dict.json"
fi

# 3) 口令：从本机密钥文件带进部署目录（不进 git，也不由 HTTP 暴露）
TOKEN_FILE="${TOKEN_FILE:-$HOME/.vocabcross/data_token}"
if [ -f "$TOKEN_FILE" ]; then
  install -m 600 "$TOKEN_FILE" "$DIST/.vc_token"
  echo "  已带上读数据用的 token"
else
  echo "  警告：没有 $TOKEN_FILE，云端只能靠部署时带上的这份数据（新文章拉不到）"
fi

echo "dist 就绪：$DIST ($(du -sh "$DIST" | cut -f1))"
echo "  数据源 $DATA_SRC"
echo "  页面 $(find "$DIST/web" -type f | wc -l | tr -d ' ') 个文件 · 数据 $(find "$DIST/data" -type f | wc -l | tr -d ' ') 个文件"
