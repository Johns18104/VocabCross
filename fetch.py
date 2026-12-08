#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
外刊抓取：从开放授权稿源抓取全文，输出 data/articles.json

设计约束：
1. 只抓可合法转载的源（CC 授权或公共领域），每篇保留作者、出处、许可证、原文链接
2. CC BY-ND 的源（The Conversation）正文一字不改，也不做节选
3. 其它 CC BY 源可节选，节选标记 excerpt=true
4. B 档付费刊只存标题 + 短导语 + 外链，不存正文
"""
import json
import hashlib
import os
import re
import sys
import time

import requests
import trafilatura
from bs4 import BeautifulSoup

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
INDEX = os.path.join(DATA_DIR, "index.json")
SHARD_DIR = os.path.join(DATA_DIR, "s")
SHARD_BYTES = 350 * 1024      # 单片正文体积上限，留足余量在 GitHub 1MB 限制内
META_KEYS = ("id", "title", "source", "source_url", "url", "authors", "published",
             "license", "license_url", "topic", "cefr", "fkgl", "fre", "words",
             "excerpt", "coverage", "cet6_ratio", "ielts_ratio", "exam_tags")
LEX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lexicon.json")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

MAX_ARTICLES = int(os.environ.get("MAX_ARTICLES", "1200"))  # 库容量硬上限（索引须 <1MB）
KEEP_DAYS = int(os.environ.get("KEEP_DAYS", "60"))          # 滚动保留天数
MAX_NEW_PER_RUN = int(os.environ.get("MAX_NEW_PER_RUN", "15"))  # 单次最多新增篇数
EXCERPT_TARGET = 1100       # 可节选源的目标词数上限

SOURCES = {
    "tc": {
        "name": "The Conversation",
        "site": "https://theconversation.com",
        "license": "CC BY-ND 4.0",
        "license_url": "https://creativecommons.org/licenses/by-nd/4.0/",
        "no_excerpt": True,
        "feeds": [
            "https://theconversation.com/us/articles.atom",
            "https://theconversation.com/us/technology/articles.atom",
            "https://theconversation.com/us/environment/articles.atom",
            "https://theconversation.com/us/health/articles.atom",
            "https://theconversation.com/us/business/articles.atom",
            "https://theconversation.com/us/education/articles.atom",
            "https://theconversation.com/us/science/articles.atom",
            "https://theconversation.com/us/politics-society/articles.atom",
        ],
    },
    "voa": {
        "name": "VOA Learning English",
        "site": "https://learningenglish.voanews.com",
        "license": "Public domain (U.S. Government work)",
        "license_url": "https://www.voanews.com/p/5996.html",
        "no_excerpt": True,
        "feeds": [
            "https://learningenglish.voanews.com/api/zmgqoe$mopqtm",
            "https://learningenglish.voanews.com/api/zkpqoe$mop",
        ],
    },
    "gv": {
        "name": "Global Voices",
        "site": "https://globalvoices.org",
        "license": "CC BY 3.0",
        "license_url": "https://creativecommons.org/licenses/by/3.0/",
        "feeds": ["https://globalvoices.org/feed/"],
    },
    "owid": {
        "name": "Our World in Data",
        "site": "https://ourworldindata.org",
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "feeds": ["https://ourworldindata.org/atom.xml"],
    },
    "nasa": {
        "name": "NASA Science",
        "site": "https://science.nasa.gov",
        "license": "Public domain (U.S. Government work)",
        "license_url": "https://www.nasa.gov/nasa-brand-center/images-and-media/",
        "feeds": ["https://www.nasa.gov/feed/"],
    },
}

LINK_SOURCES = [
    {"name": "Aeon", "feed": "https://aeon.co/feed.rss", "limit": 3},
    {"name": "Nautilus", "feed": "https://nautil.us/feed/", "limit": 3},
    {"name": "Quanta Magazine", "feed": "https://www.quantamagazine.org/feed/", "limit": 3},
    {"name": "The Economist", "feed": "https://www.economist.com/finance-and-economics/rss.xml", "limit": 3},
]

TOPIC_WORDS = {
    "科技": ["technology", "digital", "algorithm", "artificial intelligence", " ai ", "robot",
             "software", "internet", "data", "computer", "semiconductor", "chip", "social media"],
    "科学": ["research", "study", "scientist", "experiment", "species", "physics", "chemistry",
             "biology", "discovery", "telescope", "galaxy", "planet", "neuron", "gene", "quantum"],
    "社会": ["society", "community", "education", "school", "women", "children", "inequality",
             "policy", "government", "city", "migration", "democracy", "crime", "housing"],
    "经济": ["economy", "economic", "market", "trade", "income", " gdp ", "business", "company",
             "cost", "price", "growth", "investment", "tax", "wage", "poverty"],
    "环境": ["climate", "carbon", "emissions", "environment", "biodiversity", "forest", "ocean",
             "warming", "pollution", "renewable", "energy", "wildlife"],
    "健康": ["health", "disease", "medical", "patient", "vaccine", "cancer", "mental", "hospital",
             "mortality", "nutrition", "virus", "obesity"],
    "人文": ["history", "culture", "art", "literature", "language", "religion", "philosophy",
             "music", "writer", "film", "book"],
}

BAD_TITLE = re.compile(
    r"hiring|vacanc|recruit|newsletter|subscribe|sign up|donat|become a member|"
    r"we.re looking|job opening|podcast:|video:|quiz|weekly roundup|letters to the editor",
    re.I)

# 政治敏感题材：用户明确要求不选。标题命中即丢弃，正文按密度判断
POLITICS = re.compile(
    r"\b(trump|biden|harris|obama|republican|democrat|senate|congress|election|"
    r"impeach|partisan|kremlin|putin|zelensk|netanyahu|parliament|referendum|"
    r"brexit|coup|sanctions|military strike|white house|gop|labour party|"
    r"conservative party|prime minister|president\'?s party)\b", re.I)
POLITICS_DENSITY = 0.004   # 每千词出现 4 次以上视为政治稿


def is_political(title, text):
    if POLITICS.search(title):
        return True
    n = wc(text) or 1
    return len(POLITICS.findall(text)) / n > POLITICS_DENSITY


# 敏感题材：不做开关，一律不入库。宁可少几篇，也不要阅读时被这些话题打断。
SENSITIVE = re.compile(
    r"\b(lgbt\w*|gay|lesbian|transgender|queer|intersex|same-sex|"
    r"abortion\w*|"
    r"mass shooting|school shooting|gun control|gun laws?|"
    r"racis\w+|racial slur|white suprem\w+|apartheid|ethnic cleansing|genocide|"
    r"rape|raped|rapist|sexual assault|sexual abuse|child abuse|"
    r"jihad\w*|islamist\w*|sectarian|blasphemy|sharia)\b",
    re.I)
SENSITIVE_HITS = 2          # 正文里命中 2 次以上即判定为敏感题材


def is_sensitive(title, text):
    if SENSITIVE.search(title):
        return True
    return len(SENSITIVE.findall(text)) >= SENSITIVE_HITS


def is_blocked(title, text):
    return is_political(title, text) or is_sensitive(title, text)


# 正文里混进来的版块残留
BOILER = re.compile(
    r"^(read more|related|also read|sign up|subscribe|share this|follow us|"
    r"this (article|story|post) (was|first) |image credits?|photo(graph)? (by|credit)|"
    r"disclosure|the views expressed|edited by|translated by|click here|"
    r"to view this video|please enable javascript|upgrading to a web browser|"
    r"to view all|watch (the|this|our) |learn more about (the|why))",
    re.I)


def clean_author(s):
    """The Conversation 的作者字段是「姓名, 职称, 单位」，只留姓名"""
    s = re.sub(r"\s+", " ", (s or "")).strip()
    if "," in s:
        s = s.split(",")[0]
    if len(s) > 45:
        s = s[:45].rsplit(" ", 1)[0]
    return s.strip()

SUF = [("ies", "y"), ("ves", "f"), ("es", ""), ("s", ""), ("ed", ""), ("ed", "e"),
       ("ing", ""), ("ing", "e"), ("ly", ""), ("er", ""), ("est", ""), ("er", "e"),
       ("iest", "y"), ("ier", "y")]


# ---------- 文本工具 ----------

def wc(text):
    return len(re.findall(r"[A-Za-z][A-Za-z'’\-]*", text))


def syllables(word):
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and n > 1 and not w.endswith(("le", "ee")):
        n -= 1
    return max(1, n)


def readability(text):
    words = re.findall(r"[A-Za-z][A-Za-z'’\-]*", text)
    if not words:
        return 0.0, 0.0
    sents = max(1, len(re.findall(r"[.!?]+", text)))
    syl = sum(syllables(w) for w in words)
    W, S = len(words), sents
    fkgl = 0.39 * (W / S) + 11.8 * (syl / W) - 15.59
    fre = 206.835 - 1.015 * (W / S) - 84.6 * (syl / W)
    return round(fkgl, 1), round(fre, 1)


def topic_of(text):
    low = " " + text.lower() + " "
    scores = {k: sum(low.count(w) for w in v) for k, v in TOPIC_WORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "社会"


def hid(s):
    return hashlib.md5(s.encode()).hexdigest()[:10]


def clean(s):
    s = re.sub(r"\s+([.,;:!?%)\]])", r"\1", s)
    s = re.sub(r"([(\[])\s+", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


# ---------- 难度：考试词表覆盖率 ----------

class Lexicon:
    def __init__(self, path):
        d = json.load(open(path, encoding="utf-8"))
        self.words = set(d["words"])
        self.tags = {k: v for k, v in d["tags"].items()}

    def lemma(self, w):
        w = w.lower()
        if w in self.words:
            return w
        for a, b in SUF:
            if w.endswith(a) and len(w) - len(a) >= 3:
                c = w[: len(w) - len(a)] + b
                if c in self.words:
                    return c
                if len(c) > 3 and c[-1] == c[-2] and c[:-1] in self.words:
                    return c[:-1]
        return None

    def score(self, text):
        toks = [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z'\-]*", text)]
        n = len(toks) or 1
        hit = c6 = il = 0
        for t in toks:
            l = self.lemma(t)
            if l:
                hit += 1
                m = self.tags.get(l, 0)
                if m & 2:
                    c6 += 1
                if m & 8:
                    il += 1
        cov = hit / n
        cefr = "B1" if cov >= 0.930 else ("B2" if cov >= 0.885 else "C1")
        tags = []
        if c6 / n > 0.055:
            tags.append("六级")
        if il / n > 0.05:
            tags.append("雅思")
        return {"coverage": round(cov, 3), "cet6_ratio": round(c6 / n, 3),
                "ielts_ratio": round(il / n, 3), "cefr": cefr, "exam_tags": tags}


# ---------- 抓取 ----------

def get(url, timeout=25):
    r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"},
                     timeout=timeout)
    r.raise_for_status()
    r.encoding = r.apparent_encoding or "utf-8"
    return r.text


def parse_feed(xml):
    """同时兼容 RSS 2.0 和 Atom"""
    soup = BeautifulSoup(xml, "xml")
    items = []
    for it in soup.find_all("item"):
        items.append({
            "title": (it.title.get_text() if it.title else "").strip(),
            "link": (it.find("link").get_text().strip() if it.find("link") else ""),
            "date": (it.pubDate.get_text()[:25] if it.pubDate else ""),
            "author": "",
            "summary": (it.description.get_text() if it.description else ""),
        })
    for e in soup.find_all("entry"):
        link = ""
        for l in e.find_all("link"):
            if l.get("rel") in (None, "alternate") and l.get("href"):
                link = l["href"]
                break
        author = ""
        a = e.find("author")
        if a and a.find("name"):
            author = a.find("name").get_text().strip()
        items.append({
            "title": (e.title.get_text() if e.title else "").strip(),
            "link": link,
            "date": (e.published.get_text()[:10] if e.published else
                     (e.updated.get_text()[:10] if e.updated else "")),
            "author": author,
            "summary": (e.summary.get_text() if e.summary else ""),
        })
    return items


def extract_body(html, url):
    """正文抽取：trafilatura 优先，退回 BeautifulSoup 段落抓取

    注意不要开 favor_precision —— 它会把行内超链接的文字整段丢掉，
    导致“has passed <a>a digital duty of care</a> bill that makes”
    变成“has passed makes”，句子直接读不通。
    """
    txt = None
    try:
        txt = trafilatura.extract(html, url=url, include_comments=False,
                                  include_tables=False)
    except Exception:
        txt = None
    if txt:
        paras = [clean(p) for p in txt.split("\n") if len(p.strip()) > 50]
    else:
        soup = BeautifulSoup(html, "lxml")
        for t in soup(["script", "style", "nav", "header", "footer", "aside",
                       "form", "iframe", "noscript", "svg", "figure"]):
            t.decompose()
        box = soup.find("article") or soup.find("main") or soup.body
        seen, paras = set(), []
        if box:
            for p in box.find_all("p"):
                s = clean(p.get_text(" ", strip=True))
                if len(s) >= 60 and s not in seen:
                    seen.add(s)
                    paras.append(s)
    return [p for p in paras if not BOILER.search(p)]


def meta_of(html):
    """从页面补作者与日期"""
    authors, date = [], ""
    m = re.search(r'"datePublished"\s*:\s*"(\d{4}-\d{2}-\d{2})', html)
    if m:
        date = m.group(1)
    for mm in re.finditer(r'"author"\s*:\s*\{[^}]*"name"\s*:\s*"([^"]{3,60})"', html):
        if mm.group(1) not in authors:
            authors.append(mm.group(1))
    if not authors:
        m = re.search(r'<meta[^>]+name="author"[^>]+content="([^"]{2,60})"', html)
        if m:
            authors = [m.group(1)]
    return authors[:3], date


def iso_date(raw):
    if not raw:
        return ""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if m:
        return m.group(0)
    for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S"):
        try:
            return time.strftime("%Y-%m-%d", time.strptime(raw[:25].strip(), fmt))
        except Exception:
            pass
    return ""


def trim(paras, target):
    out, total = [], 0
    for p in paras:
        n = wc(p)
        if total + n > target and total > 600:
            break
        out.append(p)
        total += n
    return out, total


def build(src, url, title, date, feed_author, body, lex):
    text = " ".join(body)
    count = wc(text)
    if count < 250:
        return None
    if is_blocked(title, text):
        print(f"    skip political: {title[:50]}", flush=True)
        return None
    fkgl, fre = readability(text)
    rec = {
        "id": hid(url),
        "title": title.strip(),
        "source": src["name"],
        "source_url": src["site"],
        "url": url,
        "authors": [clean_author(feed_author)] if feed_author else [],
        "published": date,
        "license": src["license"],
        "license_url": src["license_url"],
        "topic": topic_of(title + " " + text[:1200]),
        "cefr": "B2",
        "fkgl": fkgl,
        "fre": fre,
        "words": count,
        "excerpt": False,
        "body": body,
    }
    rec.update(lex.score(text))
    return rec


def crawl_source(key, src, have, lex, budget):
    added = []
    for feed in src["feeds"]:
        if budget <= 0:
            break
        try:
            items = parse_feed(get(feed))
        except Exception as ex:
            print(f"  [{key}] feed fail {feed[-40:]} {type(ex).__name__}", flush=True)
            continue
        print(f"  [{key}] {feed[-45:]} -> {len(items)} items", flush=True)
        for it in items:
            if budget <= 0:
                break
            url, title = it["link"], it["title"]
            if not url.startswith("http") or len(title) < 12 or url in have:
                continue
            if BAD_TITLE.search(title):
                continue
            try:
                html = get(url)
            except Exception as ex:
                print(f"    page fail {url[-40:]} {type(ex).__name__}", flush=True)
                continue
            paras = extract_body(html, url)
            if not paras:
                print(f"    no body {url[-40:]}", flush=True)
                continue
            authors, date = meta_of(html)
            if not it["author"] and authors:
                it["author"] = authors[0]
            if src.get("no_excerpt"):
                body = paras
            else:
                body, _ = trim(paras, EXCERPT_TARGET)
            rec = build(src, url, title, iso_date(it["date"]) or date,
                        it["author"], body, lex)
            if not rec:
                continue
            rec["excerpt"] = (not src.get("no_excerpt")) and len(body) < len(paras)
            have.add(url)
            added.append(rec)
            budget -= 1
            print(f"    ok [{rec['topic']}] {title[:44]} {rec['words']}w {rec['cefr']}",
                  flush=True)
            time.sleep(0.4)
    return added


def crawl_links():
    out = []
    for s in LINK_SOURCES:
        try:
            items = parse_feed(get(s["feed"]))
        except Exception as ex:
            print(f"  [link] {s['name']} fail {type(ex).__name__}", flush=True)
            continue
        n = 0
        for it in items:
            if n >= s.get("limit", 3):
                break
            if not it["link"].startswith("http") or len(it["title"]) < 12:
                continue
            desc = BeautifulSoup(it["summary"] or "", "lxml").get_text(" ", strip=True)
            desc = re.sub(r"\s+", " ", desc)[:150]
            out.append({"id": hid(it["link"]), "title": it["title"],
                        "source": s["name"], "url": it["link"],
                        "summary": desc, "topic": topic_of(it["title"] + " " + desc),
                        "tier": "link"})
            n += 1
        print(f"  [link] {s['name']} {n}", flush=True)
    return out


def load_library():
    """从 index.json + 分片重组出完整库（流水线的状态来源）"""
    if not os.path.exists(INDEX):
        return {"articles": [], "links": []}
    idx = json.load(open(INDEX, encoding="utf-8"))
    arts = []
    for sh in idx.get("shards", []):
        fp = os.path.join(DATA_DIR, sh["file"])
        if os.path.exists(fp):
            arts += json.load(open(fp, encoding="utf-8"))["articles"]
    return {"articles": arts, "links": idx.get("links", [])}


def emit(articles, links):
    """写出 index.json（元数据，约百 KB）+ data/s/N.json（正文分片，每片 <350KB）
    单文件压在 GitHub contents API 的 1MB 返回上限以内，前端按需只拉一片。"""
    os.makedirs(SHARD_DIR, exist_ok=True)
    for f in os.listdir(SHARD_DIR):
        if f.endswith(".json"):
            os.remove(os.path.join(SHARD_DIR, f))

    arts = sorted(articles, key=lambda a: a["id"])
    chunks, cur, size = [], [], 0
    for a in arts:
        n = len(json.dumps(a, ensure_ascii=False).encode())
        if cur and size + n > SHARD_BYTES:
            chunks.append(cur); cur, size = [], 0
        cur.append(a); size += n
    if cur:
        chunks.append(cur)

    shards = []
    for i, ch in enumerate(chunks):
        rel = f"s/{i}.json"
        with open(os.path.join(DATA_DIR, rel), "w", encoding="utf-8") as f:
            json.dump({"articles": ch}, f, ensure_ascii=False, separators=(",", ":"))
        shards.append({"file": rel, "count": len(ch), "ids": [a["id"] for a in ch]})

    meta = [{k: a.get(k) for k in META_KEYS if k in a} for a in arts]
    idx = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "count": len(arts), "shard_bytes": SHARD_BYTES,
           "shards": shards, "articles": meta, "links": links}
    with open(INDEX, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, separators=(",", ":"))
    return os.path.getsize(INDEX), sum(os.path.getsize(os.path.join(DATA_DIR, s["file"])) for s in shards)


def main():
    lex = Lexicon(LEX)
    old = load_library()

    # 老库也过一遍过滤、噪声清理和作者清洗，保证规则一改全库自洽
    kept, dropped = [], 0
    for a in old["articles"]:
        if is_blocked(a["title"], " ".join(a.get("body", []))):
            dropped += 1
            continue
        a["authors"] = [clean_author(x) for x in a.get("authors", []) if x][:3]
        body = [p for p in a.get("body", []) if not BOILER.match(p.strip())
                and not ("@" in p and len(p.split()) < 25)]
        if len(body) != len(a.get("body", [])):
            a["body"] = body
            a["words"] = wc(" ".join(body))
        kept.append(a)
    old["articles"] = kept
    if dropped:
        print(f"purged {dropped} political articles from existing library", flush=True)

    have = {a["url"] for a in old["articles"]}
    print(f"existing {len(old['articles'])} articles", flush=True)

    new = []
    budget = MAX_NEW_PER_RUN
    for key, src in SOURCES.items():
        print(f"crawl {src['name']}", flush=True)
        new += crawl_source(key, src, have, lex, budget)
        budget = max(0, MAX_NEW_PER_RUN - len(new))

    # 新文章在前，同源同题去重（标题前 60 字符）
    seen, merged = set(), []
    for a in new + old["articles"]:
        k = re.sub(r"\W+", "", a["title"].lower())[:60]
        if k in seen:
            continue
        seen.add(k)
        merged.append(a)
    merged.sort(key=lambda a: (a.get("published") or "", a.get("source", "")), reverse=True)
    merged = merged[:MAX_ARTICLES]

    # 滚动保留：丢掉 KEEP_DAYS 天前的文章（索引必须压在 1MB 以内）
    if KEEP_DAYS > 0:
        cutoff = time.strftime("%Y-%m-%d", time.gmtime(time.time() - KEEP_DAYS * 86400))
        before = len(merged)
        merged = [a for a in merged if not a.get("published") or a["published"][:10] >= cutoff]
        if before != len(merged):
            print(f"retention: dropped {before - len(merged)} older than {cutoff}", flush=True)

    links = crawl_links()
    idx_kb, shard_kb = emit(merged, links)

    from collections import Counter
    print(f"\nnew {len(new)} | total {len(merged)} | links {len(links)}")
    print("sources:", dict(Counter(a["source"] for a in merged)))
    print("topics:", dict(Counter(a["topic"] for a in merged)))
    print("cefr:", dict(Counter(a["cefr"] for a in merged)))
    print(f"index {round(idx_kb/1024)}KB | shards {round(shard_kb/1024)}KB")


if __name__ == "__main__":
    sys.exit(main())
