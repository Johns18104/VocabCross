#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import json, re, time, sys
sys.path.insert(0, "/Users/jiaosen/WorkBuddy/2026-12-08-16-26-38/vocabcross/web/build")
from fetch_articles import get, extract_paras, wc, readability, cefr_of, trim_paras, hid

DATA = "/Users/jiaosen/WorkBuddy/2026-12-08-16-26-38/vocabcross/web/data/articles.json"
d = json.load(open(DATA, encoding="utf-8"))
have = {a["url"] for a in d["articles"]}

TOPIC = {
    "科技": ["artificial-intelligence", "ai-", "-ai", "digital", "internet", "technology", "smartphone", "robot", "data-cent", "semiconductor", "social-media"],
    "经济": ["economic", "gdp", "income", "poverty", "inequality", "trade", "tax", "wage", "growth", "food-price", "cost-of", "aid", "finance"],
    "社会": ["education", "school", "women", "gender", "child", "migration", "urban", "population", "democracy", "crime", "trust", "happiness", "wellbeing"],
    "环境": ["climate", "carbon", "energy", "emission", "biodiversity", "wildlife", "forest", "ocean", "plastic", "renewable", "air-pollution", "water", "agricultur"],
    "健康": ["health", "disease", "malaria", "cancer", "mental", "vaccine", "smok", "obesity", "mortality", "life-expectancy", "covid", "hunger", "nutrition"],
}

xml = open("/tmp/owid_sm.xml", encoding="utf-8").read()
urls = re.findall(r"<loc>(https://ourworldindata\.org/[^<]+)</loc>", xml)
buckets = {}
for u in urls:
    path = u.replace("https://ourworldindata.org/", "").strip("/")
    if "/" in path or path.count("-") < 3:
        continue
    if re.search(r"hiring|vacanc|we-are|job-", path):
        continue
    for k, kws in TOPIC.items():
        if any(w in path for w in kws):
            buckets.setdefault(k, [])
            if u not in buckets[k] and len(buckets[k]) < 6:
                buckets[k].append(u)
            break

BAD_TITLE = re.compile(r"hiring|vacanc|recruit|newsletter|subscribe|we.published|new topic page", re.I)
added = 0
for topic, list_ in buckets.items():
    for url in list_:
        if url in have:
            continue
        try:
            html = get(url)
            paras = extract_paras(html)
            body, n = trim_paras(paras, 900)
            text = " ".join(body)
            if wc(text) < 420:
                print("skip short", url[-50:], wc(text), flush=True)
                continue
            soup = __import__("bs4").BeautifulSoup(html, "lxml")
            t = soup.find("h1") or soup.find("title")
            title = re.sub(r"\s+", " ", t.get_text(" ", strip=True)) if t else url.rsplit("/", 1)[-1]
            if BAD_TITLE.search(title):
                print("skip bad", title[:40], flush=True)
                continue
            date = ""
            m = re.search(r'"(?:datePublished|dateModified)"\s*:\s*"(\d{4}-\d{2}-\d{2})', html)
            if m:
                date = m.group(1)
            authors = []
            for mm in re.finditer(r'"(?:name)"\s*:\s*"([A-Z][a-zA-Z\.\-]+ [A-Z][a-zA-Z\.\-]+)"', html):
                if mm.group(1) not in authors:
                    authors.append(mm.group(1))
                if len(authors) >= 3:
                    break
            fkgl, fre = readability(text)
            a = {
                "id": hid(url), "title": title, "source": "Our World in Data",
                "source_url": "https://ourworldindata.org", "url": url,
                "authors": authors, "published": date,
                "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
                "topic": topic, "cefr": cefr_of(fkgl), "fkgl": fkgl, "fre": fre,
                "words": wc(text), "excerpt": len(body) < len(paras), "body": body,
            }
            d["articles"].append(a)
            added += 1
            print(f"ok [{topic}] {title[:50]} {a['words']}w {a['cefr']}", flush=True)
        except Exception as ex:
            print("fail", url[-45:], repr(ex)[:80], flush=True)
        time.sleep(0.5)

json.dump(d, open(DATA, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
from collections import Counter
print("added", added, "total", len(d["articles"]))
print(Counter(a["topic"] for a in d["articles"]))
print(Counter(a["cefr"] for a in d["articles"]))
