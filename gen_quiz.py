#!/usr/bin/env python3
"""读后自测题库生成器

对文章库中还没有题目的文章，调 LLM 出 5 道阅读理解单选题，再跑一次独立校验，
通过后写进 data/q/ 分片。题目一次生成、全用户共享，运行时零成本。

通道：配了 LLM_KEY 用你自己的（智谱/Groq/DeepSeek 等 OpenAI 兼容服务）；
没配则自动走免密钥的免费通道，不需要注册、不需要任何配置。

环境变量：
  LLM_KEY     可选，OpenAI 兼容协议的 key。不填就走免费通道
  LLM_BASE    默认 https://open.bigmodel.cn/api/paas/v4（智谱）
  LLM_MODEL   默认 glm-4-flash
  FREE_LLM    默认 1，设为 0 可禁用免费通道（只想用自己的 key 时）
  FREE_BASE   默认 https://text.pollinations.ai/openai
  FREE_MODEL  默认 openai-fast
  FREE_GAP    免费通道两次调用的最小间隔秒数，默认 12（匿名额度限速，太快会被 503）
  QUIZ_LIMIT  本次最多处理几篇，默认 20，0 表示不限
"""
import json
import os
import random
import re
import shutil
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
INDEX = os.path.join(DATA_DIR, "index.json")
QUIZ_DIR = os.path.join(DATA_DIR, "q")
QUIZ_INDEX = os.path.join(QUIZ_DIR, "index.json")

LLM_BASE = os.environ.get("LLM_BASE", "https://open.bigmodel.cn/api/paas/v4").rstrip("/")
LLM_KEY = os.environ.get("LLM_KEY", "").strip()
LLM_MODEL = os.environ.get("LLM_MODEL", "glm-4-flash")

# 免密钥免费通道：匿名即可调用，不用注册。缺点是慢（单次 8-15 秒）且有速率限制，
# 所以出题这种离线批处理正好合适，运行时不该调它。
FREE_BASE = os.environ.get("FREE_BASE", "https://text.pollinations.ai/openai").rstrip("/")
FREE_MODEL = os.environ.get("FREE_MODEL", "openai-fast")
FREE_GAP = float(os.environ.get("FREE_GAP", "12"))
ALLOW_FREE = os.environ.get("FREE_LLM", "1") != "0"

LIMIT = int(os.environ.get("QUIZ_LIMIT", "20"))
SHARD_BYTES = 300 * 1024


def key_providers():
    """模型池：可以从 LLM_POOL 一次性配多个厂商/多把 key，一把额度用完自动换下一把。
    LLM_POOL 是 JSON 数组，每项 {"base","model","key","gap?"}；也可用单 key 的老写法。"""
    out = []
    raw = os.environ.get("LLM_POOL", "").strip()
    if raw:
        try:
            for i, it in enumerate(json.loads(raw)):
                base = str(it.get("base", "")).rstrip("/")
                model = str(it.get("model", "")).strip()
                key = str(it.get("key", "")).strip()
                if not (base and model and key):
                    continue
                out.append({
                    "name": f"{model}#{i + 1}", "base": base + "/chat/completions",
                    "model": model, "gap": float(it.get("gap", 1.0)), "json_mode": True,
                    "headers": {"Content-Type": "application/json",
                                "Authorization": "Bearer " + key},
                })
        except Exception as e:
            print(f"LLM_POOL 解析失败，忽略：{e}", flush=True)
    if LLM_KEY:
        out.append({
            "name": f"key:{LLM_MODEL}", "base": LLM_BASE + "/chat/completions",
            "model": LLM_MODEL, "gap": 1.0, "json_mode": True,
            "headers": {"Content-Type": "application/json",
                        "Authorization": "Bearer " + LLM_KEY},
        })
    return out


def need_verify():
    """要不要再花一次调用做「答案唯一性」复核。只有真正配了 key 才开，
    免费通道额度紧，默认关掉，只保留依据句必须逐字命中原文这一道本地硬校验。"""
    v = os.environ.get("QUIZ_VERIFY", "auto")
    if v == "auto":
        return bool(key_providers())
    return v != "0"


