#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取开放授权外刊文章，抽取正文，输出 articles.json"""
import json, re, sys, time, urllib.request, hashlib
from bs4 import BeautifulSoup

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"
PROXY = "http://127.0.0.1:64588"

def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({"http": PROXY, "https": PROXY}))
    with op.open(req, timeout=timeout) as r:
        raw = r.read()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1", "ignore")

def extract_paras(html):
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "nav", "header", "footer", "aside", "form", "iframe", "noscript", "svg"]):
        t.decompose()
    container = soup.find("article") or soup.find("main") or soup.body
    if container is None:
        return []
    out, seen = [], set()
    for p in container.find_all("p"):
        txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
        if len(txt) < 60:
            continue
        if txt in seen:
            continue
        seen.add(txt)
        out.append(txt)
    return out

def wc(text):
    return len(re.findall(r"[A-Za-z][A-Za-z'’\-]*", text))

def syllables(word):
    w = word.lower()
    w = re.sub(r"[^a-z]", "", w)
    if not w:
        return 0
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups)
    if w.endswith("e") and n > 1 and not w.endswith(("le", "ee")):
        n -= 1
    return max(1, n)

def readability(text):
    words = re.findall(r"[A-Za-z][A-Za-z'’\-]*", text)
    if not words:
        return 0, 0
    sents = max(1, len(re.findall(r"[.!?]+", text)))
    syl = sum(syllables(w) for w in words)
    W, S = len(words), sents
    fkgl = 0.39 * (W / S) + 11.8 * (syl / W) - 15.59
    fre = 206.835 - 1.015 * (W / S) - 84.6 * (syl / W)
    return round(fkgl, 1), round(fre, 1)

def cefr_of(fkgl):
    if fkgl <= 7.0:
        return "B1"
    if fkgl <= 10.5:
        return "B2"
    return "C1"

TOPIC_WORDS = {
    "科技": ["technology", "digital", "algorithm", "artificial intelligence", "ai ", "robot", "software", "internet", "data", "computer", "satellite", "spacecraft", "innovation"],
    "科学": ["research", "study", "scientist", "experiment", "species", "physics", "chemistry", "biology", "discovery", "energy", "neuron", "gene"],
    "社会": ["society", "people", "community", "education", "school", "women", "children", "inequality", "policy", "government", "city", "migration"],
    "经济": ["economy", "economic", "market", "trade", "income", "gdp", "business", "company", "cost", "price", "growth", "investment"],
    "环境": ["climate", "carbon", "emissions", "environment", "biodiversity", "forest", "ocean", "warming", "pollution", "renewable"],
    "健康": ["health", "disease", "medical", "patients", "vaccine", "cancer", "mental", "hospital", "mortality", "nutrition"],
    "人文": ["history", "culture", "art", "literature", "language", "religion", "philosophy", "music", "writer"],
}

def topic_of(text):
    low = text.lower()
    scores = {k: sum(low.count(w) for w in v) for k, v in TOPIC_WORDS.items()}
    return max(scores, key=scores.get) if max(scores.values()) > 0 else "社会"

def trim_paras(paras, target=920):
    out, total = [], 0
    for p in paras:
        n = wc(p)
        if total + n > target and total > 600:
            break
        out.append(p)
        total += n
    return out, total

def make(aid, src, title, url, authors, published, paras, license_name, license_url, excerpt_target=None):
    body = paras
    is_excerpt = False
    if excerpt_target:
        body, n = trim_paras(paras, excerpt_target)
        is_excerpt = len(body) < len(paras)
    text = " ".join(body)
    count = wc(text)
    if count < 250:
        return None
    fkgl, fre = readability(text)
    return {
        "id": aid,
        "title": title.strip(),
        "source": src["name"],
        "source_url": src["url"],
        "url": url,
        "authors": authors,
        "published": published,
        "license": license_name,
        "license_url": license_url,
        "topic": topic_of(text),
        "cefr": cefr_of(fkgl),
        "fkgl": fkgl,
        "fre": fre,
        "words": count,
        "excerpt": is_excerpt,
        "body": body,
    }

def hid(s):
    return hashlib.md5(s.encode()).hexdigest()[:10]

OWID = {"name": "Our World in Data", "url": "https://ourworldindata.org"}
NASA = {"name": "NASA Science", "url": "https://science.nasa.gov"}

