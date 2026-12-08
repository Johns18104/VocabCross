#!/usr/bin/env python3
"""把当前库打成一个本地 JS 包：web/data/local.js

为什么需要它：浏览器对 file:// 页面禁止 fetch 同目录的数据文件（CORS），
双击 index.html 打开时，词典、正文分片、题库全都读不到——只能靠网络，
而网络那边 api.github.com 有匿名限额，CDN 又会停在旧索引上。
<script> 不受这个限制，所以把数据包成 JS 给 file:// 用，双击就能读、断网也能读。

    python tools/make_local.py

只写 web/data/local.js（这个目录不进仓库），http 打开时前端根本不加载它。
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
WEB = os.path.join(ROOT, "web", "data")
OUT = os.path.join(WEB, "local.js")


def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def main():
    files = {}
    idx = load(os.path.join(DATA, "index.json"))
    files["data/index.json"] = idx
    for sh in idx["shards"]:
        files["data/" + sh["file"]] = load(os.path.join(DATA, sh["file"]))

    qidx_path = os.path.join(DATA, "q", "index.json")
    if os.path.exists(qidx_path):
        qidx = load(qidx_path)
        files["data/q/index.json"] = qidx
        for sh in qidx.get("shards", []):
            p = os.path.join(DATA, sh["file"])          # 形如 data/q/<版本>/N.json
            if os.path.exists(p):
                files["data/" + sh["file"]] = load(p)

    dict_path = os.path.join(WEB, "dict.json")
    if os.path.exists(dict_path):
        files["data/dict.json"] = load(dict_path)

    os.makedirs(WEB, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("window.__VC_LOCAL={idx:")
        json.dump(idx, f, ensure_ascii=False, separators=(",", ":"))
        f.write(",files:{")
        first = True
        for k, v in files.items():
            if k == "data/index.json":
                continue
            if not first:
                f.write(",")
            first = False
            f.write(json.dumps(k, ensure_ascii=False) + ":")
            json.dump(v, f, ensure_ascii=False, separators=(",", ":"))
        f.write("}};\n")

    kb = os.path.getsize(OUT) / 1024
    print(f"写出 {OUT}  {round(kb)}KB  文章 {idx.get('count')} 篇  文件 {len(files)} 个")


if __name__ == "__main__":
    main()