def providers():
    """按优先级返回可用通道：模型池（自有 key）→ 免费无密钥。"""
    out = key_providers()
    if ALLOW_FREE:
        out.append({
            "name": f"free:{FREE_MODEL}", "base": FREE_BASE,
            "model": FREE_MODEL, "gap": FREE_GAP, "json_mode": False,
            "headers": {"Content-Type": "application/json"},
        })
    return out

TYPES = {"detail": "细节题", "vocab": "词义题", "main": "主旨题",
         "infer": "推断题", "ref": "指代题"}

# 两套题的第五题考察点不同：六级偏推论，雅思偏指代与同义替换
SETS = {
    "cet6": {"label": "六级侧重", "fifth": "infer",
             "hint": "第五题出推断题：需要结合一两句推出结论或因果，不能直接照抄原文。"},
    "ielts": {"label": "雅思侧重", "fifth": "ref",
              "hint": "第五题出指代题：问某句里 this / these / they / such 这类词指的是什么，"
                      "选项必须用同义改写，不能照抄原文。"},
}

SYS = ("你是一位给中国英语学习者出阅读理解题的老师。题目只用来检查读者是否真的读懂了这篇文章，"
       "不是模拟考试真题，不必迁就某年真题的风格。出题要克制、准确，宁可朴素也不要含糊。")


def load_articles():
    if not os.path.exists(INDEX):
        return []
    idx = json.load(open(INDEX, encoding="utf-8"))
    arts = []
    for sh in idx.get("shards", []):
        fp = os.path.join(DATA_DIR, sh["file"])
        if os.path.exists(fp):
            arts += json.load(open(fp, encoding="utf-8"))["articles"]
    return arts


def load_quizzes():
    """{article_id: {"sets": {...}}}"""
    if not os.path.exists(QUIZ_INDEX):
        return {}
    idx = json.load(open(QUIZ_INDEX, encoding="utf-8"))
    out = {}
    for sh in idx.get("shards", []):
        fp = os.path.join(DATA_DIR, sh["file"])
        if not os.path.exists(fp):
            continue
        for it in json.load(open(fp, encoding="utf-8"))["items"]:
            out[it["a"]] = it
    return out


FAILS = os.path.join(QUIZ_DIR, "_fails.json")


def load_quizzes_from_disk():
    """不认 index.json，直接把题库目录下所有版本分片读出来合并，同一篇以晚的版本为准。
    索引是一行 JSON 整体重写，两轮撞在一起推送必然冲突；推送前用磁盘上的真实内容
    重建一遍索引，就不会出现「谁把谁盖掉」。"""
    out = {}
    if not os.path.isdir(QUIZ_DIR):
        return out
    for ver in sorted(d for d in os.listdir(QUIZ_DIR)
                      if os.path.isdir(os.path.join(QUIZ_DIR, d))):
        vd = os.path.join(QUIZ_DIR, ver)
        for f in sorted(os.listdir(vd)):
            if not f.endswith(".json"):
                continue
            try:
                items = json.load(open(os.path.join(vd, f), encoding="utf-8")).get("items", [])
            except Exception:
                continue
            for it in items:
                if it.get("a"):
                    out[it["a"]] = it
    return out


def load_fails():
    if not os.path.exists(FAILS):
        return {}
    try:
        return json.load(open(FAILS, encoding="utf-8"))
    except Exception:
        return {}


