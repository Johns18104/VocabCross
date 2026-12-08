#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, re, time, urllib.request, hashlib, sys
from bs4 import BeautifulSoup
sys.path.insert(0, "/Users/jiaosen/WorkBuddy/2026-12-08-16-26-38/vocabcross/web/build")
from fetch_articles import get, extract_paras, wc, readability, cefr_of, trim_paras, hid, PROXY

SM = "/tmp/owid_sm.xml"
xml = open(SM, encoding="utf-8").read()
urls = re.findall(r"<loc>(https://ourworldindata\.org/[^<]+)</loc>", xml)
slugs = []
for u in urls:
    path = u.replace("https://ourworldindata.org/", "").strip("/")
    if "/" in path or not path:
        continue
    if path.count("-") < 3:
        continue
    slugs.append((path, u))
print("candidate slugs:", len(slugs))

TOPIC = {
    "科技": ["artificial-intelligence", "ai-", "-ai", "digital", "internet", "technology", "smartphone", "robot", "data-cent", "semiconductor", "social-media"],
    "经济": ["economic", "gdp", "income", "poverty", "inequality", "trade", "tax", "wage", "growth", "food-price", "cost-of", "aid", "finance"],
    "社会": ["education", "school", "women", "gender", "child", "migration", "urban", "population", "democracy", "crime", "trust", "happiness", "wellbeing"],
    "环境": ["climate", "carbon", "energy", "emission", "biodiversity", "wildlife", "forest", "ocean", "plastic", "renewable", "air-pollution", "water", "agricultur"],
    "健康": ["health", "disease", "malaria", "cancer", "mental", "vaccine", "smok", "obesity", "mortality", "life-expectancy", "covid", "hunger", "nutrition"],
}
want = {k: [] for k in TOPIC}
for path, u in slugs:
    for k, kws in TOPIC.items():
        if any(w in path for w in kws):
            if len(want[k]) < 7 and u not in want[k]:
                want[k].append(u)
            break
for k, v in want.items():
    print(k, len(v), v[:2])
