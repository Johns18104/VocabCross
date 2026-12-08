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

## 内容过滤：什么不会进库

两条线，都写死在 `filters.py` 里，**没有开关**（`fetch.py` 和清理脚本共用同一份规则）：

- **政治稿**：选举、议会、制裁、军事这类；以及涉华/涉港台疆藏的政治报道。
  硬词（人名、党、事件）出现在标题就弃，正文命中 2 次以上也弃；
  地名只在「标题里有中国 + 标题里有政治动作词」时才弃——所以
  「China's carbon emissions fell 3%」这种环境稿不会被误杀。
- **敏感社会题材**：性少数、堕胎、枪击与控枪、种族、性暴力、宗教极端。标题命中即弃，正文命中 2 次以上弃。

规则收紧之后旧文章还在库里，所以改完规则要清一次：

```bash
python tools/refilter.py           # 先看会删哪些
python tools/refilter.py --apply   # 真删：索引、正文分片、对应题库一起清
```

## 前端有什么

首页按「用途 + 难度 + 阅读时长 + 题材配比」挑一组文章；阅读页支持划词查词、四色高亮、
生词本、论点卡，底部是读后自测。除这些还有：

- **收藏 / 稍后读**：阅读页点「收藏」，首页和 `/saved` 都能看到。库里只留 60 天，
  下架的旧收藏会标「已下架」，仍能跳原文。
- **接着读**：滚动位置自动记在本地，下次进同一篇直接回到原处，首页给出「接着上次」的入口。
- **生词导出**：Excel(CSV) / 墨墨词单 / 欧路 / Anki / Markdown。墨墨只导词形，释义由它自己匹配。

数据全在浏览器 localStorage（`er.*`），没有账号、不上传。设置页可以导出完整备份。

## 探测工具

`tools/probe.py` + `.github/workflows/probe.yml`：在 GitHub 的机器上逐个试模型池通道，
结果推到 `probe` 分支。本地挂代理、被墙、DNS 污染时，靠它判断「到底是我的网络问题还是对方挂了」。

## 打开一篇为什么这么快

一开始是 15 秒。原因不是模型也不是服务器，是分片太大 + 链路选错：

- 分片按 350KB 切，打开任意一篇都要整包下载 350KB。境内到 api.github.com 实测
  只有 20–40KB/s，一趟十三四秒。现在按 96KB 切（每片十来篇），同一带宽下约 3 秒。
- 前端现在同时向 jsDelivr（gcore 节点，境内 120KB/s 左右）和 api.github.com 发请求，
  谁先回用谁。**索引例外**：索引里写着分片路径，拿到旧索引就会去请求已经不存在的分片，
  所以索引是「CDN 先画、API 校准」两段式。
- 分片放在版本目录里（`data/s/<版本>/N.json`），路径随内容变，CDN 缓存过期这件事
  就与正确性无关了；push 之后 workflow 还会顺手 purge 一次。
- 正文没到之前先摆骨架（标题、难度、来源取自已加载的索引），不再是一行「正在载入正文…」。

## 全部文章

首页一次只配一组（三篇以内），库里一百多篇平时露不出来。`/all` 页面补上：筛题材、
筛难度、按长短或难易排、搜标题/来源、只看未读。纯前端过滤，数据早在 index.json 里，
不发额外请求。首页还有「换一组」，点了把候选池的扰动放大，换一批人推给你。
