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
import shutil
import sys
import time

import requests
import trafilatura
from bs4 import BeautifulSoup

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
INDEX = os.path.join(DATA_DIR, "index.json")
SHARD_DIR = os.path.join(DATA_DIR, "s")
# 单片正文体积上限。这个数直接决定「打开一篇文章等多久」：
# 前端按分片整包下载，境内到 api.github.com 实测只有 20–40KB/s，
# 350KB 一片要等十几秒。压到 96KB 后同样带宽下约 3 秒，走 CDN 不到 1 秒。
SHARD_BYTES = 96 * 1024
META_KEYS = ("id", "title", "source", "source_url", "url", "authors", "published",
             "license", "license_url", "topic", "cefr", "fkgl", "fre", "words",
             "excerpt", "coverage", "cet6_ratio", "ielts_ratio", "exam_out", "exam_tags")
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
            # 12/12 起 us/science 与 us/politics-society 两个栏目路径改成 404（栏目下线/改名），
            # 从 runner 实测：us/politics 通（25 条），us/science 没有替代路径，
            # 科学稿改由全网 feed 兜（50 条，含各栏目）。
            "https://theconversation.com/us/politics/articles.atom",
            "https://theconversation.com/articles.atom",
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

# 政治/敏感题材的判定统一放在 filters.py：抓取和清理旧库共用一份规则
from filters import is_blocked, is_political, is_sensitive, block_reason  # noqa: E402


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

# 派生后缀：demonstration 和 demonstrate 词干都是 demonstr，靠这个才能对上，
# 否则 -tion / -ment 系的学术词全被算成超纲词，超纲率会虚高一大截。
DERIV = ("ational", "ation", "ition", "ction", "sion", "tion", "ment", "ness", "ity",
         "ance", "ence", "able", "ible", "ally", "ial", "ical", "al", "ic", "ous",
         "ive", "ate", "ise", "ize", "ful", "less", "ism", "ist", "ly")

# 不规则动词 / 名词复数，后缀规则处理不了，只能列表
IRREG = {
    "said": "say", "been": "be", "was": "be", "were": "be", "has": "have", "had": "have",
    "made": "make", "took": "take", "taken": "take", "went": "go", "gone": "go",
    "came": "come", "saw": "see", "seen": "see", "gave": "give", "given": "give",
    "found": "find", "thought": "think", "told": "tell", "became": "become",
    "left": "leave", "felt": "feel", "brought": "bring", "began": "begin",
    "begun": "begin", "kept": "keep", "held": "hold", "wrote": "write",
    "written": "write", "stood": "stand", "heard": "hear", "meant": "mean",
    "met": "meet", "ran": "run", "paid": "pay", "sat": "sit", "spoke": "speak",
    "spoken": "speak", "led": "lead", "grew": "grow", "grown": "grow",
    "lost": "lose", "fell": "fall", "fallen": "fall", "sent": "send",
    "built": "build", "understood": "understand", "drew": "draw", "drawn": "draw",
    "broke": "break", "broken": "break", "spent": "spend", "rose": "rise",
    "risen": "rise", "drove": "drive", "driven": "drive", "bought": "buy",
    "wore": "wear", "worn": "wear", "chose": "choose", "chosen": "choose",
    "ate": "eat", "eaten": "eat", "drank": "drink", "drunk": "drink",
    "sang": "sing", "sung": "sing", "threw": "throw", "thrown": "throw",
    "caught": "catch", "taught": "teach", "fought": "fight", "sought": "seek",
    "slept": "sleep", "dealt": "deal", "dug": "dig", "hung": "hang",
    "struck": "strike", "children": "child", "people": "person", "men": "man",
    "women": "woman", "mice": "mouse", "feet": "foot", "teeth": "tooth",
}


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

# 各考试「大纲外词汇」的容忍上限（超纲率）。
# 口径：一个词既不在通用高频 3000 词里，也不在该考试及其以下级别的词表里，就算超纲。
# 阈值按「读 100 词碰到几个生词」的经验值定：四级 6、六级 9、考研 11、雅思/托福 12。
# 定得偏宽松，因为外刊里专有名词多，卡太严会把整库判成谁都读不了。
EXAM_OUT = (("cet4", 1, 0.060, "四级"), ("cet6", 3, 0.090, "六级"),
            ("ky", 7, 0.110, "考研"), ("ielts", 11, 0.120, "雅思"),
            ("toefl", 19, 0.120, "托福"))


def _stems(w):
    """一个词可能的所有词干，用来把派生词和原词对上。

    demonstration 的 -ation、demonstrate 的 -ate 都要能剥到 demonstr。
    """
    out = {w}
    core = w[:-1] if w.endswith("e") and len(w) > 4 else w
    out.add(core)
    for b in (w, core):
        for suf in DERIV:
            if b.endswith(suf) and len(b) - len(suf) >= 4:
                out.add(b[: -len(suf)])
    return out


