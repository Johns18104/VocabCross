#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ECDICT -> 前端词典 web/data/dict.json

词典是一次性产物：拿 ECDICT 全量词库筛出「考试词 + 高频词」，压缩成
前端点词即查的小字典。平时不用跑，只有想换词库版本或补词时才重建。

    # 先下 ECDICT（约 100MB 的解压 CSV），再指定路径
    python tools/process_dict.py --src /path/to/ecdict.csv

不给 --src 时按 ECDICT_SRC 环境变量找，默认 /tmp/dict/ecdict.csv。

注意：文章的难度（coverage / cefr / exam_tags）由 fetch.py 的 Lexicon 在
抓取时算好，不在这里做——这里只负责词典本身。
"""
import csv
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DICT = os.path.join(ROOT, "web", "data", "dict.json")

KEEP_TAGS = ("zk", "gk", "cet4", "cet6", "ky", "ielts", "toefl", "gre")


def main():
    src = ""
    if "--src" in sys.argv:
        i = sys.argv.index("--src")
        if i + 1 < len(sys.argv):
            src = sys.argv[i + 1]
    src = src or os.environ.get("ECDICT_SRC") or "/tmp/dict/ecdict.csv"

    if not os.path.isfile(src):
        print(f"找不到 ECDICT 词库：{src}\n"
              f"  从 https://github.com/skywind3000/ECDICT 下载 ecdict.csv，"
              f"再用 --src 指过去。", file=sys.stderr)
        return 1

    d = {}
    exam = {"cet4": set(), "cet6": set(), "ky": set(), "ielts": set()}

    with open(src, encoding="utf-8", errors="ignore", newline="") as f:
        for row in csv.DictReader(f):
            w = (row.get("word") or "").strip()
            if not w or not re.fullmatch(r"[A-Za-z][A-Za-z'\-\. ]{0,30}", w):
                continue
            trans = (row.get("translation") or "").strip()
            if not trans:
                continue
            tag = (row.get("tag") or "").strip()
            tags = set(tag.split()) if tag else set()
            try:
                frq = int(row.get("frq") or 0)
            except ValueError:
                frq = 0
            # 只留「考试词」或「有词频」的，剩下的长尾词对精读没用，白占体积
            if not (tags & set(KEEP_TAGS)) and frq == 0:
                continue
            trans = re.sub(r"\\n", " ", trans)
            trans = re.sub(r"\s+", " ", trans)[:150]
            phon = (row.get("phonetic") or "").strip()[:40]
            lw = w.lower()
            if lw not in d:
                d[lw] = [phon, trans, " ".join(sorted(tags)), frq]
            for t in exam:
                if t in tags:
                    exam[t].add(lw)

    tmp = OUT_DICT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT_DICT)

    print(f"写出 {OUT_DICT}")
    print(f"  词条 {len(d)} · 体积 {os.path.getsize(OUT_DICT) / 1048576:.2f}MB")
    for k, v in exam.items():
        print(f"  {k}: {len(v)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
