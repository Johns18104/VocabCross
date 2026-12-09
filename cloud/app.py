#!/usr/bin/env python3
"""
观词渡 · 云端服务

只做两件事：把 web/ 静态页发出去，把 data/ 数据发出去。数据和页面同源，
所以前端不用再跨域找 jsDelivr / api.github.com（那两条在国内又慢又有限额）。

这里**故意不装定时器**。实测这个沙箱的进程活不过 30 分钟：
一次 05:27 启动的进程在 05:57 就没了，期间它自己每两分钟写一次心跳也没用。
所以凡是「到点干活」的事都不能放在本进程里——出题和抓取继续留在 GitHub Actions
（那边单轮可以跑 200 分钟）。本进程只做「被请求时才干活」的活。

数据新鲜度靠惰性刷新：每个请求到来时看一眼索引是不是超过 REFRESH_SEC，
超了就起一个后台线程去 GitHub 拉索引；正文分片按需拉取、拉完落盘，
进程下次被回收重启时磁盘上还在，不用重新下载。
"""
import gzip
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
WEB = ROOT / "web"
PORT = int(os.environ.get("PORT", "3000"))

GH_RAW = "https://raw.githubusercontent.com/Johns18104/VocabCross/main/"
GH_API = "https://api.github.com/repos/Johns18104/VocabCross/contents/"
REFRESH_SEC = int(os.environ.get("REFRESH_SEC", "600"))   # 运行中：索引多久算旧
# 进程活不过 30 分钟，所以每次重启其实就是一次「开机」。
# 开机时若索引比这个更旧，就先同步再对外服务——宁可首屏多等一两秒，
# 也别让人看到半天前的库。
STARTUP_REFRESH_SEC = int(os.environ.get("STARTUP_REFRESH_SEC", "1800"))
FETCH_TIMEOUT = int(os.environ.get("FETCH_TIMEOUT", "25"))

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}

_lock = threading.Lock()
_last_check = [0.0]
_refreshing = [False]
_gz_cache = {}


def data_cache_for(rel):
    """分片路径里带版本号（s/202612091200/3.json），内容永不改变，可以长缓存。
    索引和 _last_run 这类固定路径必须每次问服务器，否则会拿着旧索引去找旧分片。"""
    if rel in ("index.json", "q/index.json") or rel.endswith("/index.json") or rel.startswith("/"):
        return "no-cache"
    if rel.startswith(("s/", "q/")) and rel.count("/") >= 2:
        return "public, max-age=31536000, immutable"
    if rel == "dict.json":
        return "public, max-age=604800"        # 词典一周内不用换
    return "no-cache"

# 沙箱里若有代理环境变量，urllib 会自动用；这里统一直连，避免代理坏了拖死拉取
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_pool = ThreadPoolExecutor(max_workers=8)


def log(*a):
    print("[vc]", *a, flush=True)


def http_get(url, timeout=None):
    req = urllib.request.Request(url, headers={
        "User-Agent": "vocabcross-cloud/1.0",
        "Accept": "*/*",
    })
    with _opener.open(req, timeout=timeout or FETCH_TIMEOUT) as r:
        return r.read()


def _raw_fetch(rel):
    return http_get(GH_RAW + rel)


def _api_fetch(rel):
    import base64
    blob = http_get(GH_API + urllib.parse.quote(rel))
    return base64.b64decode(json.loads(blob)["content"])


def fetch_remote(rel, timeout=None):
    """raw 和 api 同时发，谁先回用谁。

    不能串行：raw 在这类机器上经常握手挂住，等满 25 秒才轮到 api，
    用户那边就是「正文一直转圈」。两条并行，最慢也就一个超时周期。
    """
    limit = timeout or FETCH_TIMEOUT
    futs = [_pool.submit(_raw_fetch, rel), _pool.submit(_api_fetch, rel)]
    try:
        for f in as_completed(futs, timeout=limit):
            try:
                data = f.result()
            except Exception:
                continue
            if data:
                return data
    except Exception:
        pass
    log("两条链路都没拿到", rel)
    return None


def write_atomic(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, path)


def local_path(rel):
    p = (DATA / rel).resolve()
    if not str(p).startswith(str(DATA.resolve())):
        return None          # 挡掉 ../ 之类的越界
    return p


def shard_paths(idx):
    return "|".join(s.get("file", "") for s in (idx.get("shards") or []))


def refresh_index():
    """把两个索引（文章、题库）跟 GitHub 对齐。只换索引，不预拉分片——
    分片按需拉，多拉的那几片这一轮可能根本没人读。"""
    for rel, label in (("data/index.json", "文章"), ("data/q/index.json", "题库")):
        raw = fetch_remote(rel)
        if not raw:
            continue
        try:
            new = json.loads(raw)
        except Exception:
            log(label, "索引解析失败")
            continue
        p = local_path(rel[len("data/"):])
        old_paths = ""
        if p and p.exists():
            try:
                old_paths = shard_paths(json.loads(p.read_bytes()))
            except Exception:
                pass
        if p and (not p.exists() or old_paths != shard_paths(new)):
            write_atomic(p, raw)
            log(label, "索引已更新", "分片" , len(new.get("shards") or []))
        elif p:
            write_atomic(p, raw)   # 内容可能只是 generated_at 变了


