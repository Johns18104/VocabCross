# VocabCross 观词渡

每天一篇外刊的精读工具。这个仓库包含抓取流水线、文章库和前端。

```
vocabcross/
├── fetch.py              抓取、过滤、难度标注
├── gen_quiz.py           读后自测题库生成（LLM）
├── lexicon.json          ECDICT 提取的考试词表
├── data/index.json       文章元数据（首页只读这个）
├── data/s/N.json         正文分片，每片 <350KB
├── data/q/               ��库分片 + 索引
├── web/                  前端，发布到 WorkBuddy 云的目录
└── .github/workflows/    每天 07:00 抓取 + 对新增文章出题
```

单文件一律压在 GitHub contents API 的 1MB 返回上限以内，所以文章库拆成
「元数据 + 正文分片」，前端按需懒加载。

## 出题需要配一个 key

`gen_quiz.py` 走 OpenAI 兼容协议，默认智谱 GLM-4-Flash（免费）。在仓库
Settings → Secrets and variables → Actions 里加：

- Secret `LLM_KEY`：你的 API key（不配就一直跳过出题，抓取不受影响）
- 可选 Variable `LLM_BASE` / `LLM_MODEL`：换别的兼容服务（Groq、DeepSeek、Ollama）

题目一次生成、全用户共享，运行时零调用成本。

`tools/` 里是建库时用过的一次性脚本，留档备查，不参与日常流程。

## 为什么抓取要放到 GitHub

抓取源（The Conversation、VOA、Global Voices）在中国大陆网络下会被 DNS 污染和连接重置，本机和境内云服务器都抓不到。GitHub Actions 的节点在境外，可以稳定访问。所以抓取放这里：Actions 跑完把结果 commit 回仓库，应用再从 `api.github.com` 读（这个域名境内可达）。

## 稿源与授权

| 源 | 授权 | 处理方式 |
|---|---|---|
| [The Conversation](https://theconversation.com) | CC BY-ND 4.0 | 全文入库，**不节选、不改写**（ND 条款要求） |
| [VOA Learning English](https://learningenglish.voanews.com) | 美国政府作品，公共领域 | 全文入库 |
| [Global Voices](https://globalvoices.org) | CC BY 3.0 | 全文入库，可节选 |
| [Our World in Data](https://ourworldindata.org) | CC BY 4.0 | 全文入库，可节选 |
| [NASA Science](https://science.nasa.gov) | 美国政府作品，公共领域 | 全文入库，可节选 |

付费刊（The Economist、Aeon、Nautilus、Quanta）**只存标题、导语和外链**（`links` 字段），不存正文。

每篇文章都必须带 `authors`、`source`、`license`、`license_url`、原文 `url`，缺一不可。正文不做同义改写，只做段落清洗。

## 难度标注

不用 Flesch 公式拍板，用**考试词表覆盖率**：正文里有多少比例的单词落在 CET-4/6、考研、雅思词表内。

| 覆盖率 | 等级 | 含义 |
|---|---|---|
| ≥ 93% | B1 | 生词率约 5%，句子短 |
| ≥ 88.5% | B2 | 生词率 8–10%，六级/雅思 6.0 水平 |
| < 88.5% | C1 | 生词率 12%+，雅思 7 分以上 |

`lexicon.json` 是从 [ECDICT](https://github.com/skywind3000/ECDICT)（MIT 授权）提取的词表，43,342 个词，14,198 个带考试标签。位掩码：1=cet4 2=cet6 4=考研 8=雅思 16=托福 32=GRE。

## 定时任务

`.github/workflows/daily.yml`，每天 UTC 23:00（北京时间 07:00）跑一次，抓完自动 commit。

手动跑：仓库 Actions 页 → daily-feed → Run workflow，可以填本次最多新增几篇。

本地跑：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python fetch.py
```

环境变量：`MAX_NEW_PER_RUN`（单次新增上限，默认 40）、`MAX_ARTICLES`（库容量，默认 400）。

## 输出格式

```json
{
  "generated_at": "2026-12-08T18:20:00",
  "articles": [
    {
      "id": "7f9da95028",
      "title": "...",
      "source": "The Conversation",
      "url": "https://theconversation.com/...",
      "authors": ["..."],
      "published": "2026-12-08",
      "license": "CC BY-ND 4.0",
      "license_url": "https://creativecommons.org/licenses/by-nd/4.0/",
      "topic": "社会",
      "cefr": "B2",
      "words": 802,
      "coverage": 0.92,
      "cet6_ratio": 0.253,
      "ielts_ratio": 0.313,
      "exam_tags": ["六级", "雅思"],
      "excerpt": false,
      "body": ["段落1", "段落2"]
    }
  ],
  "links": []
}
```

## 已知坑

- `trafilatura` 开 `favor_precision=True` 会丢掉行内超链接的文字，把 `has passed <a>a digital duty of care</a> bill that makes` 变成 `has passed makes`，句子读不通。必须用默认参数。
- 本机有 `HTTP_PROXY` 环境变量时会走代理，代理的分流规则不稳定，同一个站一会儿 502 一会儿 200。
- The Conversation 的分区 feed（`/us/technology/articles.atom` 等）路径未经证实，抓不到会静默跳过，主 feed 一定有效。
