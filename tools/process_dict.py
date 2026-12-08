#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ECDICT -> 前端词典；并重算文章难度（考试词表覆盖率）"""
import csv, json, re, sys, os

SRC = "/tmp/dict/ecdict.csv"
OUT_DICT = "/Users/jiaosen/WorkBuddy/2026-12-08-16-26-38/vocabcross/web/data/dict.json"
OUT_ART = "/Users/jiaosen/WorkBuddy/2026-12-08-16-26-38/vocabcross/web/data/articles.json"

KEEP_TAGS = ("zk", "gk", "cet4", "cet6", "ky", "ielts", "toefl", "gre")
d = {}
exam = {"cet4": set(), "cet6": set(), "ky": set(), "ielts": set()}

with open(SRC, encoding="utf-8", errors="ignore", newline="") as f:
    r = csv.DictReader(f)
    for row in r:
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
        is_exam = bool(tags & set(KEEP_TAGS))
        if not is_exam and frq == 0:
            continue
        trans = re.sub(r"\\n", " ", trans)
        trans = re.sub(r"\s+", " ", trans)[:150]
        phon = (row.get("phonetic") or "").strip()[:40]
        lw = w.lower()
        if lw not in d:
            d[lw] = [phon, trans, " ".join(sorted(tags)), frq]
        for t in ("cet4", "cet6", "ky", "ielts"):
            if t in tags:
                exam[t].add(lw)

print("dict entries:", len(d))
json.dump(d, open(OUT_DICT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print("dict size MB:", round(os.path.getsize(OUT_DICT) / 1048576, 2))
for k, v in exam.items():
    print(k, len(v))

SUF = [("ies", "y"), ("ves", "f"), ("es", ""), ("s", ""), ("ed", ""), ("ed", "e"), ("ing", ""),
       ("ing", "e"), ("ly", ""), ("er", ""), ("est", ""), ("er", "e"), ("iest", "y"), ("ier", "y")]

def lemma(w):
    w = w.lower()
    if w in d:
        return w
    for a, b in SUF:
        if w.endswith(a) and len(w) - len(a) >= 3:
            c = w[: len(w) - len(a)] + b
            if c in d:
                return c
            if len(c) > 3 and c[-1] == c[-2]:
                if c[:-1] in d:
                    return c[:-1]
    return None

def tokens(text):
    return [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z'\-]*", text)]

arts = json.load(open(OUT_ART, encoding="utf-8"))
for a in arts["articles"]:
    toks = tokens(" ".join(a["body"]))
    n = len(toks) or 1
    hit = miss = 0
    c6 = il = 0
    for t in toks:
        l = lemma(t)
        if l:
            hit += 1
            tg = d[l][2]
            if "cet6" in tg:
                c6 += 1
            if "ielts" in tg:
                il += 1
        else:
            miss += 1
    cov = hit / n
    a["coverage"] = round(cov, 3)
    a["cet6_ratio"] = round(c6 / n, 3)
    a["ielts_ratio"] = round(il / n, 3)
    if cov >= 0.930:
        a["cefr"] = "B1"
    elif cov >= 0.885:
        a["cefr"] = "B2"
    else:
        a["cefr"] = "C1"
    a["exam_tags"] = [x for x, ok in (("六级", c6 / n > 0.055), ("雅思", il / n > 0.05)) if ok]

json.dump(arts, open(OUT_ART, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
from collections import Counter
print("cefr:", Counter(a["cefr"] for a in arts["articles"]))
print("cov range:", min(a["coverage"] for a in arts["articles"]), max(a["coverage"] for a in arts["articles"]))
print("size KB:", round(os.path.getsize(OUT_ART) / 1024))
