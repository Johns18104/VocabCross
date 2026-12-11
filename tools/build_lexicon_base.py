#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 lexicon.json 补一份「通用基础词」表。

为什么需要：考试词表只收「该考试大纲新增的词」，the / apple 这种基础词
不在任何考试 tag 里。算超纲率时如果不单独认出基础词，就会把它们当生词，
最后所有文章都被判成「读不了」。

取两处并集：
  1) ECDICT 里带 zk（中考）或 gk（高考）标签的词 —— 3726 个，正好是
     「高中毕业词汇量」，也是国内用户的实际基础；
  2) 一小份功能词（be 的各种变形、冠词），ECDICT 的 tag 漏了它们。

    python tools/build_lexicon_base.py            # 写入 lexicon.json
    python tools/build_lexicon_base.py --dry-run  # 只看会加多少词
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LEX = os.path.join(ROOT, "lexicon.json")
DICT = os.path.join(ROOT, "web", "data", "dict.json")
BASE_TAGS = {"zk", "gk"}
# ECDICT 里 is / was / been 这些根本不收词条，只能自己补
STOP = """
a an the is am are was were be been being do does did done have has had having
i you he she it we they me him her us them my your his its our their
of to in on at by for with from as and or but if so than that this these those
not no nor can could will would shall should may might must
""".split()


def main():
    dry = "--dry-run" in sys.argv
    if not os.path.isfile(DICT):
        print(f"找不到词典：{DICT}", file=sys.stderr)
        return 1
    d = json.load(open(DICT, encoding="utf-8"))
    base = set(STOP)
    for w, v in d.items():
        if not isinstance(v, list) or len(v) < 3:
            continue
        if set(str(v[2]).split()) & BASE_TAGS:
            base.add(w)
    base = sorted(base)
    print(f"基础词 {len(base)} 个（中高考词表 + 功能词）")
    if dry:
        return 0

    lex = json.load(open(LEX, encoding="utf-8"))
    lex["base"] = base
    lex["note"] = (lex.get("note", "").split("; base")[0]
                   + "; base=通用基础词（ECDICT 的 zk/gk 标签词 + 功能词，算超纲率时视作已知）")
    with open(LEX, "w", encoding="utf-8") as f:
        json.dump(lex, f, ensure_ascii=False, separators=(",", ":"))
    print(f"已写入 {LEX}（{os.path.getsize(LEX) / 1024:.0f} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
