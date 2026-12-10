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

# 安全阀：下面是 --delete，本地少一篇，远端就少一篇。万一工作区没先把数据取回来
# （等于拿空库去覆盖），这一下就是整库清空——2026-12-10 真发生过一次（168 篇 → 15 篇）。
# 所以本地条数比远端少就直接拒绝，要缩减库得显式带 ALLOW_SHRINK=1。
count_of() {
  python3 -c "import json,sys;print(len(json.load(open(sys.argv[1])).get('articles') or []))" "$1" 2>/dev/null || echo 0
}
REMOTE_N=$(count_of "$WORK/data/index.json")
LOCAL_N=$(count_of "$SRC/data/index.json")
if [ "${ALLOW_SHRINK:-0}" != "1" ] && [ "$LOCAL_N" -lt "$REMOTE_N" ]; then
  echo "拒绝同步：本地只有 $LOCAL_N 篇，远端有 $REMOTE_N 篇。" >&2
  echo "多半是工作区没先跑 tools/load_data_repo.sh。确认要缩减库，带 ALLOW_SHRINK=1 重跑。" >&2
  exit 1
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
