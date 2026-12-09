#!/bin/bash
# 组装一份可以直接部署的目录：app.py + web/ + data/。
# 不直接上传仓库：那边有 4MB 的 .git 和本地预览用的 web/data，没必要传。
#
# 用法：
#   ./cloud/build.sh            # 产出到 ../vocabcross-cloud/dist
#   DIST=/tmp/x ./cloud/build.sh
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
DIST="${DIST:-$SRC/../vocabcross-cloud/dist}"

rm -rf "$DIST"
mkdir -p "$DIST"
cp "$HERE/app.py" "$DIST/app.py"

# web/data 是本地预览用的数据副本（含 4.7MB 的 local.js，分片还是旧版），
# 部署时一律不要：数据只走 dist/data 这一份。
rsync -a --exclude ".DS_Store" --exclude "data/" "$SRC/web/" "$DIST/web/"
rsync -a --exclude ".DS_Store" "$SRC/data/" "$DIST/data/"
# 词典在前端是按 data/dict.json 取的，但仓库里它躺在 web/data/ 下，搬到 data/ 对齐
cp "$SRC/web/data/dict.json" "$DIST/data/dict.json"

echo "dist 就绪：$DIST ($(du -sh "$DIST" | cut -f1))"
echo "  页面 $(find "$DIST/web" -type f | wc -l | tr -d ' ') 个文件 · 数据 $(find "$DIST/data" -type f | wc -l | tr -d ' ') 个文件"
