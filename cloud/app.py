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
import base64
import gzip
import hmac
import json
import os
import re
import shutil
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

# 数据在私有仓库里（正文和译文是第三方版权，不跟着开源代码公开）。
# 代码仓库是 public 的 VocabCross，但那里只有代码。
DATA_REPO = os.environ.get("DATA_REPO", "Johns18104/vocabcross-data").strip()
GH_RAW = f"https://raw.githubusercontent.com/{DATA_REPO}/main/"
GH_API = f"https://api.github.com/repos/{DATA_REPO}/contents/"


def _load_token():
    """只读 token 的顺序：环境变量 → 部署目录下的 .vc_token。
    后者由 build.sh 从本机密钥文件带进来，不进 git、不由 HTTP 暴露。"""
    tok = os.environ.get("VC_TOKEN", "").strip()
    if tok:
        return tok
    for p in (ROOT / ".vc_token", Path("/workspace/.vc_token")):
        try:
            if p.is_file():
                return p.read_text().strip()
        except Exception:
            pass
    return ""


GH_TOKEN = _load_token()


def _auth_header():
    return {"Authorization": f"Bearer {GH_TOKEN}"} if GH_TOKEN else {}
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
        **_auth_header(),
    })
    with _opener.open(req, timeout=timeout or FETCH_TIMEOUT) as r:
        return r.read()


def _raw_fetch(rel, timeout=None):
    return http_get(GH_RAW + rel, timeout)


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
    # raw 在不少机房的出网口是直接握手挂住（实测这台机器 raw 一直超时，api 却几百毫秒就回）。
    # 给它短一点的期限：真通的话 6 秒够下一个小文件；挂住时不必陪它把整个周期等完——
    # 以前每个「库里没有的分片」都要拖满 13 秒才回 404。
    futs = [_pool.submit(_raw_fetch, rel, min(limit, 6)), _pool.submit(_api_fetch, rel)]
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


# ---------------------------------------------------------------- 数据接收
# 仓库要当「代码开源展示」用，真实的文章全文和题库不进公开仓库。
# 于是数据的方向反过来：由 Actions 出完题后 POST 到这里，写进沙箱磁盘。
# 沙箱磁盘跨重启保留（探针验过），所以这是可靠的落地方式。
INGEST_TOKEN = os.environ.get("INGEST_TOKEN", "").strip()
INGEST_MAX = 24 * 1024 * 1024          # 单次请求上限，够塞下一个版本的全部分片

# 只认这四种路径。任何 ../ 或别的前缀一律拒掉，不做「先解析再判断」的宽容处理。
ALLOWED_REL = re.compile(
    r"^(index\.json|q/index\.json"
    r"|s/\d{8,14}/[\w.-]+\.json"
    r"|q/\d{8,14}/[\w.-]+\.json)$"
)
KEEP_VERSIONS = 2                      # 每个数据流留最近两个版本目录，旧的在写完后清掉


def prune_versions(kind):
    """kind = "s" 或 "q"，删掉除最新 KEEP_VERSIONS 个之外的分片目录。"""
    base = DATA / kind
    if not base.is_dir():
        return []
    dirs = sorted([d for d in base.iterdir() if d.is_dir()], key=lambda d: d.name, reverse=True)
    gone = []
    for d in dirs[KEEP_VERSIONS:]:
        try:
            shutil.rmtree(d)
            gone.append(f"{kind}/{d.name}")
        except Exception as e:
            log("清理旧版本失败", d.name, type(e).__name__)
    return gone


