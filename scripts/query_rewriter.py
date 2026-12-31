#!/usr/bin/env python3
"""query_rewriter.py — 查询改写引擎（v2.5 新增）"""
from __future__ import annotations
import re
from typing import Any
REWRITE_MAP: dict[tuple[str, str], str] = {
    ("苹果", "finance"): "Apple 公司 AAPL 股票行情",
    ("苹果", "tech"): "Apple 公司 iPhone Mac iOS",
    ("Python", "tech"): "Python 编程语言 异步 开发",
    ("Java", "tech"): "Java 编程语言 JDK Spring JVM",
    ("Rust", "tech"): "Rust 编程语言 所有权 并发",
    ("小米", "tech"): "小米科技 手机 MIUI HyperOS",
    ("小米", "auto"): "小米汽车 SU7",
    ("华为", "tech"): "华为技术 鸿蒙 5G 芯片 Mate",
    ("特斯拉", "auto"): "Tesla 电动汽车 Model FSD",
    ("蔚来", "auto"): "蔚来汽车 NIO 换电 ET5 ES6",
    ("理想", "auto"): "理想汽车 Li Auto 增程 L系列 MEGA",
    ("小鹏", "auto"): "小鹏汽车 XPeng P7 G6 智驾",
    ("芯片", "tech"): "半导体芯片 IC GPU 光刻机",
    ("Transformer", "tech"): "Transformer 模型 AI 深度学习 attention NLP",
    ("GPT", "tech"): "GPT 大语言模型 OpenAI ChatGPT GPT-4",
    ("RAG", "tech"): "RAG 检索增强生成 向量 embedding 知识库",
    ("Gemini", "tech"): "Google Gemini AI 大模型 多模态",
    ("Claude", "tech"): "Claude Anthropic AI 助手 大模型",
    ("Docker", "tech"): "Docker 容器化 镜像 compose Kubernetes 部署",
    ("Go", "tech"): "Go 编程语言 Golang 并发 goroutine channel",
    ("Redis", "tech"): "Redis 缓存数据库 内存 键值 持久化",
    ("Swift", "tech"): "Swift 编程语言 iOS macOS SwiftUI",
    ("Kotlin", "tech"): "Kotlin 编程语言 Android JVM JetBrains",
    ("Cursor", "tech"): "Cursor AI 代码编辑器 VSCode Composer",
    ("Notion", "tech"): "Notion 协作工具 笔记 数据库 模板",
    ("飞书", "tech"): "飞书 字节跳动 协作 OKR 文档",
    ("抖音", "tech"): "抖音 TikTok 短视频 直播 字节跳动",
    ("微信", "tech"): "微信 WeChat 小程序 公众号 支付 腾讯",
    ("Anthropic", "tech"): "Anthropic AI 公司 Claude 大模型",
    ("OpenAI", "tech"): "OpenAI AI 公司 GPT ChatGPT",
    ("茅台", "finance"): "贵州茅台 600519 白酒 股票行情",
    ("比特币", "finance"): "Bitcoin BTC 加密货币 区块链 挖矿",
    ("A股", "finance"): "A股市场 上证 深证 创业板 科创板",
    ("ETF", "finance"): "ETF 交易所交易基金 指数基金 净值",
    ("量化", "finance"): "量化投资 量化交易 对冲 因子 Alpha 回测",
    ("期权", "finance"): "期权 金融衍生品 认购 认沽 行权 波动率",
    ("基金", "finance"): "公募基金 私募基金 净值 回撤 基金经理",
    ("新能源", "auto"): "新能源汽车 电动车 充电桩 续航",
    ("新能源", "energy"): "新能源 光伏 风电 储能 碳中和",
    ("Swift", "finance"): "Swift 国际结算 银行 转账",
    ("Python", "nature"): "Python 蟒蛇 爬行动物 宠物",
    ("特斯拉", "science"): "尼古拉·特斯拉 交流电 发明 无线电",
}
BRAND_REWRITE: dict[str, str] = {"Apple": "Apple Inc 公司", "Amazon": "Amazon 电商 AWS", "小米": "小米科技 公司", "华为": "华为技术 公司", "特斯拉": "Tesla 公司", "字节": "字节跳动 ByteDance"}
_RE_CHINESE = re.compile(r"[\u4e00-\u9fff]")
_RE_ENGLISH_WORD = re.compile(r"\b[a-zA-Z]{2,}\b")
def _has_chinese(text: str) -> bool: return bool(_RE_CHINESE.search(text))
def _has_english(text: str) -> bool: return bool(_RE_ENGLISH_WORD.search(text))
def _extract_english_terms(text: str) -> list[str]:
    """提取英文术语（用于混合语言查询的拆分改写）。"""
    return [w.lower() for w in _RE_ENGLISH_WORD.findall(text) if len(w) > 2]
