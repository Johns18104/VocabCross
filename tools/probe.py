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
            "temperature": 0, "max_tokens": 20}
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
if raw:
    try:
        for i, it in enumerate(json.loads(raw)):
            out.append(probe(f"pool#{i + 1}", it.get("base", ""), it.get("model", ""), it.get("key", "")))
    except Exception as e:
        out.append({"name": "LLM_POOL", "ok": False, "error": f"解析失败：{e}"})
else:
    out.append({"name": "LLM_POOL", "ok": False, "error": "secret 为空"})

# 免密钥兜底通道也探一下，确认 runner 能直连
out.append(probe("free:pollinations", "https://text.pollinations.ai/openai", "openai-fast", "", json_mode=False))

print(json.dumps({"when": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "results": out}, ensure_ascii=False, indent=2))