def do_ingest(payload):
    """payload = {"files": [{"path": "s/202612091200/0.json", "b64": "..."}]}
    返回 (http_code, dict)。"""
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        return 400, {"error": "files 为空"}
    written, skipped, pruned = [], [], []
    for item in files:
        rel = (item or {}).get("path", "")
        b64 = (item or {}).get("b64", "")
        if not ALLOWED_REL.match(rel):
            skipped.append([rel, "路径不允许"])
            continue
        try:
            raw = base64.b64decode(b64, validate=True)
        except Exception:
            skipped.append([rel, "base64 解不开"])
            continue
        if not raw:
            skipped.append([rel, "内容为空"])
            continue
        p = local_path(rel)
        if p is None:
            skipped.append([rel, "越界"])
            continue
        write_atomic(p, raw)
        written.append([rel, len(raw)])
        # 索引一到，顺手把过期的版本目录清掉，别让磁盘无限长大
        if rel.endswith("index.json"):
            pruned += prune_versions("q" if rel.startswith("q/") else "s")
    if written:
        # 让下一次请求重新判断新鲜度，而不是拿着旧缓存等 10 分钟
        _last_check[0] = time.time()
    return 200, {"ok": True, "written": written, "skipped": skipped, "pruned": pruned}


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

    def _drop_body(self):
        """拒掉一个带 body 的 POST 时，必须把请求体读掉（或断开连接）。
        不然残留字节留在 keep-alive 连接里，下一个请求会被当成畸形报文，
        客户端收到的是莫名其妙 501「Unsupported method」。"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return
        if n > INGEST_MAX:
            self.close_connection = True        # 太大，不读了，直接断
            return
        try:
            self.rfile.read(n)
        except Exception:
            self.close_connection = True

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path != "/api/ingest":
            self._drop_body()
            return self._json(404, {"error": "not found"})
        if not INGEST_TOKEN:
            self._drop_body()
            return self._json(503, {"error": "未配置 INGEST_TOKEN，接收口关闭"})
        # 用 hmac.compare_digest 比，别用 == 泄露长度信息
        got = self.headers.get("X-VC-Token") or ""
        if not hmac.compare_digest(got, INGEST_TOKEN):
            log("ingest 口令不对，来源", self.client_address[0])
            self._drop_body()
            return self._json(403, {"error": "token 不对"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return self._json(400, {"error": "空请求体"})
        if n > INGEST_MAX:
            self.close_connection = True        # 不读这么大的体，回完就断
            return self._json(413, {"error": f"请求体过大 {n}"})
        body = self.rfile.read(n)
        if (self.headers.get("Content-Encoding") or "").lower() == "gzip":
            try:
                body = gzip.decompress(body)
            except Exception:
                return self._json(400, {"error": "gzip 解不开"})
        try:
            payload = json.loads(body)
        except Exception:
            return self._json(400, {"error": "不是合法 JSON"})
        code, out = do_ingest(payload)
        log("ingest", code, "写入", len(out.get("written") or []), "跳过", len(out.get("skipped") or []))
        return self._json(code, out)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path

        if path == "/api/ping":
            # 保温器专用（Cloudflare Worker 每 5 分钟敲一次）。
            # 只回一个 ok：不透露文章数、uptime、写入口是否开着，让敲门的响应本身没有情报价值。
            # 也刻意不调 maybe_refresh()，理由见下面 /api/health 那段。
            return self._json(200, {"ok": True})

        if path == "/api/net":
            # 自检：这台机器能不能出网取数。
            # 每次调用会带着 token 去打两个 GitHub 接口，所以不能再让拿到链接的人随手触发——
            # 刷多了会把 GitHub 每小时配额吃满，连累正常的数据同步。
            # 认的凭据是「本机那把数据 token」：它已经在这台机器的磁盘上，运维时
            # curl -H "X-VC-Token: $(cat ~/.vocabcross/data_token)" 就能用；
            # 线上没有配 INGEST_TOKEN 也不影响这个口可用。
            # 两者都不匹配一律 404（不暴露这个口存在）。
            got = self.headers.get("X-VC-Token") or ""
            if not (
                (INGEST_TOKEN and hmac.compare_digest(got, INGEST_TOKEN))
                or (GH_TOKEN and hmac.compare_digest(got, GH_TOKEN))
            ):
                return self._json(404, {"error": "not found"})
            out = {"raw": {}, "api": {}}
            for k, fn in (("raw", lambda: http_get(GH_RAW + "data/q/index.json", 12)),
                          ("api", lambda: _api_fetch("data/q/index.json"))):
                # 时间必须包住调用本身：写成 {"ms": 先算, "bytes": len(fn())}
                # 的话 ms 量的是「开跑之前」，永远接近 0，自检看着像通了其实没测
                t = time.time()
                try:
                    data = fn()
                    out[k] = {"ok": True, "ms": int((time.time() - t) * 1000), "bytes": len(data)}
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
                "ingest": bool(INGEST_TOKEN),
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


def boot_refresh():
    """开机同步索引。放后台线程，别挡住端口监听——
    进程每 30 分钟就被回收一次，而每次回收后的第一个访客都在为首屏付账。"""
    try:
        with _lock:
            _refreshing[0] = True
            _last_check[0] = time.time()
        t0 = time.time()
        refresh_index()
        print(f"[vc] 开机同步完成 用时 {time.time() - t0:.1f}s", flush=True)
    except Exception as e:
        print(f"[vc] 开机同步失败 {type(e).__name__}: {e}", flush=True)
    finally:
        _refreshing[0] = False


if __name__ == "__main__":
    print(f"[vc] 启动 端口={PORT} 数据目录={DATA} 页面目录={WEB}", flush=True)
    idx = DATA / "index.json"
    if not idx.exists():
        # 一个索引都没有，这时候对外服务也只能给错误页，不如先等下
        print("[vc] 本地无索引，先同步再监听", flush=True)
        refresh_index()
    elif time.time() - idx.stat().st_mtime > STARTUP_REFRESH_SEC:
        print("[vc] 索引已过期，后台同步（不挡端口）", flush=True)
        threading.Thread(target=boot_refresh, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    srv.daemon_threads = True
    print(f"[vc] 已监听 {PORT}", flush=True)
    srv.serve_forever()
