#!/usr/bin/env python3
"""出题 / 抓取的兜底看门狗。

为什么需要它：GitHub 的定时器不保证准点，公共仓库还会整轮被吞（实测这个仓库
26 小时里只响了 1 次）。这里每 30 分钟看一眼「库里的题是不是还欠着」「文章是不是
太久没更新」，该跑没跑就用 workflow_dispatch 手动踢一脚。

它不看钟点，只看欠账：
  · 题库套数 < 文章数 × 2 且距上轮结束超过 GAP_MIN 分钟 → 补一轮
  · 索引更新超过 26 小时 → 补一次抓取
  · 已经有一轮在跑/排队 → 让路

密钥：fine-grained PAT（只给本仓库 Actions: write），存 ~/.vocabcross/pat，权限 600。
日志：~/.vocabcross/watch.log
手动跑：/usr/bin/python3 tools/watch_quiz.py --dry-run
"""
import datetime
import json
import os
import subprocess
import sys
import time

REPO = "Johns18104/VocabCross"
RAW = f"https://raw.githubusercontent.com/{REPO}/main/"
API = f"https://api.github.com/repos/{REPO}"
HOME = os.path.expanduser("~")
PAT_FILE = os.path.join(HOME, ".vocabcross/pat")
LOG = os.path.join(HOME, ".vocabcross/watch.log")

GAP_MIN = 180          # 两轮之间至少隔 3 小时，别和定时器抢
STALE_HOURS = 26       # 抓取超过这么久没更新就补一次


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


CURL = "/usr/bin/curl"


def curl(args, timeout=30):
    """统一走 curl：python 的 TLS 在这台机器上访问 raw.githubusercontent 会卡在握手
       （实测 30 秒超时，而 curl 1 秒就回来了），换回 curl 省得排查系统 SSL。"""
    cmd = [CURL, "-sS", "--max-time", str(timeout),
           "-H", "Accept: application/vnd.github+json",
           "-H", "User-Agent: vocabcross-watchdog"] + args
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or "").strip()[:160] or f"curl {out.returncode}")
    return out.stdout


def get(url, token=None, timeout=30):
    head = ["-H", f"Authorization: Bearer {token}"] if token else []
    return json.loads(curl(head + [url], timeout))


def gh_file(path, token=None):
    """读仓库里的 JSON 文件。优先走 api contents（base64），raw 只作备选——
       实测这台机器上 raw.githubusercontent 三次里两次握手超时，而 api 稳定 0.7 秒。"""
    try:
        j = get(f"{API}/contents/{path}", token)
        import base64
        return json.loads(base64.b64decode(j["content"]).decode())
    except Exception as e:
        first = e
    try:
        return get(RAW + path, token, 20)
    except Exception:
        raise RuntimeError(str(first))


def last_run(workflow, token):
    """返回 (state, minutes_since_end, log_fields)。state: running / idle / unknown"""
    url = f"{API}/actions/workflows/{workflow}/runs?per_page=1"
    try:
        runs = get(url, token).get("workflow_runs") or []
    except Exception as e:
        log(f"读运行记录失败（{workflow}）：{e!r}")
        return "unknown", None
    if not runs:
        return "idle", 10 ** 6
    r = runs[0]
    if r["status"] in ("in_progress", "queued", "waiting", "pending", "requested"):
        return "running", 0
    ended = r.get("updated_at") or r.get("created_at")
    ago = (time.time() - parse_ts(ended)) / 60
    return "idle", ago


def parse_ts(s):
    """GitHub 给的是 UTC，按 UTC 解析；按本地时区解会平白差 8 小时。"""
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(s, fmt).replace(
                tzinfo=datetime.timezone.utc).timestamp()
        except ValueError:
            continue
    raise ValueError(s)


def coverage(token):
    """(文章数, 已有套数)。套数要数各分片，索引里只有一个「有题文章数」。"""
    try:
        idx = gh_file("data/index.json", token)
        qidx = gh_file("data/q/index.json", token)
    except Exception as e:
        log(f"读索引失败：{e}")
        return None, None
    sets = 0
    for sh in qidx.get("shards", []):
        try:
            d = gh_file("data/" + sh["file"], token)
        except Exception:
            continue                      # 单个分片拿不到不算致命，宁可少算再补一轮
        for it in d.get("items", []):
            sets += len(it.get("sets", {}))
    return idx.get("count", 0), sets


def dispatch(workflow, token):
    url = f"{API}/actions/workflows/{workflow}/dispatches"
    return curl(["-X", "POST", "-H", f"Authorization: Bearer {token}",
                 "-d", json.dumps({"ref": "main"}), url])


def main():
    dry = "--dry-run" in sys.argv
    token = os.environ.get("VOCABCROSS_PAT", "").strip()
    if not token and os.path.exists(PAT_FILE):
        token = open(PAT_FILE, encoding="utf-8").read().strip()
    if not token:
        log("没有 PAT（~/.vocabcross/pat），只能看不能踢。用 --dry-run 看判断结果。")

    arts, sets = coverage(token or None)
    if arts is None:
        log("没算出覆盖，退出")
        return
    need = arts * 2
    log(f"文章 {arts} 篇，题库 {sets} 套，目标 {need} 套，欠 {max(0, need - sets)}")

    # 1) 出题
    if sets < need:
        state, ago = last_run("quiz.yml", token or None)
        if state == "running":
            log("出题正在跑/排队，让路")
        elif ago is not None and ago < GAP_MIN:
            log(f"上轮 {ago:.0f} 分钟前才结束（阈值 {GAP_MIN}），先等")
        elif not token:
            log("该补一轮，但没 PAT，跳过")
        elif dry:
            log("[dry-run] 会触发 quiz.yml")
        else:
            try:
                dispatch("quiz.yml", token)
                log("已触发 quiz.yml")
            except Exception as e:
                log(f"触发 quiz.yml 失败：{e}")
    else:
        log("题库齐了，不用补")

    # 2) 抓取
    try:
        idx = gh_file("data/index.json", token or None)
        gen = idx.get("generated_at", "")
        age_h = (time.time() - parse_ts(gen)) / 3600 if gen else 999
    except Exception:
        age_h = 999
    if age_h < STALE_HOURS:
        log(f"抓取 {age_h:.1f} 小时前更新，正常")
        return
    state, ago = last_run("daily.yml", token or None)
    if state == "running":
        log("抓取正在跑，让路")
    elif not token:
        log(f"抓取 {age_h:.0f} 小时没更新，但没 PAT，跳过")
    elif dry:
        log("[dry-run] 会触发 daily.yml")
    else:
        try:
            dispatch("daily.yml", token)
            log(f"抓取 {age_h:.0f} 小时没更新，已触发 daily.yml")
        except Exception as e:
            log(f"触发 daily.yml 失败：{e}")


if __name__ == "__main__":
    main()
