#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按考试口径重算存量文章的难度标签（回填 index.json）。

只改 index.json 里的元数据，正文分片和题库都不动：
  coverage / cefr / cet6_ratio / ielts_ratio / exam_out / exam_tags

口径见 fetch.py 的 EXAM_OUT：一个词既不在通用高频 3000 词里、也不在
该考试（含更低级别）词表里，就算超纲。

    python tools/retag_exams.py --data ../vocabcross-data/data
    python tools/retag_exams.py --data /tmp/vc-data-hydrate/data --dry-run
"""
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from fetch import Lexicon, EXAM_OUT  # noqa: E402

LEX = os.path.join(ROOT, "lexicon.json")


def pct(v, p):
    v = sorted(v)
    return v[int(p * (len(v) - 1))] if v else 0


def main():
    data = "/tmp/vc-data-hydrate/data"
    if "--data" in sys.argv:
        data = sys.argv[sys.argv.index("--data") + 1]
    dry = "--dry-run" in sys.argv
    idx_p = os.path.join(data, "index.json")
    ix = json.load(open(idx_p, encoding="utf-8"))
    lex = Lexicon(LEX)

    bodies = {}
    for sh in ix["shards"]:
        for a in json.load(open(os.path.join(data, sh["file"]), encoding="utf-8"))["articles"]:
            bodies[a["id"]] = " ".join(a.get("body") or [])

    rows, changed = [], 0
    for a in ix["articles"]:
        text = bodies.get(a["id"], "")
        if not text:
            continue
        s = lex.score(text)
        # 词数用索引里的（和页面显示保持一致），没有就现数
        if s["cefr"] != a.get("cefr") or s["exam_tags"] != a.get("exam_tags"):
            changed += 1
        a.update(s)
        rows.append(a)

    # ---- 统计 ----
    n = len(rows)
    print(f"文章 {n} 篇，标签有变化 {changed} 篇")
    print("\n难度分布：" + "  ".join(f"{k} {v}" for k, v in sorted(Counter(r["cefr"] for r in rows).items())))
    print("\n考试标签命中（超纲率阈值见 fetch.EXAM_OUT）：")
    for k, _, th, name in EXAM_OUT:
        hit = sum(1 for r in rows if r["exam_tags"].count(name))
        vals = [r["exam_out"][k] for r in rows]
        print(f"  {name:3s} ≤{th*100:.0f}%  {hit:3d} 篇 ({hit/n*100:4.0f}%)   "
              f"超纲率 中位 {pct(vals,.5)*100:.1f}%  p10 {pct(vals,.1)*100:.1f}%  p90 {pct(vals,.9)*100:.1f}%")
    print("\n标签数量分布：" + str(dict(sorted(Counter(len(r["exam_tags"]) for r in rows).items()))))
    print("\n按难度看「四级可读」：")
    for lv in ("B1", "B2", "C1"):
        sub = [r for r in rows if r["cefr"] == lv]
        if not sub:
            continue
        ok = sum(1 for r in sub if "四级" in r["exam_tags"])
        print(f"  {lv} {len(sub):3d} 篇，四级可读 {ok} 篇；超纲率中位 "
              f"{pct([r['exam_out']['cet4'] for r in sub], .5)*100:.1f}%")

    # ---- 题库按考试 ---- 
    qidx_p = os.path.join(data, "q", "index.json")
    if os.path.isfile(qidx_p):
        q = json.load(open(qidx_p, encoding="utf-8"))
        per = Counter()
        bytag = Counter()
        amap = {r["id"]: r for r in rows}
        for sh in q["shards"]:
            for it in json.load(open(os.path.join(data, sh["file"]), encoding="utf-8"))["items"]:
                for name in (it.get("sets") or {}):
                    per[name] += 1
                    a = amap.get(it.get("a"))
                    if a:
                        for nm in a["exam_tags"]:
                            bytag[(name, nm)] += 1
        print(f"\n题库 {sum(per.values())} 套：" + "  ".join(f"{k} {v}" for k, v in per.items()))
        print("  每题套对应的文章难度标签：")
        for (st, tg), c in sorted(bytag.items()):
            print(f"    {st:5s} 的文章标了「{tg}」{c} 套")

    if dry:
        print("\n--dry-run，不写入")
        return 0
    json.dump(ix, open(idx_p, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(f"\n已写回 {idx_p}（{os.path.getsize(idx_p)/1024:.0f} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
