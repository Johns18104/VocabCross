"""入库过滤：政治与敏感题材一律不进来，不给开关。

单独成一个模块，是为了让抓取（fetch.py）和清理旧库（tools/refilter.py）
用同一套规则——规则只写一份，改一次两边都生效。这个文件不依赖任何第三方库。
"""
import re


def wc(text):
    return len(re.findall(r"[A-Za-z][A-Za-z'-]*", text or ""))


# ---------------- 一般政治稿 ----------------
POLITICS = re.compile(
    r"\b(trump|biden|harris|obama|republican|democrat|senate|congress|election|"
    r"impeach|partisan|kremlin|putin|zelensk|netanyahu|parliament|referendum|"
    r"brexit|coup|sanctions|military strike|white house|gop|labour party|"
    r"conservative party|prime minister|president\'?s party)\b", re.I)
POLITICS_DENSITY = 0.004   # 每千词出现 4 次以上视为政治稿


def is_political(title, text):
    if POLITICS.search(title):
        return True
    n = wc(text) or 1
    return len(POLITICS.findall(text)) / n > POLITICS_DENSITY


# ---------------- 涉华/涉港台疆藏 ----------------
# 只看"谁在写中国的政治"，不看"科研里提到中国"。所以：
#  - 硬词（人名、党、事件）出现在标题就弃；正文命中 2 次以上也弃
#  - 地名（china / hong kong ...）只在标题且同标题带政治动作词时才弃，
#    这样「China's carbon emissions」这类环境经济稿不会被误杀
CN_POLITICS = re.compile(
    r"(xi jinping|jinping|\bccp\b|chinese communist|communist party of china|"
    r"tiananmen|falun gong|falun dafa|uyghur|xinjiang|tibet|dalai lama|"
    r"one china|taiwan independence|"
    r"hong kong (protest|democracy|national security law|extradition|activist)|"
    r"cultural revolution|red guards?|great leap forward|dissident)", re.I)
CN_PLACE = re.compile(r"\b(china|chinese|hong kong|taiwan|tibet|xinjiang|macau|macao|beijing)\b", re.I)
CN_ACT = re.compile(
    r"(policy|polic|party|government|official|activist|protest|crackdown|"
    r"human rights|independence|election|authorit|communist|regime|state media|"
    r"military|war)\b", re.I)
CN_HITS = 2


def is_cn_political(title, text):
    if CN_POLITICS.search(title):
        return True
    if len(CN_POLITICS.findall(text)) >= CN_HITS:
        return True
    return bool(CN_PLACE.search(title) and CN_ACT.search(title))


# ---------------- 敏感社会题材 ----------------
# 不做开关，一律不入库。宁可少几篇，也不要阅读时被这些话题打断。
SENSITIVE = re.compile(
    r"\b(lgbt\w*|gay|lesbian|transgender|queer|intersex|same-sex|"
    r"abortion\w*|"
    r"mass shooting|school shooting|gun control|gun laws?|"
    r"racis\w+|racial slur|white suprem\w+|apartheid|ethnic cleansing|genocide|"
    r"rape|raped|rapist|sexual assault|sexual abuse|child abuse|"
    r"jihad\w*|islamist\w*|sectarian|blasphemy|sharia)\b",
    re.I)
SENSITIVE_HITS = 2


def is_sensitive(title, text):
    if SENSITIVE.search(title):
        return True
    return len(SENSITIVE.findall(text)) >= SENSITIVE_HITS


def block_reason(title, text):
    """命中原因，给日志和清理脚本看得懂的一句话；没命中返回空串。"""
    if is_political(title, text):
        return "政治稿"
    if is_cn_political(title, text):
        return "涉华政治"
    if is_sensitive(title, text):
        return "敏感题材"
    return ""


def is_blocked(title, text):
    return bool(block_reason(title, text))