# ── 价格历史/比价意图的「中国行情口径」补全（2026-12-31，入口左移）──────────
#
# 为什么在入口补词而不是新增引擎：**没有可准入的中文比价/历史价源**，逐条实测——
#   慢慢买  robots.txt 为 `User-agent: * → Disallow: /`（全站禁抓，不可准入）
#   京东    p.3.cn 价格 JSON 端点从本机 SSL 不可达
#   什么值得买 search 返回 202 + 209B 反爬挑战
#   price-history.in 403；lsshouji / qiandu / bijia 三个中文比价站不可达
# 结论：新增引擎这条路走不通，能做的只有最左的形态补全——发生在路由与派发之前，
# 零新增网络依赖，且走既有 `rewrite` 阶段（默认开），改写经 `rewritten_query` 与
# `[改写]` 轨迹回显，用户可见可审计。
#
# 实测的失败形态：「<型号> 历史价格 比价」召回的是**境外**比价站（price-history.in
# 的 ₹ 报价、thepricer.org 的 $ 报价、refurbtrack 的 £ 报价），中国用户拿不到中国
# 渠道行情。
#
# 实测补词（8 条价格查询 x 3 次取中位，满分 5，判据为结果含中国渠道/币种口径）：
#   基线 29/40 → 补「京东 天猫 价格」40/40，**逐条无回退**。
# 关键在补词里**不含「多少钱」**：加了「多少钱」会把路由从 chinese_general
# 翻到 fact_check（wikipedia+anysearch 单源），实测出现 5→3 的回退（电视/戴森两条）。
# 这就是「最左」的意思——补词不改路由，只改派发查询。
_PRICE_INTENT_RE = re.compile(r"(历史价格|历史价|价格走势|比价|降价历史|最低价|买贵了|价格查询)")
# 行情口径词已存在则不重复补（幂等；用户自己写清了口径时不动）。
# **不得把「价格」放进这张表**：意图词「历史价格/价格走势」自带「价格」，放进来会让
# 触发词被自己的幂等守卫吃掉（2026-12-31 实测：8 条价格查询一条都不补）。
_PRICE_MARKET_PRESENT_RE = re.compile(r"(京东|天猫|淘宝|拼多多|苏宁|国行|到手价|官方价|多少钱)")
# 问的是比价工具/网站/插件本身：补行情词会把「工具查询」变成「行情查询」
_PRICE_META_RE = re.compile(r"(比价|历史价格|价格查询|价格走势).{0,8}(网站|网址|软件|插件|工具|app|APP|小程序|机器人|推荐|哪个|有哪些|怎么用|怎么用啊)")
_PRICE_MARKET_SUFFIX = "京东 天猫 价格"


