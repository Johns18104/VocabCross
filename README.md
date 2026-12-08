# VocabCross 观词渡

每天一篇外刊的精读工具。这个仓库包含抓取流水线、文章库和前端。

```
vocabcross/
├── fetch.py              抓取、过滤、难度标注
├── gen_quiz.py           读后自测题库生成（LLM）
├── lexicon.json          ECDICT 提取的考试词表
├── data/index.json       文章元数据（首页只读这个）
├── data/s/N.json         正文分片，每片 <350KB
├── data/q/               题库分片 + 索引
├── web/                  前端，发布到 WorkBuddy 云的目录
└── .github/workflows/    daily.yml 抓取（每天 07:00）/ quiz.yml 出题（每 2 小时）
```

单文件一律压在 GitHub contents API 的 1MB 返回上限以内，所以文章库拆成
「元数据 + 正文分片」，前端按需懒加载。

## 出题：怎么配模型

出题走「模型池 + 免费兜底」两层：

1. **模型池**（可选，推荐）：`LLM_POOL` 里放多个厂商的 key，按顺序用，一把额度用完自动换下一把
2. **免费通道**（默认兜底）：没配任何 key 时自动走免密钥服务（Pollinations，后端是 GPT-6 Luna），
   不用注册、不用填表

所以仓库开箱即用：**不配密钥也会出题**。免费通道的代价是慢（单次 8–15 秒）且额度很紧
（一个时间窗口只够一两篇），所以 `quiz.yml` 每 2 小时跑一小批，额度用完立刻停、
已生成的题目保留，下一轮接着出。想快就配模型池。

### 配模型池

Settings → Secrets and variables → Actions → New repository secret，
名字填 `LLM_POOL`，值是一个 JSON 数组：

```json
[
  {"base": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash", "key": "你的key"},
  {"base": "https://api.groq.com/openai/v1", "model": "llama-3.3-70b-versatile", "key": "你的key"},
  {"base": "https://api.deepseek.com/v1", "model": "deepseek-chat", "key": "你的key"}
]
```

常用厂商的 base 与模型名：

| 厂商 | base | 免费模型 |
|---|---|---|
| 智谱 | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash`（完全免费） |
| Groq | `https://api.groq.com/openai/v1` | `llama-3.3-70b-versatile` |
| 硅基流动 | `https://api.siliconflow.cn/v1` | `Qwen/Qwen2.5-7B-Instruct` |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat`（便宜，不免费） |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-2.0-flash` |

也可以只配一个：老的 `LLM_KEY` + `LLM_MODEL` + `LLM_BASE` 三个 Secret/Variable 仍然有效。
配了模型池后，出题会额外多做一道「答案唯一性」复核（免费通道不做，省额度）。

> key 只放 Secrets，不要写进代码或提交历史 —— 这个仓库是公开的。

### 阅读页也能现场出题

题库是按天慢慢攒的，刚抓进来的文章可能还没题。这时阅读页底部会出现「免费生成题目」，
点一下用免费通道现场生成当前用途的一套 5 题，结果存本地，下次不用重出。
用的是你自己网络的额度，和仓库那边互不影响。

### 题目质量怎么把关

生成后有两道硬约束：**依据句必须逐字出现在原文里**（本地做子串校验，对不上直接丢），
配了模型池时还会再跑一次独立调用判定答案是否唯一、有没有第二个选项也说得通。
少于 4 题的整套作废，下次重跑；连续失败 3 次的篇目自动跳过，不会堵住队列。