class Lexicon:
    def __init__(self, path):
        d = json.load(open(path, encoding="utf-8"))
        self.words = set(d["words"])
        self.tags = {k: v for k, v in d["tags"].items()}
        # 通用基础词（中考 + 高考大纲词 + 功能词），有它才能把 the / apple 这种
        # 基础词和四级大纲里的新增词分开，否则「超纲率」会算得离谱。
        self.base = set(d.get("base") or ())
        # 词干 -> 该词干下所有词的 tag 并集 / 是否有基础词
        self.stem_mask, self.stem_base = {}, set()
        for w, m in self.tags.items():
            for s in _stems(w):
                self.stem_mask[s] = self.stem_mask.get(s, 0) | m
        for w in self.base:
            self.stem_base.update(_stems(w))
        for s in self.stem_base:      # 基础词也算「已知」，给它补上 tag 位 0 的占位
            self.stem_mask.setdefault(s, 0)

    def forms(self, w):
        """一个词可能对应的所有词典原形（含自身、去所有格、不规则、后缀还原）。

        ECDICT 把 scientists 单列了一条、只标了 ielts，而 scientist 才是
        标全的那条。只认第一个原形会漏，所以这里全收进来取并集。
        """
        out = {w}
        if w.endswith("'s") and len(w) > 3:
            out.add(w[:-2])
        if w in IRREG:
            out.add(IRREG[w])
        for a, b in SUF:
            if w.endswith(a) and len(w) - len(a) >= 3:
                c = w[: len(w) - len(a)] + b
                out.add(c)
                if len(c) > 3 and c[-1] == c[-2]:
                    out.add(c[:-1])
        return out

    def lemma(self, w):
        w = w.lower().replace("\u2019", "'")
        for c in self.forms(w):
            if c in self.words:
                return c
        return None

    def analyse(self, w):
        """返回 (tag 位掩码, 是否基础词)"""
        w = w.lower().replace("\u2019", "'")
        mask, is_base = 0, False
        for c in self.forms(w):
            mask |= self.tags.get(c, 0)
            if c in self.base:
                is_base = True
        if not mask and not is_base:
            for s in _stems(w):
                if s in self.stem_mask:
                    mask |= self.stem_mask[s]
                if s in self.stem_base:
                    is_base = True
        return mask, is_base

    def score(self, text):
        # 缩写先展开，否则 we've / don't 里的残片会被当成生词
        t2 = re.sub(r"['\u2019](ve|re|ll|d|m)\b", r" \1", text, flags=re.I)
        t2 = re.sub(r"n['\u2019]t\b", " not", t2, flags=re.I)
        toks = [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z'\u2019\-]*", t2)]
        n = len(toks) or 1
        hit = c6 = il = 0
        out = {k: 0 for k, _, _, _ in EXAM_OUT}
        for t in toks:
            m, is_base = self.analyse(t)
            if m or is_base:
                hit += 1
                if m & 2:
                    c6 += 1
                if m & 8:
                    il += 1
            for k, lowmask, _, _ in EXAM_OUT:
                if not (is_base or (m & lowmask)):
                    out[k] += 1
        cov = hit / n
        # 覆盖率（文中能在 4.3 万词表里查到的词的比例）分档。
        # 阈值是 2026-12 按库里 188 篇的实测分布校准的：p70≈0.944、p20≈0.905，
        # 大致对应 B1 三成 / B2 五成 / C1 两成。
        cefr = "B1" if cov >= 0.945 else ("B2" if cov >= 0.905 else "C1")
        ratios = {k: round(out[k] / n, 3) for k, _, _, _ in EXAM_OUT}
        tags = [name for k, _, th, name in EXAM_OUT if ratios[k] <= th]
        return {"coverage": round(cov, 3), "cet6_ratio": round(c6 / n, 3),
                "ielts_ratio": round(il / n, 3), "cefr": cefr,
                "exam_out": ratios, "exam_tags": tags}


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
    """写出 index.json（元数据，约 90KB）+ data/s/<版本>/N.json（正文分片，每片 <96KB）

    分片放在「版本目录」下，是有原因的：前端优先走 jsDelivr（境内快 5 倍），
    而 CDN 对同一路径有小时级缓存，purge 也不一定当场生效。
    每次重排都会换路径，旧内容永远不会顶替新内容——缓存过期这件事就此消失。
    但上一版目录要留着（只留一版）：CDN 送来的索引可能还是上一次的，它指着上一版路径，
    留着就还能读；全删了就是 404，前端只能干等 API 重新校准。"""
    ver = time.strftime("%Y%m%d%H%M")
    if os.path.isdir(SHARD_DIR):
        olds = sorted(n for n in os.listdir(SHARD_DIR) if os.path.isdir(os.path.join(SHARD_DIR, n)))
        for name in olds[:-1]:                    # 只留最近的一版，更早的删掉
            shutil.rmtree(os.path.join(SHARD_DIR, name), ignore_errors=True)
        for name in os.listdir(SHARD_DIR):
            p = os.path.join(SHARD_DIR, name)
            if os.path.isfile(p) and name.endswith(".json"):
                os.remove(p)
    os.makedirs(os.path.join(SHARD_DIR, ver), exist_ok=True)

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
        rel = f"s/{ver}/{i}.json"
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
