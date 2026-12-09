#!/bin/bash
# 把 data/ 同步到私有数据仓库（正文和题库不跟公开代码放一起）。
#
# 用法：DATA_TOKEN=xxx ./tools/sync_data_repo.sh "提交说明"
#   DATA_TOKEN  对 vocabcross-data 有 contents:write 的 PAT
#   DATA_REPO   可选，默认 Johns18104/vocabcross-data
#
# 设计要点：
#   - 用 --delete 让仓库严格等于本地 data/，不留孤儿分片
#   - 每轮都是新版本目录，所以提交粒度天然是一整批，不会半截
#   - 没有变化就静默退出，别在 Actions 里报错
set -e

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
DATA_REPO="${DATA_REPO:-Johns18104/vocabcross-data}"
MSG="${1:-sync data $(date -u +%Y-%m-%dT%H:%M)}"
WORK="${SYNC_WORKDIR:-/tmp/vc-data-sync}"

if [ -z "$DATA_TOKEN" ]; then
  echo "缺少 DATA_TOKEN" >&2
  exit 1
fi

if [ -d "$WORK/.git" ]; then
  git -C "$WORK" remote set-url origin "https://x-access-token:$DATA_TOKEN@github.com/$DATA_REPO.git"
  git -C "$WORK" fetch -q --depth 1 origin main
  git -C "$WORK" reset -q --hard origin/main
else
  rm -rf "$WORK"
  # 国内到 github.com 的 443 会间歇性连不上，重试几次再用
  for i in 1 2 3 4; do
    if git -c http.version=HTTP/1.1 clone -q --depth 1 \
        "https://x-access-token:$DATA_TOKEN@github.com/$DATA_REPO.git" "$WORK"; then
      break
    fi
    echo "克隆失败，第 $i 次重试" >&2
    rm -rf "$WORK"
    sleep 6
  done
  [ -d "$WORK/.git" ] || { echo "克隆数据仓库失败" >&2; exit 1; }
fi

rsync -a --delete --exclude ".DS_Store" --exclude "_fails.json" "$SRC/data/" "$WORK/data/"

cd "$WORK"
git add -A
if git diff --cached --quiet; then
  echo "数据无变化"
  exit 0
fi
git -c user.name="vocabcross-bot" -c user.email="vocabcross-bot@users.noreply.github.com" \
  commit -q -m "$MSG"
for i in 1 2 3; do
  if git -c http.version=HTTP/1.1 push -q origin main 2>/dev/null; then
    echo "已同步到数据仓库"
    exit 0
  fi
  git -c http.version=HTTP/1.1 pull -q --rebase origin main || true
  sleep 4
done
echo "推送数据仓库失败（重试 3 次）" >&2
exit 1
