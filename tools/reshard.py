#!/usr/bin/env python3
"""按当前 SHARD_BYTES 重新分片，不重新抓取。

改分片大小是「配置」层面的改动，但分片是写进仓库的产物；不重跑一次，
老库还会停在旧的分片大小上，前端照旧慢。这个脚本只做重排，
正文一个字都不动，所以跑完 diff 里只有 s/*.json 和 index.json 的 shards 字段。

    python tools/reshard.py          # 看会分成几片
    python tools/reshard.py --apply  # 落盘
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fetch  # noqa: E402


def main():
    lib = fetch.load_library()
    arts = lib["articles"]
    if not arts:
        print("库里没有文章，先跑 fetch.py")
        return 1

    total = sum(len(__import__("json").dumps(a, ensure_ascii=False).encode()) for a in arts)
    print(f"文章 {len(arts)} 篇 · 正文合计 {round(total / 1024)}KB · "
          f"单片上限 {round(fetch.SHARD_BYTES / 1024)}KB")
    print(f"预计 {max(1, -(-total // fetch.SHARD_BYTES))} 片")

    if "--apply" not in sys.argv:
        print("\n（预览模式，加 --apply 才写盘）")
        return 0

    i_kb, s_kb = fetch.emit(arts, lib["links"])
    import json
    idx = json.load(open(fetch.INDEX, encoding="utf-8"))
    print(f"\n完成：index {round(i_kb / 1024)}KB，正文 {len(idx['shards'])} 片 "
          f"共 {round(s_kb / 1024)}KB")
    for sh in idx["shards"]:
        kb = os.path.getsize(os.path.join(fetch.DATA_DIR, sh["file"])) / 1024
        print(f"  {sh['file']:10} {sh['count']:3} 篇 {kb:5.0f}KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