def complete_price_market(query: str) -> dict[str, Any] | None:
    """价格历史/比价意图 → 补「中国行情口径」词；不补时返回 None。

    返回结构与 rewrite_query 一致（original/rewritten/confidence/reason/type），
    因此既有回显链路（result["rewritten_query"]、`[改写]` 轨迹）无需改动即可用。
    """
    q = (query or "").strip()
    if not q or len(q) > 60: return None
    if not _PRICE_INTENT_RE.search(q): return None
    if _PRICE_META_RE.search(q): return None
    if _PRICE_MARKET_PRESENT_RE.search(q): return None
    return {
        "original": query,
        "rewritten": f"{q} {_PRICE_MARKET_SUFFIX}",
        "confidence": 0.8,
        "type": "price_market",
        "reason": "价格历史/比价意图：补中国渠道行情口径词（无可用比价引擎，见 references/shopping-decision.md 第三节）",
    }


def rewrite_query(query: str, min_confidence: float = 0.7) -> dict[str, Any]:
    """改写查询，追加领域关键词以提升搜索质量。"""
    from clarify import AMBIGUOUS_TERMS, BRAND_COLLISIONS
    _price = complete_price_market(query)
    if _price is not None: return _price
    if len(query) > 60: return {"original": query, "rewritten": None, "confidence": 0.0, "reason": "长查询跳过改写（自带完整上下文）", "type": "direct"}
    if re.search(r"(公众号|微信文章|微信搜索|搜公众号|搜狗微信|mp\.weixin)", query or ""):
        # 平台限定的内容检索：「微信」在这里是来源约束而不是待消歧的品牌词。
        # 扩写成「微信 WeChat 小程序 公众号 支付 腾讯」会把主题词稀释成 1/8，
        # 公众号文章组被噪声门判低相关整组丢弃。
        return {"original": query, "rewritten": None, "confidence": 0.0, "reason": "公众号内容检索：平台已限定来源，不做品牌消歧扩写", "type": "direct"}
    try:
        from lang_detect import detect_language as _detect_lang
        _lang = _detect_lang(query); _is_zh = _lang in ("zh", "mixed") or (_lang not in ("ja", "ko") and re.search(r"[\u4e00-\u9fff]", query)); _skip_zh_expand = not _is_zh
    except ImportError:
        _skip_zh_expand = False
    understanding = None; disambig_source = query
    try:
        from query_understanding import _understand_cached as understand
        understanding = understand(query)
        if understanding.clean_query: disambig_source = understanding.clean_query
    except ImportError:
        pass  # query_understanding 不可用，退回原查询
    except Exception:
        pass  # query_understanding 不可用或返回异常：退回原查询，不阻断改写
    rewritten_parts: list[str] = []
    reasons: list[str] = []
    total_confidence = 0.0; match_count = 0; query_lower = disambig_source.lower()
    for term, info in AMBIGUOUS_TERMS.items():
        term_lower = term.lower()
        if term_lower not in query_lower and not (term.isascii() and re.search(r"\b" + re.escape(term) + r"\b", query, re.I)): continue
        if term.isascii() and re.search(r"\b" + re.escape(term) + r"[-.\s]?\d", query, re.I): continue
        best_domain = None; best_conf = 0.0; best_weight = 0.0
        for meaning in info["meanings"]:
            domain = meaning["domain"]; keywords = info.get("disambiguation_keywords", {}).get(domain, []); match_count_kw = sum(1 for kw in keywords if kw.lower() in query_lower); strong_bonus = 0.0; is_auto_signal = False
            if re.search(r"(SU7|Model\s*[SY3X]|ET5|ES6|ES8|P7|G6|G9|L\d|MEGA|AION|X9|FSD|充电桩|续航|换电)", query, re.I): is_auto_signal = True
            if re.search(r"(股价|财报|市值|基金|ETF|净值|涨跌|K线|分红|营收|利润|ROE|研报)", query): strong_bonus = 0.25
            elif is_auto_signal: strong_bonus = 0.35
            elif re.search(r"(论文|paper|arxiv|API|SDK|框架|库|编程|代码|编译|部署|开源|repo)", query, re.I): strong_bonus = 0.2
            elif domain == "energy" and re.search(r"(光伏|风电|储能|碳中和|太阳能|风能)", query): strong_bonus = 0.25
            if is_auto_signal and domain == "auto":
                strong_bonus = max(strong_bonus, 0.6)
                match_count_kw += 5  # 虚拟关键词匹配，确保 auto 域胜出
            weight = meaning["weight"] + match_count_kw * 0.12 + strong_bonus; conf = min(0.5 + match_count_kw * 0.22 + strong_bonus * 0.7, 0.95)
            if conf > best_conf or (conf == best_conf and weight > best_weight): best_domain = domain; best_conf = conf; best_weight = weight
        if best_domain and best_conf >= min_confidence:
            rewrite_key = (term, best_domain); append = REWRITE_MAP.get(rewrite_key)
            if append and not _skip_zh_expand: rewritten_parts.append(append); reasons.append(f"「{term}」→ {best_domain} 领域"); total_confidence += best_conf; match_count += 1
    lang = "en"
    try:
        from lang_detect import detect_language
        lang = detect_language(query)
    except ImportError:
        pass
    mixed_latin = _has_chinese(query) or lang not in ("en", "latin")
    if mixed_latin and _has_english(query):
        eng_terms = _extract_english_terms(query)
        technical = any(t in {"api", "sdk", "http", "json", "xml", "css", "html", "sql", "npm", "pip", "git", "ssh", "rest", "graphql", "grpc", "react", "vue", "node", "python", "java", "rust", "go", "docker", "kubernetes", "linux", "nginx", "redis", "async", "await", "thread", "process"} for t in eng_terms)
        if technical and match_count == 0:
            appended = " ".join(eng_terms); rewritten_parts.append(appended); reasons.append(f"混合语言拆分：{appended}")
            if not total_confidence: total_confidence = 0.6
            match_count += 1
    understanding_dict = understanding.to_dict() if understanding is not None else None
    if not rewritten_parts: return {"original": query, "rewritten": None, "confidence": 0.0, "reason": "无需改写", "type": "direct", "understanding": understanding_dict}
    avg_confidence = round(total_confidence / match_count, 2); append_str = _dedupe_append_words(query, rewritten_parts)
    if not append_str:
        if _skip_zh_expand: return {"original": query, "rewritten": None, "confidence": 0.0, "reason": "非中文查询追加词与原文重复，跳过改写", "type": "direct", "understanding": understanding_dict}
        append_str = " ".join(rewritten_parts)
    rewritten = query + " " + append_str
    return {"original": query, "rewritten": rewritten.strip(), "confidence": avg_confidence, "reason": "；".join(reasons), "type": "disambiguate", "understanding": understanding_dict}
def _dedupe_append_words(original: str, parts: list[str]) -> str:
    """追加词与原查询词级去重：已出现在原文里的词不再追加。"""
    import re as _re
    if not parts: return ""
    q_tokens = set(t.lower() for t in _re.findall(r"[\u4e00-\u9fff]+|[a-zA-Z0-9]+", original))
    kept: list[str] = []
    for part in parts:
        fresh = [w for w in part.split() if _re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]", "", w).lower() not in q_tokens]
        if fresh: kept.append(" ".join(fresh))
    return " ".join(kept)
if __name__ == "__main__":
    import json
    import sys
    tests = sys.argv[1:] if len(sys.argv) > 1 else ["苹果股价", "Python 吞苹果 兼容吗", "小米 su7 价格", "特斯拉 FSD 最新进展", "芯片 光刻机 ASML", "茅台财报 2025", "Transformer attention 机制论文", "量化 基金 回测 因子", "新能源 光伏 储能", "Rust 编程 入门"]
    for q in tests:
        result = rewrite_query(q)
        if result["rewritten"]: print(f"原始：{q}"); print(f"改写：{result['rewritten']}"); print(f"置信度：{result['confidence']} | {result['reason']}")
        else:
            print(f"原始：{q} → {result['reason']}")
        print()
