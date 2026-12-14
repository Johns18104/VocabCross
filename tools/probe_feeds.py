#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""探 feed 还通不通：从 GitHub 的出网口一个个打，打印状态码、字节数、条目数。

为什么单独一个脚本：本机到 theconversation.com 这类站点常常直接连不上，
只有 runner 的出网口才代表真实生产环境。fetch.py 里某个 feed 挂了以后，
必须能在「不真抓一轮」的前提下确认换哪个 URL 可用。

    python tools/probe_feeds.py                      # 探内置候选表
    python tools/probe_feeds.py URL1 URL2 ...        # 只探指定的
"""
import re
import sys
import time
import urllib.error
import urllib.request

UA = "Mozilla/5.0 (compatible; VocabCross/1.0; +https://vocabcross.app.workbuddy.host)"

CANDIDATES = [
    # 对照组：这两个一直是好的
    "https://theconversation.com/us/articles.atom",
    "https://theconversation.com/us/education/articles.atom",
    # 失效的两个（12/12 起连续 HTTPError）
    "https://theconversation.com/us/science/articles.atom",
    "https://theconversation.com/us/politics-society/articles.atom",
    # 备选路径
    "https://theconversation.com/us/science-technology/articles.atom",
    "https://theconversation.com/us/politics/articles.atom",
    "https://theconversation.com/us/society/articles.atom",
    "https://theconversation.com/us/arts-culture/articles.atom",
    "https://theconversation.com/us/economy/articles.atom",
    "https://theconversation.com/articles.atom",
    # 其他源顺带确认
    "https://globalvoices.org/feed/",
    "https://www.nasa.gov/feed/",
    "https://ourworldindata.org/atom.xml",
]


def probe(url):
    t = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/atom+xml, application/rss+xml, */*"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read()
            code = r.status
    except urllib.error.HTTPError as e:
        return {"url": url, "code": e.code, "bytes": 0, "entries": 0,
                "ms": int((time.time() - t) * 1000), "err": f"HTTPError {e.code}"}
    except Exception as e:
        return {"url": url, "code": 0, "bytes": 0, "entries": 0,
                "ms": int((time.time() - t) * 1000), "err": type(e).__name__}
    text = raw.decode("utf-8", "replace")
    entries = len(re.findall(r"<entry[\s>]", text)) or len(re.findall(r"<item[\s>]", text))
    return {"url": url, "code": code, "bytes": len(raw), "entries": entries,
            "ms": int((time.time() - t) * 1000), "err": ""}


def main():
    urls = [a for a in sys.argv[1:] if a.startswith("http")] or CANDIDATES
    bad = 0
    for u in urls:
        r = probe(u)
        flag = "ok " if r["code"] == 200 and r["entries"] > 0 else "BAD"
        if flag == "BAD":
            bad += 1
        print(f"{flag} {r['code']:3d} {r['bytes']:7d}B {r['entries']:3d}条 "
              f"{r['ms']:5d}ms {u} {r['err']}".rstrip(), flush=True)
    print(f"\n{len(urls) - bad}/{len(urls)} 可用", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
