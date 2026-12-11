#!/usr/bin/env python3
"""在 GitHub Actions 的机器上逐个试模型池通道，结果打成 JSON 到 stdout。

本地判断不了"某家 API 从 GitHub 的出网口通不通"（家里可能挂代理、可能被墙），
所以把探测放到 runner 上跑一次，结果 JSON 提回 probe 分支，本地 fetch 下来看。
不含任何 key，只有模型名和状态。
"""
import json
import os
import time
import urllib.error
import urllib.request


def probe(name, base, model, key, json_mode=True):
    body = {"model": model,
            "messages": [{"role": "user", "content": '只输出JSON：{"ok":1}'}],
            "temperature": 0, "max_tokens": 300}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions",
                                 data=json.dumps(body).encode(), headers=headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            d = json.loads(r.read().decode())
        txt = (d.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        return {"name": name, "model": model, "ok": bool(txt.strip()),
                "secs": round(time.time() - t0, 1), "reply": txt.strip()[:60]}
    except urllib.error.HTTPError as e:
        return {"name": name, "model": model, "ok": False,
                "secs": round(time.time() - t0, 1), "status": e.code,
                "error": e.read()[:300].decode("utf-8", "ignore")}
    except Exception as e:
        return {"name": name, "model": model, "ok": False,
                "secs": round(time.time() - t0, 1), "error": f"{type(e).__name__}: {e}"}


out = []
raw = os.environ.get("LLM_POOL", "").strip()
pool_entries = []
if raw:
    try:
        pool_entries = json.loads(raw)
        for i, it in enumerate(pool_entries):
            # 名字里带上型号：只暴露模型名，不含 key，看结果才知道是哪一条满了
            out.append(probe(f"pool#{i + 1} {it.get('model', '')}",
                             it.get("base", ""), it.get("model", ""), it.get("key", "")))
    except Exception as e:
        out.append({"name": "LLM_POOL", "ok": False, "error": f"解析失败：{e}"})
else:
    out.append({"name": "LLM_POOL", "ok": False, "error": "secret 为空"})

# 某个厂商挂了，往往只是那个型号在拥塞（Gemini 的 503 就是按型号算的）。
# 用池里已有的同厂商 key 顺手把备选型号也试一遍，不用再多配 secret。
# 已剔除 gemini-3.3-flash：实测 404 模型不存在，探一次白等
GEMINI_ALT = ["gemini-3.6-flash", "gemini-3.8-flash",
              "gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-flash-latest"]
for it in pool_entries:
    if "generativelanguage.googleapis.com" in str(it.get("base", "")):
        for m in GEMINI_ALT:
            out.append(probe("gemini-alt", it.get("base", ""), m, it.get("key", "")))
        break

# 免密钥兜底通道也探一下，确认 runner 能直连
out.append(probe("free:pollinations", "https://text.pollinations.ai/openai", "openai-fast", "", json_mode=False))

print(json.dumps({"when": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "results": out}, ensure_ascii=False, indent=2))
