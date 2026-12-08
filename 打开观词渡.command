#!/bin/bash
# 双击这个文件：在本地起一个只监听 127.0.0.1 的小服务，然后打开页面。
#
# 为什么要这样，而不是直接双击 web/index.html：
# 浏览器对 file:// 页面禁止读同目录的数据文件（CORS），词典、正文分片、题库都读不到；
# 走 http 之后这些东西才能从本地读，断网也能用，而且比走 CDN 快一个数量级。
set -e
cd "$(dirname "$0")"

# 先把仓库里的库同步到 web/data（前端读的是这份副本）。web/data/{index.json,s,q}
# 不进仓库，只在本机，所以不这么做的话，隔几天就该在页面上看到旧库了。
if [ -f data/index.json ]; then
  cp data/index.json web/data/index.json 2>/dev/null || true
  if [ -d data/s ]; then
    mkdir -p web/data/s
    rsync -a --delete data/s/ web/data/s/ 2>/dev/null || true
  fi
  if [ -d data/q ]; then
    mkdir -p web/data/q
    rsync -a data/q/ web/data/q/ 2>/dev/null || true
  fi
  # 顺手重打一份 file:// 用的数据包（双击 index.html 时读它，见 tools/make_local.py）
  python3 tools/make_local.py >/dev/null 2>&1 || true
fi

PORT=8799
URL="http://127.0.0.1:$PORT/web/index.html"

if curl -s -o /dev/null -m 1 "$URL"; then
  open "$URL"
  echo "服务已经在跑了，直接打开。"
  exit 0
fi

python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 &
PID=$!
trap 'kill $PID 2>/dev/null' EXIT INT TERM

for i in $(seq 1 40); do
  if curl -s -o /dev/null -m 1 "$URL"; then break; fi
  sleep 0.1
done

open "$URL"
echo "本地已启动：$URL"
echo "这个窗口别关（关了服务就停）。要停就按 Ctrl+C。"
wait $PID
