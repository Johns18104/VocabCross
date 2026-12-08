#!/usr/bin/env bash
# 清 jsDelivr 的分支缓存。
# 前端读数据优先走 CDN（境内比 api.github.com 快 5 倍），但 jsDelivr 对 @main
# 有 12 小时缓存。推完不清，同学第二天看到的还是昨天的库、还少着新文章。
# 只清当前索引里列出的文件，没列出来的（比如已删除的旧分片）不用管。
set -u
REPO="Johns18104/VocabCross"
BRANCH="main"

files=$(python3 - <<'PY'
import json
out = []
try:
    idx = json.load(open("data/index.json"))
    out.append("data/index.json")
    out += ["data/" + s["file"] for s in idx.get("shards", [])]
except Exception:
    pass
try:
    q = json.load(open("data/q/index.json"))
    out.append("data/q/index.json")
    out += ["data/" + s["file"] for s in q.get("shards", [])]
except Exception:
    pass
print("\n".join(out))
PY
)

n=0
while read -r f; do
  [ -z "$f" ] && continue
  curl -s -m 15 "https://purge.jsdelivr.net/gh/${REPO}@${BRANCH}/${f}" > /dev/null || true
  n=$((n + 1))
done <<< "$files"
echo "purged $n files"