def maybe_refresh():
    now = time.time()
    if _refreshing[0] or now - _last_check[0] < REFRESH_SEC:
        return
    with _lock:
        if _refreshing[0] or time.time() - _last_check[0] < REFRESH_SEC:
            return
        _last_check[0] = time.time()
        _refreshing[0] = True

    def run():
        try:
            refresh_index()
        finally:
            _refreshing[0] = False

    threading.Thread(target=run, daemon=True).start()


def ensure_shard(rel):
    """本地没有就现拉，拉完落盘。返回 Path 或 None。"""
    p = local_path(rel)
    if p is None:
        return None
    if p.exists() and p.stat().st_size > 0:
        return p
    raw = fetch_remote("data/" + rel, timeout=15)
    if not raw:
        return None
    write_atomic(p, raw)
    log("拉了分片", rel, len(raw), "字节")
    return p


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "vc-cloud"

    def log_message(self, fmt, *args):
        pass                    # 平台会收 stdout，这里不需要重复打

    def _send(self, code, body, ctype, cache="no-cache", etag_src=None):
        # 词典 3.7MB、分片几十 KB，不压缩的话境内要多等好几秒。
        # 压缩结果按 (路径, 修改时间) 缓一次，别每个请求都压一遍。
        raw_len = len(body)
        enc = None
        if raw_len > 1200 and ctype.startswith(("application/json", "application/javascript", "text/", "image/svg")):
            if "gzip" in (self.headers.get("Accept-Encoding") or ""):
                gz = None
                if etag_src:
                    key = (etag_src, raw_len)
                    gz = _gz_cache.get(key)
                    if gz is None:
                        gz = gzip.compress(body, 6)
                        if len(_gz_cache) > 64:
                            _gz_cache.clear()
                        _gz_cache[key] = gz
                else:
                    gz = gzip.compress(body, 6)
                body = gz
                enc = "gzip"

        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if enc:
            self.send_header("Content-Encoding", enc)
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Cache-Control", cache)
        self.send_header("Access-Control-Allow-Origin", "*")
        # 数据带版本号的文件内容永不变，静态页用修改时间做弱校验
        if etag_src and cache != "no-cache":
            self.send_header("ETag", 'W/"%d"' % raw_len)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_file(self, p, cache):
        ctype = MIME.get(p.suffix, "application/octet-stream")
        self._send(200, p.read_bytes(), ctype, cache, etag_src=str(p))

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), MIME[".json"])

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path

        if path == "/api/net":
            # 自检：这台机器能不能出网取数。不能的话数据就只能靠每次部署带上来的那份。
            out = {"raw": {}, "api": {}}
            for k, fn in (("raw", lambda: http_get(GH_RAW + "data/q/index.json", 12)),
                          ("api", lambda: _api_fetch("data/q/index.json"))):
                t = time.time()
                try:
                    out[k] = {"ok": True, "ms": int((time.time() - t) * 1000), "bytes": len(fn())}
                except Exception as e:
                    out[k] = {"ok": False, "ms": int((time.time() - t) * 1000), "err": type(e).__name__}
            return self._json(200, out)

        if path == "/api/health":
            idx = DATA / "index.json"
            q = DATA / "q" / "index.json"
            try:
                arts = len(json.loads(idx.read_bytes()).get("articles") or [])
            except Exception:
                arts = 0
            try:
                quiz = json.loads(q.read_bytes())
                qn = quiz.get("count") or 0
            except Exception:
                qn = 0
            return self._json(200, {
                "ok": True,
                "articles": arts,
                "quizzes": qn,
                "index_age_s": int(time.time() - idx.stat().st_mtime) if idx.exists() else None,
                "uptime_s": round(time.time() - BOOT, 1),
            })

        maybe_refresh()

        if path.startswith("/data/"):
            rel = path[len("/data/"):]
            if not rel or rel.endswith("/"):
                return self._json(404, {"error": "not found"})
            cache = data_cache_for(rel)
            p = local_path(rel)
            if p and p.exists() and p.stat().st_size > 0:
                return self._send_file(p, cache)
            if p is not None and rel.startswith(("s/", "q/")):
                got = ensure_shard(rel)
                if got:
                    return self._send_file(got, cache)
            return self._json(404, {"error": "missing"})

        # 其余一律走静态文件；hash 路由，所以任何路径都回 index.html
        rel = path.lstrip("/") or "index.html"
        p = (WEB / rel).resolve()
        if str(p).startswith(str(WEB.resolve())) and p.is_file():
            cache = "no-cache" if p.suffix in (".html",) else "public, max-age=300"
            return self._send_file(p, cache)
        index = WEB / "index.html"
        if index.is_file():
            return self._send_file(index, "no-cache")
        return self._send(404, b"no index.html", "text/plain; charset=utf-8")


BOOT = time.time()

if __name__ == "__main__":
    print(f"[vc] 启动 端口={PORT} 数据目录={DATA} 页面目录={WEB}", flush=True)
    idx = DATA / "index.json"
    stale = True
    if idx.exists():
        stale = time.time() - idx.stat().st_mtime > STARTUP_REFRESH_SEC
    if stale:
        print("[vc] 索引缺失或已过期，开机先同步一次", flush=True)
        refresh_index()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
