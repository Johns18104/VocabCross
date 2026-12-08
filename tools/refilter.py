#!/usr/bin/env python3
"""把已经在库里的政治/敏感稿清出去。

抓取时只拦新文章，规则收紧之后旧文章还躺在库里、页面上照样能翻到。
所以每次改完 filters.py 就跑一次这个脚本：删索引条目、删正文分片里的段落、删对应题库。

用法：
    python tools/refilter.py            # 只看会删哪些，不落盘
    python tools/refilter.py --apply    # 真的写盘
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from filters import block_reason  # noqa: E402

DATA = os.path.join(ROOT, "data")
INDEX = os.path.join(DATA, "index.json")
QINDEX = os.path.join(DATA, "q", "index.json")


def jload(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def jdump(p, d):
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))


def main(apply):
    idx = jload(INDEX)
    dead = {}          # id -> 原因

    # 1) 先用正文判定，正文不在分片里就退回标题 + 摘要
    shard_data = {}
    for s in idx["shards"]:
        p = os.path.join(DATA, s["file"])
        d = jload(p)
        shard_data[s["file"]] = d
        for a in d["articles"]:
            body = "\n\n".join(a.get("body") or [])
            why = block_reason(a.get("title", ""), body or a.get("excerpt", ""))
            if why:
                dead[a["id"]] = why

    if not dead:
        print("没有命中，库里是干净的")
        return

    print(f"命中 {len(dead)} 篇：")
    for s in idx["shards"]:
        for a in shard_data[s["file"]]["articles"]:
            if a["id"] in dead:
                print(f"  [{dead[a['id']]}] {a['title'][:72]}")
    if not apply:
        print("\n只是预览。加 --apply 才会落盘。")
        return

    # 2) 正文分片：原地删条目（不重新分片，省得抖动）
    for s in idx["shards"]:
        d = shard_data[s["file"]]
        d["articles"] = [a for a in d["articles"] if a["id"] not in dead]
        jdump(os.path.join(DATA, s["file"]), d)
        s["count"] = len(d["articles"])
        s["ids"] = [a["id"] for a in d["articles"]]

    # 3) 元数据索引
    idx["articles"] = [a for a in idx["articles"] if a["id"] not in dead]
    idx["count"] = len(idx["articles"])
    jdump(INDEX, idx)

    # 4) 题库：对应篇目的题一起删
    if os.path.exists(QINDEX):
        qidx = jload(QINDEX)
        for s in qidx.get("shards", []):
            p = os.path.join(DATA, s["file"])
            q = jload(p)
            q["items"] = [x for x in q.get("items", []) if x.get("a") not in dead]
            jdump(p, q)
            s["count"] = len(q["items"])
            s["ids"] = [x["a"] for x in q["items"] if x.get("a")]
        qidx["count"] = sum(s["count"] for s in qidx.get("shards", []))
        jdump(QINDEX, qidx)

    left = idx["count"]
    print(f"\n已删除 {len(dead)} 篇，库里剩 {left} 篇")


if __name__ == "__main__":
    main("--apply" in sys.argv)
