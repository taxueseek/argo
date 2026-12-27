#!/usr/bin/env python3
"""semantic_classifier.py — 零依赖离线多原型语义分类器（日常域兜底 / 深度研究专题 / 广泛研究预设）。

设计原则（第一性原理 + 自明性 + 零泄漏）：
1. 零外部依赖、纯内存计算、单次查询 < 0.3ms、完全确定性；
2. 原型语料仅由通用领域本体词 + config.yaml 既有域描述动态派生，不写死特定实体名或测试例词；
3. 词法特征结合中文双字/三字切片与英文词/4字符词干，天然泛化同义与口语表达；
4. 严格「阈值 + 领先边际（margin）」双门控，宁可保守回退通用，也不做低置信误抢；
5. 每次判定都输出可审计的 top_candidates、margin 与贡献词 matched_terms。
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_WORD_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.\-+]*")

_STOP_TOKENS = frozenset({
    "的", "了", "吗", "呢", "吧", "啊", "呀", "在", "是", "有", "和", "与", "及",
    "把", "被", "让", "给", "对", "为", "从", "到", "上", "下", "里", "中", "个",
    "这", "那", "哪", "么", "很", "更", "最", "都", "也", "就", "还", "会", "能",
    "可以", "怎么", "如何", "什么", "为什么", "多少", "有没有", "一下", "帮我",
    "the", "and", "for", "with", "from", "that", "this", "what", "how", "why",
    "are", "was", "were", "can", "will", "about", "into", "over", "under",
})


def extract_semantic_tokens(text: str) -> list[str]:
    """提取多语语义特征：中文双字/三字切片（仅单字词才发单字，避免单字跨领域噪音）+ 英文词与 4-char 词干。"""
    if not text:
        return []
    tokens: list[str] = []
    for m in _CJK_RUN_RE.finditer(text):
        run = m.group(0)
        n = len(run)
        if n == 1:
            if run not in _STOP_TOKENS:
                tokens.append(run)
            continue
        for i in range(n - 1):
            bg = run[i:i + 2]
            if bg not in _STOP_TOKENS:
                tokens.append(bg)
                tokens.append(bg)
        for i in range(n - 2):
            tokens.append(run[i:i + 3])
    for m in _ASCII_WORD_RE.finditer(text.lower()):
        w = m.group(0).strip(".-_+")
        if len(w) < 2 or w in _STOP_TOKENS or w.isdigit():
            continue
        tokens.append(w)
        tokens.append(w)
        if len(w) >= 5 and w.isalpha():
            tokens.append("pre:" + w[:4])
    return tokens


class PrototypeClassifier:
    """轻量 TF-IDF 多原型余弦分类器（支持阈值 + 边际双门控与贡献词自明解释）。"""

    def __init__(self, prototypes: dict[str, list[str]]) -> None:
        self._labels: list[str] = list(prototypes.keys())
        self._idf: dict[str, float] = {}
        self._vectors: dict[str, dict[str, float]] = {}
        self._norms: dict[str, float] = {}
        self._fit(prototypes)

    def _fit(self, prototypes: dict[str, list[str]]) -> None:
        doc_tokens: dict[str, list[str]] = {}
        df: Counter[str] = Counter()
        for label, texts in prototypes.items():
            toks: list[str] = []
            for t in texts:
                toks.extend(extract_semantic_tokens(t))
            doc_tokens[label] = toks
            for tok in set(toks):
                df[tok] += 1
        n_docs = max(len(doc_tokens), 1)
        for tok, count in df.items():
            self._idf[tok] = math.log((n_docs + 1.0) / (count + 1.0)) + 1.0
        for label, toks in doc_tokens.items():
            tf = Counter(toks)
            vec: dict[str, float] = {}
            for tok, cnt in tf.items():
                vec[tok] = (1.0 + math.log(cnt)) * self._idf[tok]
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            self._vectors[label] = vec
            self._norms[label] = norm

    def classify(
        self,
        query: str,
        *,
        min_score: float = 0.16,
        min_margin: float = 0.02,
        allowed_labels: set[str] | None = None,
        vetoed_labels: set[str] | None = None,
        top_k: int = 3,
    ) -> dict[str, Any]:
        """对查询进行语义打分，返回带自明依据的结构化判定。"""
        toks = extract_semantic_tokens(query)
        if not toks:
            return {
                "label": None,
                "best_candidate": None,
                "score": 0.0,
                "margin": 0.0,
                "top_candidates": [],
                "matched_terms": [],
                "passed_gate": False,
            }
        tf = Counter(toks)
        q_vec: dict[str, float] = {}
        for tok, cnt in tf.items():
            idf = self._idf.get(tok)
            if idf is not None:
                q_vec[tok] = (1.0 + math.log(cnt)) * idf
        if not q_vec:
            return {
                "label": None,
                "best_candidate": None,
                "score": 0.0,
                "margin": 0.0,
                "top_candidates": [],
                "matched_terms": [],
                "passed_gate": False,
            }
        q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0

        scored: list[tuple[str, float, list[tuple[str, float]]]] = []
        for label in self._labels:
            if allowed_labels is not None and label not in allowed_labels:
                continue
            if vetoed_labels is not None and label in vetoed_labels:
                continue
            p_vec = self._vectors[label]
            dot = 0.0
            contrib: list[tuple[str, float]] = []
            for tok, qv in q_vec.items():
                pv = p_vec.get(tok)
                if pv is not None:
                    prod = qv * pv
                    dot += prod
                    if not tok.startswith("pre:") and len(tok) >= 2:
                        contrib.append((tok, prod))
            if dot > 0.0:
                sim = dot / (q_norm * self._norms[label])
                scored.append((label, sim, contrib))

        if not scored:
            return {
                "label": None,
                "best_candidate": None,
                "score": 0.0,
                "margin": 0.0,
                "top_candidates": [],
                "matched_terms": [],
                "passed_gate": False,
            }
        scored.sort(key=lambda x: x[1], reverse=True)
        best_label, best_score, best_contrib = scored[0]
        second_score = scored[1][1] if len(scored) > 1 else 0.0
        margin = best_score - second_score
        best_contrib.sort(key=lambda x: x[1], reverse=True)
        matched_terms = [t for t, _ in best_contrib[:5]]
        passed = best_score >= min_score and margin >= min_margin
        return {
            "label": best_label if passed else None,
            "best_candidate": best_label,
            "score": round(best_score, 4),
            "margin": round(margin, 4),
            "top_candidates": [
                {"label": lb, "score": round(sc, 4)} for lb, sc, _ in scored[:top_k]
            ],
            "matched_terms": matched_terms,
            "passed_gate": passed,
        }


# ── 1. 日常搜索通用领域本体（叠加 config.yaml 域描述，不绑定具体个案）───────────
_DAILY_DOMAIN_BASE: dict[str, list[str]] = {
    "medical": [
        "用药 吃药 服药 处方药 药物相互作用 一起吃 同时服用 禁忌 副作用 不良反应 剂量 用量 说明书",
        "临床 患者 疾病 症状 诊断 治疗 慢性病 抗生素 疫苗 手术 医院 医生 药理 疗效 感冒 发烧 退烧 咳嗽 头痛 消炎 止痛",
        "medicine drug dosage side effects adverse reaction interaction symptoms clinical treatment patient",
    ],
    "legal": [
        "法律 法规 法条 司法解释 刑法 民法 劳动法 合同法 公司法 侵权 违约 赔偿 经济补偿 索赔",
        "起诉 诉讼 仲裁 劳动仲裁 辞退 维权 法院 判决 判例 律师 合法 违法 刑事责任 民事纠纷 认定标准",
        "law legal statute contract breach lawsuit litigation arbitration compensation liability court",
    ],
    "fund_query": [
        "基金 指数基金 公募基金 私募基金 宽基 债基 货基 定投 净值 费率 管理费 托管费 申购 赎回 分红 持仓 基金经理",
        "mutual fund index fund etf nav expense ratio dividend portfolio",
    ],
    "ai_model": [
        "大模型 语言模型 收费标准 定价 计费 费用 每百万 token 输入 输出 上下文窗口 多模态 视觉 免费额度",
        "llm api pricing cost billing per million tokens context window multimodal model capabilities",
    ],
    "video": [
        "视频 教学视频 视频教学 视频教程 视频讲解 演示视频 实操视频 看视频 找视频 频道 公开课 网课 播放",
        "video tutorial channel walkthrough course demo screencast",
    ],
    "academic": [
        "论文 学术 文献 综述 实证研究 理论 临床试验 循证 机理 机制研究 实验结果 消融实验 预印本 期刊 顶会 引用 同行评议",
        "research paper literature survey empirical clinical trial mechanism ablation preprint citation arxiv doi",
    ],
    "dataset_search": [
        "数据集 开放数据 公开数据集 训练集 评测集 标注数据 语料库 下载 样本库",
        "open dataset benchmark corpus training data labeled dataset download csv parquet",
    ],
    "security_search": [
        "安全漏洞 高危漏洞 漏洞修复 补丁 安全公告 远程代码执行 提权 注入 应急响应 攻防",
        "security vulnerability exploit patch advisory cve mitigation zero-day",
    ],
    "package_intel": [
        "软件包 依赖包 最新版本号 版本历史 发布时间 弃用 升级 兼容性 更新日志",
        "package registry latest version release notes changelog deprecation dependencies",
    ],
    "futures_market": [
        "期货 商品期货 主力合约 期货交割 期货持仓 期货行情 大宗商品合约 沪铜 沪铝 螺纹钢",
        "commodity futures contract open interest crude oil futures gold futures",
    ],
    "fx_query": [
        "汇率 外汇 牌价 中间价 结汇 购汇 货币兑换 升值 贬值 央行汇率",
        "exchange rate forex currency conversion central bank fx",
    ],
    "macro_data": [
        "经济增长率 通胀率 通货膨胀 失业率 就业率 国民经济统计 贸易统计 宏观经济指标 央行利率",
        "macroeconomic gdp inflation unemployment statistics central bank interest rate",
    ],
    "weather_query": [
        "天气 天气预报 降雨 下雨 降雪 气温 温度 湿度 刮风 台风 气象预警 带伞 穿衣",
        "weather forecast rain temperature humidity storm wind precipitation",
    ],
    "air_quality": [
        "空气质量 空气污染 空气指数 雾霾 沙尘暴 臭氧 细颗粒物 pm2.5 pm10 aqi",
        "air quality index aqi pm2.5 smog pollution",
    ],
    "news_realtime": [
        "重大新闻 热点新闻 头条新闻 最新消息 最新进展 国内外新闻 突发事件 今日要闻 时政",
        "breaking news latest headlines today major events current affairs",
    ],
    "chinese_tech_deep": [
        "编程语言 源码 底层原理 架构设计 性能优化 并发 内存管理 容器 排查日志 报错 调试 工程实践 前端 后端 写代码 对比",
        "programming language internals architecture performance concurrency debugging engineering",
    ],
    "chinese_general": [
        "旅游 攻略 路线 自驾 美食 菜谱 推荐 日常生活 百科 常识 购物 穿搭 装修 育儿 心理 照片修复 生活技巧 故事 娱乐",
        "travel guide recipe lifestyle general knowledge shopping tips daily life",
    ],
}

# ── 2. 深度研究专题通用本体（与 TOPIC_PROFILES 键严格一致）───────────────────────
_RESEARCH_TOPIC_PROTOTYPES: dict[str, list[str]] = {
    "industry": [
        "行业研究 产业链 供应链 上下游 核心零部件 商业化 商业闭环 市场规模 竞争格局 产能 产能布局 良率 量产 装车",
        "出海 关税 壁垒 国产替代 国产化率 渗透率 毛利 成本结构 渠道 行业痛点 龙头企业 设备厂商 赛道 盈利周期 利用率 经济",
        "industry analysis value chain supply chain market size commercialization competitive landscape capacity localization",
    ],
    "academic": [
        "论文 学术 文献 综述 实证研究 循证 临床试验 临床证据 临床疗效 生物相容性 机理 理论分析 消融 实验进展 预印本 期刊 复现",
        "academic paper literature review systematic review clinical trial efficacy mechanism empirical study reproducibility arxiv",
    ],
    "finance": [
        "财报 年报 季报 业绩拆解 营收 毛利率 净利润 估值 估值测算 现金流 单店模型 复购率 一致预期 目标价 券商研报 财务分析 金融科技 支付 银行 合规 监管",
        "earnings report annual report financial analysis valuation revenue margin guidance equity research fintech payment banking compliance regulation",
    ],
    "investment": [
        "投资 资产配置 股息 红利 策略回测 历史回撤 收益风险 债券 可转债 黄金 央行购金 实际利率 利率周期 宏观流动性 楼市 消费 仓位",
        "investment portfolio allocation dividend yield macro liquidity interest rates bonds gold drawdown backtest",
    ],
    "ai": [
        "大模型 语言模型 多智能体 智能体 推理引擎 推理能力 多模态 检索增强 微调 量化 端侧模型 协议 上下文 提示词 模型评测",
        "large language model llm agent inference quantization multimodal rag fine-tuning benchmark",
    ],
    "tech": [
        "系统架构 架构设计 架构取舍 性能基准 吞吐 延迟 并发 锁竞争 调优 内存管理 冷启动 沙箱 隔离 数据库 数仓 分布式",
        "云原生 可观测性 微服务 单体架构 异步 协议 内核 编译 迁移成本 生产实践 踩坑 局限 底层实现原理",
        "software architecture distributed systems database concurrency latency throughput benchmark runtime kernel cloud native",
    ],
    "social": [
        "口碑 舆情 用户评价 真实反馈 槽点 吐槽 避坑 体验分享 车主反馈 网友热议 情绪倾向 满意度 社区讨论",
        "user reviews sentiment feedback complaints community discussion word of mouth",
    ],
    "tool": [
        "效率工具 个人知识库 工作流 迁移体验 插件 自动化 笔记软件 生产力工具 协作工具 工具选型",
        "productivity tool knowledge base workflow automation plugin migration",
    ],
    "internet": [
        "互联网 平台经济 电商 直播 转化率 抽佣 外卖 补贴 骑手 商家 用户增长 留存 商业模式 投放 广告变现 内容生态 流量",
        "internet platform e-commerce livestreaming monetization marketplace retention user growth roi",
    ],
}

# ── 3. 广泛研究 MECE 预设通用本体（含显式 general 对抗原型）─────────────────────
_WIDE_PRESET_PROTOTYPES: dict[str, list[str]] = {
    "industry": [
        "行业研究 产业链 供应链 上下游 市场规模 竞争格局 商业模式 商业闭环 商业化 盈利周期 利用率 毛利结构 渠道变革",
        "出海 关税壁垒 产能布局 国产替代 零部件 成本拆解 行业痛点 龙头企业 赛道 商业前景 量产",
        "industry analysis market size value chain supply chain commercialization unit economics gross margin competitive landscape",
    ],
    "academic": [
        "论文 学术 文献 综述 实证研究 循证研究 临床试验 临床落地 临床争议 诊断 药物 靶向 机理 理论与实验",
        "实验进展 模型理论 长序列建模 均衡 复现争议 消融 开放问题 科研进展",
        "academic survey literature review empirical study clinical evidence trial mechanism experiment reproducibility benchmark",
    ],
    "tech": [
        "架构原理 架构设计 性能基准 性能开销 延迟 吞吐 高并发 数仓 内存管理 冷启动 隔离 沙箱 迁移成本 踩坑 局限",
        "生产实践 技术选型 云原生 可观测性 边缘计算 插件 异步 并发设计 分布式 数据库 存储引擎 协议 底层实现",
        "architecture design performance benchmark latency throughput concurrency memory management cloud native migration pitfalls",
    ],
    "general": [
        "政策演变 社会争议 公共政策 社会影响 劳动力 就业 岗位 退休 办公模式 管理分歧 工作制 试点 反对声音",
        "地缘政治 国际局势 航运 全球通胀 传导路径 资本市场 财政 债务 版权 诉讼 判例 权益博弈 税收政策 监管 财富管理",
        "public policy geopolitics society regulation labor market lawsuit taxation macroeconomic controversy global impact",
    ],
}

_DAILY_CLASSIFIER: PrototypeClassifier | None = None
_DAILY_CLASSIFIER_STAMP: float | None = None
_RESEARCH_CLASSIFIER: PrototypeClassifier | None = None
_WIDE_CLASSIFIER: PrototypeClassifier | None = None


def _build_daily_prototypes() -> dict[str, list[str]]:
    """合并通用本体与 config.yaml 域描述，使日常语义兜底自动跟随配置演进。"""
    merged: dict[str, list[str]] = {k: list(v) for k, v in _DAILY_DOMAIN_BASE.items()}
    try:
        from config import get_domains
        for d in get_domains():
            name = str(d.get("name") or "")
            if name in merged:
                desc = str(d.get("desc") or "").strip()
                if desc:
                    merged[name].append(desc)
    except ImportError:
        pass
    return merged


def _get_daily_classifier() -> PrototypeClassifier:
    global _DAILY_CLASSIFIER, _DAILY_CLASSIFIER_STAMP
    try:
        from config import config_stamp
        stamp: float | None = config_stamp()
    except Exception:
        stamp = None
    if _DAILY_CLASSIFIER is None or _DAILY_CLASSIFIER_STAMP != stamp:
        _DAILY_CLASSIFIER = PrototypeClassifier(_build_daily_prototypes())
        _DAILY_CLASSIFIER_STAMP = stamp
    return _DAILY_CLASSIFIER


def _get_research_classifier() -> PrototypeClassifier:
    global _RESEARCH_CLASSIFIER
    if _RESEARCH_CLASSIFIER is None:
        _RESEARCH_CLASSIFIER = PrototypeClassifier(_RESEARCH_TOPIC_PROTOTYPES)
    return _RESEARCH_CLASSIFIER


def _get_wide_classifier() -> PrototypeClassifier:
    global _WIDE_CLASSIFIER
    if _WIDE_CLASSIFIER is None:
        _WIDE_CLASSIFIER = PrototypeClassifier(_WIDE_PRESET_PROTOTYPES)
    return _WIDE_CLASSIFIER


# 「发布时间 / release notes」是产品与软件包共用的事件词，不能单独证明包情报。
# 只有包生态、依赖或版本语境才放行；显式正则与 --engine 不受影响。
_PACKAGE_RELEASE_EVENT_RE = re.compile(
    r"发布(?:时间|日期)|何时发布|什么时候发布|release\s+(?:date|notes)", re.I
)
_PACKAGE_OBJECT_CONTEXT_RE = re.compile(
    r"软件包|依赖包|包管理器|npm|pypi|\bpip\b|cargo|crates\.io|maven|gradle|nuget|"
    r"\bpackage\b|\bdependencies?\b|\bregistry\b|deprecat\w*|"
    r"version|版本|弃用",
    re.I,
)


def _package_semantic_context_ok(query: str) -> bool:
    return not _PACKAGE_RELEASE_EVENT_RE.search(query) or bool(
        _PACKAGE_OBJECT_CONTEXT_RE.search(query)
    )


_UNAMBIGUOUS_SINGLE_TERMS: dict[str, frozenset[str]] = {
    "weather_query": frozenset({"带伞", "暴雨", "雷阵雨", "台风", "降雪", "降雨", "降温", "刮风"}),
    "air_quality": frozenset({"雾霾", "沙尘暴", "pm2.5", "pm10", "aqi"}),
    "legal": frozenset({"起诉", "维权", "仲裁", "违约", "索赔", "判例", "诉讼"}),
    "medical": frozenset({"退烧", "处方药", "不良反应", "副作用", "禁忌", "抗生素"}),
}


def classify_daily_domain(
    query: str,
    *,
    primary_lang: str | None = None,
    vetoed_domains: set[str] | None = None,
    min_score: float = 0.16,
    min_margin: float = 0.03,
    min_terms: int = 2,
) -> dict[str, Any]:
    """日常搜索语义域兜底分类（仅在正则落入 catch-all 时调用）。

    双路径自明门控：
    - 多词路径：至少 2 个独立贡献词且 score >= min_score、margin >= min_margin；
    - 单专指词路径：仅当命中该域显式声明的零歧义领域词（如「带伞」「雾霾」「维权」「起诉」）
      且 score >= 0.105、margin >= 0.08 时放行，严防泛词（公司/设计/价格/空气）误抢。
    """
    vetoed = set(vetoed_domains or ())
    if primary_lang and primary_lang not in ("zh", "mixed", "other"):
        vetoed.update({"chinese_general", "chinese_tech_deep", "medical"})
    clf = _get_daily_classifier()
    res = clf.classify(
        query,
        min_score=min(min_score, 0.105),
        min_margin=min(min_margin, 0.03),
        vetoed_labels=vetoed or None,
    )
    lbl = res.get("label")
    terms = list(res.get("matched_terms") or [])
    score = float(res.get("score") or 0.0)
    margin = float(res.get("margin") or 0.0)
    multi_ok = len(terms) >= min_terms and score >= min_score and margin >= min_margin
    unambiguous_set = _UNAMBIGUOUS_SINGLE_TERMS.get(str(lbl or ""), frozenset())
    single_strong_ok = (
        bool(unambiguous_set)
        and any(t in unambiguous_set for t in terms)
        and score >= 0.105
        and margin >= 0.08
    )
    package_context_ok = lbl != "package_intel" or _package_semantic_context_ok(query)
    if lbl == "chinese_general" or not package_context_ok or not (multi_ok or single_strong_ok):
        res["label"] = None
        res["passed_gate"] = False
    else:
        res["passed_gate"] = True
    return res


def classify_research_topic(
    query: str,
    *,
    min_score: float = 0.12,
    min_margin: float = 0.012,
) -> dict[str, Any]:
    """深度研究专题语义分类（作为规则触发词的泛化兜底）。"""
    return _get_research_classifier().classify(
        query,
        min_score=min_score,
        min_margin=min_margin,
    )


def classify_wide_preset(
    query: str,
    *,
    min_score: float = 0.11,
    min_margin: float = 0.01,
) -> dict[str, Any]:
    """广泛研究 MECE 预设语义分类（显式包含 general 原型对抗误归类）。"""
    return _get_wide_classifier().classify(
        query,
        min_score=min_score,
        min_margin=min_margin,
    )