def fetch_owid():
    xml = get("https://ourworldindata.org/atom.xml")
    entries = re.findall(r"<entry>(.*?)</entry>", xml, re.S)
    out = []
    for e in entries:
        title = re.search(r"<title><!\[CDATA\[(.*?)\]\]></title>", e, re.S)
        link = re.search(r'<link rel="alternate" href="(.*?)"', e)
        pub = re.search(r"<published>(.*?)</published>", e)
        authors = re.findall(r"<author><name>(.*?)</name></author>", e)
        if not (title and link):
            continue
        url = link.group(1)
        try:
            html = get(url)
            paras = extract_paras(html)
            a = make(hid(url), OWID, title.group(1), url, authors,
                     (pub.group(1) if pub else "")[:10], paras,
                     "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/",
                     excerpt_target=900)
            if a:
                out.append(a)
                print("  OWID ok:", a["title"][:60], a["words"], a["cefr"], a["topic"], flush=True)
        except Exception as ex:
            print("  OWID fail:", url[:70], ex, flush=True)
        time.sleep(0.6)
    return out

def fetch_nasa():
    xml = get("https://www.nasa.gov/feed/")
    items = re.findall(r"<item>(.*?)</item>", xml, re.S)
    out = []
    for it in items:
        t = re.search(r"<title>(.*?)</title>", it, re.S)
        l = re.search(r"<link>(.*?)</link>", it, re.S)
        d = re.search(r"<pubDate>(.*?)</pubDate>", it, re.S)
        if not (t and l):
            continue
        url = l.group(1).strip()
        if "apod" in url.lower():
            continue
        title = re.sub(r"<!\[CDATA\[|\]\]>", "", t.group(1)).strip()
        try:
            html = get(url)
            paras = extract_paras(html)
            a = make(hid(url), NASA, title, url, ["NASA"], "",
                     paras, "Public domain (U.S. Government work)", "https://www.nasa.gov/nasa-brand-center/images-and-media/")
            if a:
                out.append(a)
                print("  NASA ok:", a["title"][:60], a["words"], a["cefr"], a["topic"], flush=True)
        except Exception as ex:
            print("  NASA fail:", url[:70], ex, flush=True)
        time.sleep(0.6)
    return out

def fetch_links(sources):
    """B 档：只存标题 + 摘要 + 链接，不存正文"""
    out = []
    for s in sources:
        try:
            xml = get(s["feed"])
        except Exception as ex:
            print("  link fail:", s["name"], ex, flush=True)
            continue
        items = re.findall(r"<item>(.*?)</item>", xml, re.S) or re.findall(r"<entry>(.*?)</entry>", xml, re.S)
        n = 0
        for it in items:
            t = re.search(r"<title[^>]*>(.*?)</title>", it, re.S)
            l = re.search(r'<link[^>]*href="(.*?)"', it) or re.search(r"<link>(.*?)</link>", it, re.S)
            d = re.search(r"<description>(.*?)</description>", it, re.S) or re.search(r"<summary[^>]*>(.*?)</summary>", it, re.S)
            if not (t and l):
                continue
            title = re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", "", t.group(1)).strip()
            desc = ""
            if d:
                desc = re.sub(r"<[^>]+>", "", d.group(1))
                desc = re.sub(r"\s+", " ", desc.replace("<![CDATA[", "").replace("]]>", "")).strip()[:260]
            url = l.group(1).strip()
            if not url.startswith("http") or len(title) < 12:
                continue
            topic = topic_of(title + " " + desc)
            out.append({"id": hid(url), "title": title, "source": s["name"], "url": url,
                        "summary": desc, "topic": topic, "tier": "link"})
            n += 1
            if n >= s.get("limit", 4):
                break
        print("  links:", s["name"], n, flush=True)
    return out

def main():
    arts = []
    print("OWID...", flush=True)
    arts += fetch_owid()
    print("NASA...", flush=True)
    arts += fetch_nasa()
    # 去重
    seen, uniq = set(), []
    for a in arts:
        k = a["title"].lower()[:60]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(a)
    print("A档文章:", len(uniq), flush=True)

    link_sources = [
        {"name": "Aeon", "feed": "https://aeon.co/feed.rss", "limit": 4},
        {"name": "Nautilus", "feed": "https://nautil.us/feed/", "limit": 3},
        {"name": "Quanta Magazine", "feed": "https://www.quantamagazine.org/feed/", "limit": 3},
        {"name": "The Economist", "feed": "https://www.economist.com/finance-and-economics/rss.xml", "limit": 3},
    ]
    links = fetch_links(link_sources)
    print("B档外链:", len(links), flush=True)

    payload = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "articles": uniq, "links": links}
    out = "/Users/jiaosen/WorkBuddy/2026-12-08-16-26-38/vocabcross/web/data/articles.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    print("written", out, flush=True)

if __name__ == "__main__":
    main()
