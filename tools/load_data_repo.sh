#!/bin/bash
# 把私有数据仓库的 data/ 取回工作区，供 fetch.py / gen_quiz.py 在「已有库」上继续做。
#
# 为什么需要它：正文和题库已经不放在公开仓库里（历史也清掉了），所以 Actions
# 里 checkout 出来的工作区**没有 data/**。而抓取和出题都是增量逻辑——它们要读
# 现有的 index.json 和分片才知道「哪些已经抓过、哪些已经出过题」。少了这一步，
# 脚本会以为是空库，重新抓十几篇，再被 sync 的 --delete 推上去，等于把整库删了。
# 2026-12-10 就是这样误删过一次（168 篇 → 15 篇），已回滚。
#
# 用法：DATA_TOKEN=xxx ./tools/load_data_repo.sh
#   DATA_TOKEN  对 vocabcross-data 有读权限的 PAT
#   DATA_REPO   可选，默认 Johns18104/vocabcross-data

set -e

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
DATA_REPO="${DATA_REPO:-Johns18104/vocabcross-data}"
WORK="${HYDRATE_WORKDIR:-/tmp/vc-data-hydrate}"
MAX_RETRY="${MAX_RETRY:-4}"

if [ -z "$DATA_TOKEN" ]; then
  echo "缺少 DATA_TOKEN，无法取回数据仓库" >&2
  exit 1
fi

ok=0
for i in $(seq 1 "$MAX_RETRY"); do
  if [ -d "$WORK/.git" ]; then
    git -C "$WORK" remote set-url origin "https://x-access-token:$DATA_TOKEN@github.com/$DATA_REPO.git"
    git -C "$WORK" -c http.version=HTTP/1.1 fetch -q --depth 1 origin main &&
      git -C "$WORK" reset -q --hard origin/main && ok=1
  else
    rm -rf "$WORK"
    git -c http.version=HTTP/1.1 clone -q --depth 1 \
      "https://x-access-token:$DATA_TOKEN@github.com/$DATA_REPO.git" "$WORK" && ok=1
  fi
  [ "$ok" = 1 ] && break
  echo "取回数据失败，第 $i 次重试" >&2
  sleep 6
done

if [ "$ok" != 1 ] || [ ! -f "$WORK/data/index.json" ]; then
  echo "取不到 $DATA_REPO 的 data/index.json，中止（宁可失败，也不要拿空库去覆盖）" >&2
  exit 1
fi

mkdir -p "$SRC/data"
rsync -a --exclude ".DS_Store" --exclude "_fails.json" "$WORK/data/" "$SRC/data/"

COUNT=$(python3 -c "import json,sys;print(len(json.load(open(sys.argv[1])).get('articles') or []))" \
  "$SRC/data/index.json" 2>/dev/null || echo "?")
echo "已取回数据仓库：文章 $COUNT 篇"