def save_fails(d):
    os.makedirs(QUIZ_DIR, exist_ok=True)
    json.dump(d, open(FAILS, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


def emit_quizzes(quizzes):
    """分片同样放进版本目录：题库每 2 小时重写一次，若沿用固定路径，
    CDN 上那份很可能是上一篇的旧内容，前端就会读到「这篇没题」。"""
    ver = time.strftime("%Y%m%d%H%M")
    os.makedirs(QUIZ_DIR, exist_ok=True)
    for f in os.listdir(QUIZ_DIR):
        p = os.path.join(QUIZ_DIR, f)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        elif f.endswith(".json") and f != "index.json" and not f.startswith("_"):
            os.remove(p)
    os.makedirs(os.path.join(QUIZ_DIR, ver), exist_ok=True)

    dest = dict(quizzes)
    ids = sorted(dest)
    chunks, cur, size = [], [], 0
    for i in ids:
        n = len(json.dumps(dest[i], ensure_ascii=False).encode())
        if cur and size + n > SHARD_BYTES:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(i)
        size += n
    if cur:
        chunks.append(cur)

    shards = []
    for k, ch in enumerate(chunks):
        rel = f"q/{ver}/{k}.json"
        with open(os.path.join(DATA_DIR, rel), "w", encoding="utf-8") as f:
            json.dump({"items": [dest[i] for i in ch]}, f, ensure_ascii=False, separators=(",", ":"))
        shards.append({"file": rel, "count": len(ch), "ids": ch})

    idx = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "count": len(ids), "shards": shards}
    with open(QUIZ_INDEX, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, separators=(",", ":"))
    total = sum(os.path.getsize(os.path.join(DATA_DIR, s["file"])) for s in shards)
    return os.path.getsize(QUIZ_INDEX), total


_LAST = {}
_DEAD = set()          # 额度用尽的通道，本轮不再尝试（402 重试没有意义）
# 最近一次失败是「额度/限速耗尽」还是「题目本身不合格」：
# 前者不该记在文章头上（否则跑得快的时候，一篇好文章连撞三次额度就被永久拉黑了）。
_QUOTA_OUT = [False]
_LAST_OK = None        # 最近一次成功的是哪个通道，用来写运行日志
_USED = {}             # 本轮各通道成功次数


def chat(messages, temperature=0.35, retries=2):
    """依次尝试可用通道；任一通道拿到内容就返回。全部失败返回 None（上层当次跳过）。"""
    last = None
    all_quota = True       # 试过的通道是否都只是「额度/限速」问题，没有一条是真给了坏内容
    for p in providers():
        if p["name"] in _DEAD:
            continue
        pq = True          # 这一条通道自己的归因
        body = {"model": p["model"], "messages": messages, "temperature": temperature}
        if p["json_mode"]:
            body["response_format"] = {"type": "json_object"}
        raw = json.dumps(body).encode()
        for attempt in range(retries + 1):
            wait = p["gap"] - (time.time() - _LAST.get(p["name"], 0))
            if wait > 0:
                time.sleep(min(wait, 15))
            _LAST[p["name"]] = time.time()
            req = urllib.request.Request(p["base"], data=raw, headers=p["headers"])
            try:
                with urllib.request.urlopen(req, timeout=180) as r:
                    j = json.loads(r.read().decode())
                txt = (j.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                if txt.strip():
                    global _LAST_OK
                    _LAST_OK = p["name"]
                    _QUOTA_OUT[0] = False
                    _USED[p["name"]] = _USED.get(p["name"], 0) + 1
                    return txt
                last = f"{p['name']} 空回复"
                pq = False          # 有额度但模型没给东西，属于质量问题
            except urllib.error.HTTPError as e:
                last = f"{p['name']} HTTP {e.code}"
                if e.code == 402:          # 匿名额度用完：等也没用，本轮放弃这条通道
                    _DEAD.add(p["name"])
                    print(f"    {p['name']} 额度用尽，本轮停用", flush=True)
                    break
                if e.code in (429, 500, 502, 503, 504):
                    # 免费通道限速时给的是 10 秒左右，留足退避
                    time.sleep(max(p["gap"], 10) * (attempt + 1))
                    continue
                pq = False
                break
            except Exception as e:
                last = f"{p['name']} {e!r}"
                pq = False
                time.sleep(3 * (attempt + 1))
        all_quota = all_quota and pq
    _QUOTA_OUT[0] = all_quota
    print(f"    LLM fail: {last}", flush=True)
    return None


def parse_json(text):
    if not text:
        return None
    t = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(t[i:j + 1])
    except Exception:
        return None


def norm(s):
    s = re.sub(r"[’‘]", "'", s or "")
    s = re.sub(r"[“”]", '"', s)
    return re.sub(r"\s+", " ", s).strip().lower()


def gen_set(article, key, prev_items):
    cfg = SETS[key]
    body = "\n\n".join(article["body"])[:9000]
    avoid = ""
    if prev_items:
        stems = "\n".join(f"- {it.get('stem') or ''}" for it in prev_items)
        avoid = ("\n同一篇文章还会出另一套题，下面这些题目已经出过，你的新题不得与它们考同一个点"
                 "（同一个句子可以，但要换个角度）：\n" + stems + "\n")

    user = f"""文章标题：{article['title']}
难度：{article.get('cefr', 'B2')}，{article.get('words', 0)} 词

正文：
{body}

请出 5 道单选题，题型固定为：2 道细节题、1 道词义题、1 道主旨题，以及 1 道{cfg['fifth']}题。
{cfg['hint']}
{avoid}
硬性要求：
1. 题干和选项用英文；选项必须用同义改写，不要照抄原文短语（词义题问的那个词本身除外）。
2. 四个选项长度接近，都必须在语法和文章语境上讲得通；干扰项要做成"读快了会选"的那种，
   不能一眼排除，也不能靠常识就能猜出答案。
3. evidence 字段必须逐字摘自原文，是能直接支撑正确答案的那一句，不要改写、不要拼接。
4. explain 用中文，先讲正确答案为什么对，再用一句话说明最容易误选的干扰项错在哪里。

只输出 JSON，格式：
{{"items":[{{"type":"detail","stem":"...","options":["...","...","...","..."],"answer":0,"evidence":"...","explain":"..."}}]}}
其中 answer 是正确选项的下标（0-3），type 取 detail / vocab / main / {cfg['fifth']}。"""

    text = chat([{"role": "system", "content": SYS}, {"role": "user", "content": user}])
    data = parse_json(text)
    return (data or {}).get("items") or []


def verify(article, items):
    body = "\n\n".join(article["body"])[:9000]
    # 模型偶尔漏字段（实测漏 evidence），这里必须用 get：一个残缺的 item 不能让整轮出题崩掉
    payload = [{"i": k, "stem": it.get("stem") or "", "options": it.get("options") or [],
                "answer": it.get("answer"), "evidence": it.get("evidence") or ""}
               for k, it in enumerate(items)]
    user = f"""文章正文：
{body}

下面 5 道题的答案判定，请逐题复核。每道题判断两件事：
(1) 括号里给出的答案是否唯一成立、原文是否支持；
(2) 是否存在另一个选项同样说得通（尤其是"读快了也对"的情况）。

题目：{json.dumps(payload, ensure_ascii=False)}

只输出 JSON：{{"verdicts":[{{"i":0,"ok":true,"why":""}}]}}
ok 为 false 时 why 用一句中文说明问题。不要客套，判断要严格。"""
    text = chat([{"role": "system", "content": SYS}, {"role": "user", "content": user}], temperature=0.1)
    data = parse_json(text)
    return {v.get("i"): v for v in (data or {}).get("verdicts", [])}


# 各家模型给的题型名不统一（vocabulary / main_idea / inference ...），统一压回四个标准值，
# 否则前端 QTYPE 查不到、题目标签会露出英文原文。
TYPE_ALIAS = {"detail": "detail", "vocabulary": "vocab", "vocab": "vocab", "word": "vocab",
              "wordmeaning": "vocab", "mainidea": "main", "main": "main", "gist": "main",
              "inference": "infer", "infer": "infer", "reference": "ref", "ref": "ref",
              "pronoun": "ref"}


def canon_type(t):
    return TYPE_ALIAS.get(re.sub(r"[^a-z]", "", str(t or "").lower()), "detail")


def shuffle_options(opts, ans):
    """打乱选项顺序，返回 (新选项, 新答案下标)。

    模型出题时有很强的位置偏好：实测 1165 道题里正确答案落在 A 的占 39.7%、
    D 只占 13.8%（均匀应是 25%）。不打乱的话「全选 A」能白拿四成正确率，
    题目就失去检验意义了。所以每道题都重新洗一遍，答案下标跟着走。
    """
    idx = list(range(len(opts)))
    random.shuffle(idx)
    new_opts = [opts[i] for i in idx]
    return new_opts, idx.index(ans)


def sanitize(article, items, verdicts):
    body_n = norm("\n\n".join(article["body"]))
    ok = []
    for k, it in enumerate(items):
        opts = [str(o).strip() for o in (it.get("options") or []) if str(o).strip()]
        ans = it.get("answer")
        ev = (it.get("evidence") or "").strip()
        if len(opts) != 4 or not isinstance(ans, int) or not 0 <= ans <= 3:
            continue
        if not (it.get("stem") or "").strip() or not (it.get("explain") or "").strip():
            continue
        if norm(ev) not in body_n:          # 依据句必须真的是原文里的一句
            continue
        v = verdicts.get(k)
        if v and not v.get("ok", True):
            print(f"    drop q{k}: {str(v.get('why'))[:60]}", flush=True)
            continue
        opts, ans = shuffle_options(opts, ans)
        ok.append({"type": canon_type(it.get("type")), "stem": it["stem"].strip(),
                   "options": opts, "answer": ans, "evidence": ev,
                   "explain": it["explain"].strip()})
    return ok


def _usable(it):
    """模型刚回来的题先粗筛一遍：缺字段的不用送去复核，省一次调用。"""
    if not isinstance(it, dict):
        return False
    return (bool((it.get("stem") or "").strip())
            and len([o for o in (it.get("options") or []) if str(o).strip()]) == 4
            and isinstance(it.get("answer"), int) and 0 <= it["answer"] <= 3
            and bool((it.get("evidence") or "").strip()))


def build(article, have=None):
    """只补缺失的套别，一次只出一套——免费通道额度很紧，这样才能多覆盖几篇。"""
    sets = dict(have or {})
    for key in ("cet6", "ielts"):
        if key in sets:
            continue
        items = [it for it in (gen_set(article, key, sets.get("cet6", {}).get("items") if key == "ielts" else None) or [])
                 if _usable(it)]
        if not items:
            print(f"    {key}: 生成失败", flush=True)
            continue
        clean = sanitize(article, items, verify(article, items) if need_verify() else {})
        if len(clean) < 4:
            print(f"    {key}: 校验后只剩 {len(clean)} 题，丢弃", flush=True)
            continue
        sets[key] = {"label": SETS[key]["label"], "items": clean}
        break
    if not sets:
        return None
    return {"a": article["id"], "t": article["title"], "sets": sets}


def save_run_log(todo, made, total):
    """每轮留一份运行痕迹，直接跟着 data/q 提交上去。
    Actions 的日志只能在网页上看，出问题时手上没凭据；有了这个文件，
    「这轮到底是谁在干活、哪家挂了」git 里就能查。不含任何 key。"""
    try:
        os.makedirs(QUIZ_DIR, exist_ok=True)
        log = {
            "when": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "channels": [c["name"] for c in providers()],
            "verify": need_verify(),
            "todo": todo, "made": made, "total": total,
            "used": dict(sorted(_USED.items(), key=lambda kv: -kv[1])),
            "dead": sorted(_DEAD),
        }
        with open(os.path.join(QUIZ_DIR, "_last_run.json"), "w", encoding="utf-8") as f:
            json.dump(log, f, ensure_ascii=False, indent=1)
    except Exception as e:
        print(f"    （运行日志没写成：{e}）", flush=True)


USAGE = """\
gen_quiz.py — 给还没出题的文章生成读后自测题（两套：六级侧重 / 雅思侧重）

用法：
    python gen_quiz.py                补题（每轮最多 QUIZ_LIMIT 篇，默认 20）
    python gen_quiz.py --reindex      只按磁盘上的题库重建索引和分片，不出题、不耗额度
    python gen_quiz.py --dry-run      只看有多少篇待出题、会用哪条通道，什么都不写
    python gen_quiz.py -h | --help    显示这段说明

环境变量：
    LLM_POOL    多厂商/多 key 的池子（JSON 数组），一把额度用完自动换下一把
    LLM_KEY     单 key 的老写法（配合 LLM_MODEL / LLM_BASE）
    FREE_LLM    1=启用免费通道（默认开），0=只用付费池
    QUIZ_LIMIT  每轮最多出几篇，默认 20
"""


def main():
    if "-h" in sys.argv or "--help" in sys.argv:
        print(USAGE, end="")
        return 0
    if "--dry-run" in sys.argv:
        # 只看状态，不连模型、不写任何文件。之前没有这个开关，误敲一次就真出题、真花额度。
        chans = providers()
        articles = load_articles()
        quizzes = load_quizzes()
        fails = load_fails()
        todo = [a for a in articles
                if len((quizzes.get(a["id"]) or {}).get("sets", {})) < len(SETS)
                and fails.get(a["id"], 0) < 3]
        print(f"文章 {len(articles)} | 已出题 {len(quizzes)} | 待补 {len(todo)}"
              f" | 本轮上限 {LIMIT}")
        print("可用通道：" + (" → ".join(c["name"] for c in chans) if chans else "无"))
        half = [k for k, v in quizzes.items() if 0 < len(v.get("sets", {})) < len(SETS)]
        if half:
            print(f"其中 {len(half)} 篇只有半套题（会在下一轮补齐）")
        print("（--dry-run：没有写任何文件，也没有请求模型）")
        return 0
    if "--reindex" in sys.argv:
        merged = load_quizzes_from_disk()
        i_kb, q_kb = emit_quizzes(merged)
        print(f"reindex {len(merged)} quizzes | index {round(i_kb/1024)}KB "
              f"| shards {round(q_kb/1024)}KB", flush=True)
        return 0
    chans = providers()
    if not chans:
        print("没有可用通道（LLM_KEY 未配置且 FREE_LLM=0），跳过出题", flush=True)
        return 0
    print("通道：" + " → ".join(c["name"] for c in chans)
          + ("｜模型自检：开" if need_verify() else "｜模型自检：关（省额度，只做依据句本地校验）"), flush=True)
    articles = load_articles()
    quizzes = load_quizzes()
    fails = load_fails()

    # 先补一篇都没有的，再补只有半套的；反复失败的直接跳过，别堵住队列
    todo = [a for a in articles
            if len((quizzes.get(a["id"]) or {}).get("sets", {})) < len(SETS)
            and fails.get(a["id"], 0) < 3]
    todo.sort(key=lambda a: (len((quizzes.get(a["id"]) or {}).get("sets", {})), -(a.get("words") or 0)))
    print(f"articles {len(articles)} | quizzes {len(quizzes)} | todo {len(todo)}", flush=True)
    if LIMIT:
        todo = todo[:LIMIT]

    made = 0
    for n, a in enumerate(todo, 1):
        if all(c["name"] in _DEAD for c in chans):
            print("所有通道额度已用尽，本次提前结束（已生成的部分已落盘）", flush=True)
            break
        print(f"[{n}/{len(todo)}] {a['title'][:60]}", flush=True)
        q = build(a, (quizzes.get(a["id"]) or {}).get("sets"))
        if q:
            quizzes[a["id"]] = q
            made += 1
            fails.pop(a["id"], None)
            emit_quizzes(quizzes)          # 每篇落盘一次，中途失败也不白干
        elif _QUOTA_OUT[0]:
            # 额度/限速耗尽：这条不是文章的错，本轮直接收工，别把好文章记进黑名单
            print("    额度或限速耗尽，本轮提前收工（这次失败不计入黑名单）", flush=True)
            break
        else:
            fails[a["id"]] = fails.get(a["id"], 0) + 1
            save_fails(fails)
        time.sleep(1)

    i_kb, q_kb = emit_quizzes(quizzes)
    save_run_log(len(todo), made, len(quizzes))
    print(f"\ngenerated {made} | total {len(quizzes)} | index {round(i_kb/1024)}KB | shards {round(q_kb/1024)}KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
