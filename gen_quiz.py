#!/usr/bin/env python3
"""读后自测题库生成器

对文章库中还没有题目的文章，调 LLM 出 5 道阅读理解单选题，再跑一次独立校验，
通过后写进 data/q/ 分片。题目一次生成、全用户共享，运行时零成本。

环境变量：
  LLM_KEY     必填，OpenAI 兼容协议的 key；缺省则安静跳过（不让定时任务失败）
  LLM_BASE    默认 https://open.bigmodel.cn/api/paas/v4（智谱）
  LLM_MODEL   默认 glm-4-flash
  QUIZ_LIMIT  本次最多处理几篇，默认 20，0 表示不限
"""
import json
import os
import re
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
LIMIT = int(os.environ.get("QUIZ_LIMIT", "20"))
SHARD_BYTES = 300 * 1024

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


def emit_quizzes(quizzes):
    os.makedirs(QUIZ_DIR, exist_ok=True)
    for f in os.listdir(QUIZ_DIR):
        if f.endswith(".json") and f != "index.json":
            os.remove(os.path.join(QUIZ_DIR, f))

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
        rel = f"q/{k}.json"
        with open(os.path.join(DATA_DIR, rel), "w", encoding="utf-8") as f:
            json.dump({"items": [dest[i] for i in ch]}, f, ensure_ascii=False, separators=(",", ":"))
        shards.append({"file": rel, "count": len(ch), "ids": ch})

    idx = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "count": len(ids), "shards": shards}
    with open(QUIZ_INDEX, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, separators=(",", ":"))
    total = sum(os.path.getsize(os.path.join(DATA_DIR, s["file"])) for s in shards)
    return os.path.getsize(QUIZ_INDEX), total


def chat(messages, temperature=0.35, retries=3):
    body = {"model": LLM_MODEL, "messages": messages, "temperature": temperature,
            "response_format": {"type": "json_object"}}
    raw = json.dumps(body).encode()
    last = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(
            LLM_BASE + "/chat/completions", data=raw,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + LLM_KEY})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                j = json.loads(r.read().decode())
            return j["choices"][0]["message"]["content"]
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code} {e.read()[:200]!r}"
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(3 * (attempt + 1))
                continue
            break
        except Exception as e:
            last = repr(e)
            time.sleep(2 * (attempt + 1))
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
        stems = "\n".join(f"- {it['stem']}" for it in prev_items)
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
    payload = [{"i": k, "stem": it["stem"], "options": it["options"],
                "answer": it["answer"], "evidence": it["evidence"]} for k, it in enumerate(items)]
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
        ok.append({"type": it.get("type", "detail"), "stem": it["stem"].strip(),
                   "options": opts, "answer": ans, "evidence": ev,
                   "explain": it["explain"].strip()})
    return ok


def build(article, quizzes):
    sets = {}
    for key in ("cet6", "ielts"):
        items = gen_set(article, key, sets.get("cet6", {}).get("items") if key == "ielts" else None)
        if not items:
            print(f"    {key}: 生成失败", flush=True)
            continue
        clean = sanitize(article, items, verify(article, items))
        if len(clean) < 4:
            print(f"    {key}: 校验后只剩 {len(clean)} 题，丢弃", flush=True)
            continue
        sets[key] = {"label": SETS[key]["label"], "items": clean}
    if not sets:
        return None
    return {"a": article["id"], "t": article["title"], "sets": sets}


def main():
    if not LLM_KEY:
        print("LLM_KEY 未配置，跳过出题", flush=True)
        return 0
    articles = load_articles()
    quizzes = load_quizzes()
    todo = [a for a in articles if a["id"] not in quizzes]
    print(f"articles {len(articles)} | quizzes {len(quizzes)} | todo {len(todo)}", flush=True)
    if LIMIT:
        todo = todo[:LIMIT]

    made = 0
    for n, a in enumerate(todo, 1):
        print(f"[{n}/{len(todo)}] {a['title'][:60]}", flush=True)
        q = build(a, quizzes)
        if q:
            quizzes[a["id"]] = q
            made += 1
            emit_quizzes(quizzes)          # 每篇落盘一次，中途失败也不白干
        time.sleep(1)

    i_kb, q_kb = emit_quizzes(quizzes)
    print(f"\ngenerated {made} | total {len(quizzes)} | index {round(i_kb/1024)}KB | shards {round(q_kb/1024)}KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
