#!/usr/bin/env python3
"""clifford_claims.py — Clifford 几何交互的口径级数值/极性主张抽取与张力度量（零外部依赖）。

从 clifford_interaction.py 拆出的主张分析层（防千行模块门禁），被 clifford_interaction 直接导入并复用。
"""
from __future__ import annotations

import re
from typing import Any

_STOPWORDS = frozenset({
    "is", "in", "on", "of", "to", "by", "as", "at", "an", "be", "or", "it", "we", "do", "no", "so", "up", "if",
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "can", "will", "about", "into", "more",
    "than", "also", "been", "being", "its", "their", "they", "them", "which",
    "when", "what", "where", "who", "how", "why", "all", "any", "each", "other",
    "some", "such", "only", "very", "just", "over", "under", "between", "after",
    "before", "during", "through", "using", "used", "based", "http", "https",
    "www", "com", "org", "net", "html", "pdf", "news", "report", "source", "s",
    "的", "了", "在", "是", "和", "与", "及", "对", "为", "中", "上", "下",
    "有", "不", "也", "就", "都", "而", "被", "将", "把", "等", "于", "或",
    "但", "并", "以", "由", "从", "到", "可", "能", "会", "这", "那", "其",
    "我们", "他们", "通过", "进行", "相关", "主要", "包括", "显示", "表示", "指出", "认为",
})

_LATIN_RE = re.compile(r"[a-z][a-z0-9_+-]{1,24}")
_CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]+")

def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 5 and word.endswith("ing"):
        return word[:-3]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    """双语特征词元：英文词干 + 中文整词（≤6字）与二字词元，过滤停用词。"""
    if not text:
        return []
    low = text.lower()
    tokens: list[str] = []
    for m in _LATIN_RE.findall(low):
        s = _stem(m)
        if s not in _STOPWORDS and m not in _STOPWORDS:
            tokens.append(s)
    for seq in _CJK_SEQ_RE.findall(text):
        if 2 <= len(seq) <= 6 and seq not in _STOPWORDS:
            tokens.append(seq)
        for i in range(len(seq) - 1):
            bg = seq[i:i + 2]
            if bg not in _STOPWORDS:
                tokens.append(bg)
    return tokens


def _track_text(row: dict[str, Any]) -> str:
    """轨道语义文本：只用去重后的 findings 与来源 claim（不拼 summary 模板与重复 title），防止重复计权。"""
    parts: list[str] = []
    seen_seg: list[str] = []

    def _add(txt: Any) -> None:
        s = str(txt or "").strip()
        if not s:
            return
        if any(s in prev for prev in seen_seg):
            return
        seen_seg.append(s)
        parts.append(s)

    for f in row.get("findings") or []:
        _add(f)
    for s in row.get("sources") or []:
        if isinstance(s, dict):
            claim = s.get("claim")
            if claim:
                _add(claim)
            else:
                _add(s.get("title"))
                _add(s.get("excerpt"))
    if not parts and row.get("summary"):
        _add(row.get("summary"))
    return " ".join(parts)




def _source_text(src: dict[str, Any]) -> str:
    return " ".join(str(src.get(k) or "") for k in ("title", "claim", "excerpt") if src.get(k))




DEFAULT_NUMERIC_DIVERGENCE = 0.25

_NUM_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![\d.])(?:\s*)"
    r"(亿美元|亿美金|亿元|亿人民币|万元|万人民币|万亿|个百分点|百万吨|万吨|吨|元|亿|万|千|倍|%|％|"
    r"Wh/kg|Wh/L|GWh|MWh|kWh|Wh|GW|MW|ms|毫秒|分钟|小时|秒|年|个|家|款|billion|million|bn|mn|tps|fps|tok/s)?",
    re.IGNORECASE,
)
_YEAR_FULL_RE = re.compile(r"(?<![\d.])((?:19|20)\d{2})\s*年?")
_YEAR_SHORT_RE = re.compile(r"(?<![\d.])([1-3]\d)\s*年")
_NEG_CUE_RE = re.compile(r"(并未|并非|未获|未能|尚未|没有|没|未|不|无|难以|否认|not\b|never\b|without\b|fail(?:ed|s)?\s+to)", re.IGNORECASE)

_POS_POLARITY_RE = re.compile(
    r"(领先|增长|上升|突破|优于|高于|支持|证实|成立|通过|盈利|正向|推荐|达标|落地|量产成功|"
    r"outperform|surpass|increase|growth|higher|confirmed|verified|beats|superior|profitab|succeed)",
    re.IGNORECASE,
)
_NEG_POLARITY_RE = re.compile(
    r"(下滑|下降|衰退|失败|落后|低于|驳斥|证伪|亏损|风险|不足|缺陷|推迟|延期|受阻|不及预期|"
    r"decline|decrease|drop|fail|lower|refute|falsif|loss|risk|delay|setback)",
    re.IGNORECASE,
)

_METRIC_TERMS: dict[str, tuple[str, ...]] = {
    "gross_margin": ("毛利率", "gross margin", "gross_margin"),
    "net_margin": ("净利率", "net margin", "net_margin"),
    "operating_margin": ("营业利润率", "operating margin"),
    "revenue": ("营收", "营业收入", "销售额", "revenue"),
    "net_profit": ("净利润", "归母净利", "净利", "net profit", "net income"),
    "market_size": ("市场规模", "市场空间", "market size"),
    "market_share": ("市场份额", "市占率", "market share"),
    "penetration": ("渗透率", "penetration"),
    "growth_rate": ("同比增速", "同比增长", "增速", "cagr", "yoy", "growth rate"),
    "capacity": ("产能", "capacity"),
    "shipment": ("出货量", "交付量", "销量", "shipment", "deliveries"),
    "cost": ("成本", "cost"),
    "price": ("价格", "单价", "售价", "报价", "price"),
    "yield": ("良率", "yield"),
    "latency": ("延迟", "延时", "时延", "latency"),
    "throughput": ("吞吐量", "吞吐", "throughput"),
    "accuracy": ("准确率", "精度", "top-1", "accuracy"),
    "params": ("参数量", "参数规模", "parameters", "params"),
    "energy_density": ("能量密度", "energy density"),
    "cycle_life": ("循环寿命", "cycle life"),
    "capex": ("资本开支", "资本支出", "capex", "投资金额", "投资额"),
    "funding": ("融资", "估值", "funding", "valuation"),
}
_ALL_METRIC_WORDS = {w for terms in _METRIC_TERMS.values() for w in terms if re.search(r"[\u4e00-\u9fff]", w)}

_UNIT_MAP: dict[str, tuple[str, float]] = {
    "%": ("pct", 1.0), "％": ("pct", 1.0), "个百分点": ("pct", 1.0),
    "倍": ("ratio", 1.0),
    "gwh": ("energy_mwh", 1000.0), "mwh": ("energy_mwh", 1.0), "kwh": ("energy_kwh", 1.0), "wh": ("energy_kwh", 0.001),
    "gw": ("power_mw", 1000.0), "mw": ("power_mw", 1.0), "wh/kg": ("energy_density_whkg", 1.0), "wh/l": ("energy_density_whl", 1.0),
    "ms": ("time_ms", 1.0), "毫秒": ("time_ms", 1.0), "秒": ("time_ms", 1000.0),
    "分钟": ("time_min", 1.0), "小时": ("time_hr", 1.0),
    "tps": ("rate_tps", 1.0), "fps": ("rate_tps", 1.0), "tok/s": ("rate_tps", 1.0),
    "吨": ("mass_ton", 1.0), "万吨": ("mass_ton", 1e4), "百万吨": ("mass_ton", 1e6),
}

_FORECAST_CUES = ("预计", "预测", "有望达", "有望达到", "预期将达", "forecast", "predict", "projected", "expected to")
_TARGET_CUES = ("目标", "规划", "计划", "target", "plan to", "aim to")


def _extract_period(text: str) -> str:
    m = _YEAR_FULL_RE.search(text)
    if m:
        return m.group(1)
    m2 = _YEAR_SHORT_RE.search(text)
    if m2:
        yy = int(m2.group(1))
        if 20 <= yy <= 39:
            return f"20{yy:02d}"
    return ""


def _extract_metric(text: str) -> str:
    low = (text or "").lower()
    for canon, terms in _METRIC_TERMS.items():
        if any(t in low for t in terms):
            return canon
    return ""


_CLAUSE_BREAKS = "。，；;,、\n（）()"


def _metric_near_number(text: str, start: int, end: int) -> str:
    """数字所在分句内离它最近的指标词；分句内没有指标词返回空串（交回窗口/标题兜底）。

    不能按字典序取窗口里第一个命中的指标词：「出货量为 120GWh，同比增长 30%」里
    120GWh 会被后半句的「同比增长」抢判成 growth_rate，与另一轨按 shipment 抽取的
    同口径数值不再同桶，真冲突漏检；30% 一侧也必须留在 growth_rate。
    """
    left = max(text.rfind(p, max(0, start - 24), start) for p in _CLAUSE_BREAKS) + 1
    rights = [i for i in (text.find(p, end, min(len(text), end + 14)) for p in _CLAUSE_BREAKS) if i != -1]
    right = min(rights) if rights else min(len(text), end + 14)
    local = text[left:right].lower()
    num_start, num_end = start - left, end - left
    best: tuple[int, str] | None = None
    for canon, terms in _METRIC_TERMS.items():
        for term in terms:
            idx = local.find(term)
            while idx != -1:
                term_end = idx + len(term) - 1
                if term_end < num_start:
                    dist = num_start - term_end
                elif idx > num_end:
                    dist = idx - num_end
                else:
                    dist = 0
                if best is None or dist < best[0]:
                    best = (dist, canon)
                idx = local.find(term, idx + 1)
    return best[1] if best else ""


def _parse_unit(raw_unit: str, prefix_symbol: str, tail: str, comp: str = "") -> tuple[str, float] | None:
    u = raw_unit.strip().lower()
    tail_low = tail[:10].lower()
    if prefix_symbol in ("$", "US$") or "usd" in tail_low or "美元" in tail or "美金" in tail or "$" in tail[:3]:
        cur = "usd"
    elif "eur" in tail_low or "欧元" in tail or "€" in prefix_symbol:
        cur = "eur"
    else:
        cur = "cny"

    # 复合量纲优先：元/Wh、元/kWh、万元/吨 等与普通总价分离成独立 unit_family，严禁混比
    if comp:
        is_amount = u in ("万元", "万人民币", "亿元", "亿人民币")
        scale_base = 1e4 if u in ("万元", "万人民币", "万") else (1e8 if u in ("亿元", "亿人民币", "亿") else 1)
        if comp in ("wh", "瓦时") and not is_amount:
            return (f"{cur}_per_wh", 1.0)
        if comp in ("kwh", "mwh", "gwh") and not is_amount:
            sc = {"kwh": 1.0, "mwh": 1.0, "gwh": 1.0}[comp]
            return (f"{cur}_per_{comp}", scale_base * sc)
        if comp == "kg":
            return (f"{cur}_per_kg", scale_base)
        if comp == "吨":
            return (f"{cur}_per_ton", scale_base)

    if u in ("亿美元", "亿美金"):
        return ("usd", 1e8)
    if u in ("亿元", "亿人民币"):
        return ("usd", 1e8) if cur == "usd" else ("cny", 1e8)
    if u in ("万元", "万人民币"):
        return ("usd", 1e4) if cur == "usd" else ("cny", 1e4)
    if u == "亿":
        return (cur, 1e8)
    if u == "万":
        return (cur, 1e4)
    if u == "万亿":
        return (cur, 1e12)
    if u in ("billion", "bn"):
        return (cur if cur != "cny" else "usd", 1e9)
    if u in ("million", "mn"):
        return (cur if cur != "cny" else "usd", 1e6)
    if u == "元":
        return (cur, 1.0)
    if u == "千":
        return ("count", 1e3)
    if u in _UNIT_MAP:
        return _UNIT_MAP[u]
    return None



_CONTRAST_DIMENSIONS: list[dict[str, tuple[str, ...]]] = [
    # 电池化学体系：同一「成本」在不同化学体系下天然不可比
    {"liquid": ("液态电池", "液态电芯", "液态锂电", "磷酸铁锂", "三元电池", "液态锂离子"),
     "semi_solid": ("半固态",),
     "all_solid": ("全固态", "固态电池", "固态电芯", "硫化物固态")},
    # 部件/统计层级：电芯成本 != 电池包成本 != 电解质/材料 BOM
    {"cell": ("电芯", "cell"), "pack": ("电池包", "pack", "系统成本"),
     "electrolyte": ("电解质", "硫化锂", "电解液"), "material_bom": ("bom", "材料成本", "原料")},
    # 理论/实验室 vs 量产/实际
    {"theoretical": ("理论", "theoretical", "实验室", "实验室级"), "actual": ("实际", "量产", "出货", "市场均价")},
]
_TARGET_CONDITIONAL_CUES = ("降到", "以下", "只有", "才能", "目标", "规划", "计划", "降至", "下降至")


def _object_facets(text: str) -> dict[str, str]:
    """提取该数值所属的具体对象切面（化学体系 / 部件层级 / 理论-实际），互斥切面不同即非同一对象。"""
    low = (text or "").lower()
    facets: dict[str, str] = {}
    for dim in _CONTRAST_DIMENSIONS:
        matched: list[str] = []
        for canon, terms in dim.items():
            if any(t in low for t in terms):
                matched.append(canon)
        # 若同一窗口同时提到多种（如「是液态电池的 7 倍」），取离数字最近的标签（由调用方传入局部窗口已限制范围）
        if len(matched) == 1:
            for canon in matched:
                facets["d" + str(_CONTRAST_DIMENSIONS.index(dim))] = canon
    return facets


def _facets_compatible(fa: dict[str, str], fb: dict[str, str]) -> bool:
    for k, va in fa.items():
        vb = fb.get(k)
        if vb is not None and va != vb:
            return False
    return True


def _extract_numeric_claims(row: dict[str, Any]) -> list[dict[str, Any]]:
    """提取带四维口径（metric/unit/period/basis）与上下文锚点的数值主张。"""
    claims: list[dict[str, Any]] = []
    sources = row.get("sources") or []
    tid = str(row.get("track_id") or "")
    for idx, s in enumerate(sources):
        if not isinstance(s, dict):
            continue
        title = str(s.get("title") or "")
        text = _source_text(s)
        if not text:
            continue
        skey = str(s.get("key") or f"{tid}#src{idx + 1}")
        for m in _NUM_RE.finditer(text):
            raw_num = m.group(1).replace(",", "")
            frac = m.group(2) or ""
            unit = (m.group(3) or "").strip()
            val = float(f"{raw_num}.{frac}") if frac else float(raw_num)
            if unit == "年" and (1900 <= val <= 2099 or 20 <= val <= 39):
                continue
            prefix_symbol = ""
            pm = re.search(r"(US\$|\$|¥|￥|€)$", text[max(0, m.start() - 4):m.start()])
            if pm:
                prefix_symbol = pm.group(1)
            tail = text[m.end():m.end() + 10]
            prev_char = text[max(0, m.start() - 1):m.start()]
            next_char = text[m.end():m.end() + 1]
            if prev_char in ("-", "~", "至", "—") or next_char in ("-", "~", "至"):
                continue
            comp_suffix = re.match(r"^\s*/\s*(Wh|kWh|MWh|GWh|kg|吨|瓦时|千瓦时)", tail, re.IGNORECASE)
            comp_key = comp_suffix.group(1).lower() if comp_suffix else ""
            unit_str_clean = unit + (("/" + comp_suffix.group(1)) if comp_suffix else "")
            parsed = _parse_unit(unit, prefix_symbol, tail, comp_key)
            if parsed is None:
                continue
            unit_family, scale = parsed
            # 对象绑定窗口：数字左侧切到最近的句内边界（最多 18 字）到右侧 10 字，避免把整句其他对象算进来
            seg_start = max(text.rfind(p, max(0, m.start() - 22), m.start()) for p in ("。", "，", "；", "、", "（", "（", ",", ";")) + 1
            left_win = text[max(seg_start, m.start() - 20):m.start()]
            right_win = text[m.end():min(len(text), m.end() + 10)]
            # 若右侧紧跟「是液态电池...」「是主流磷酸铁锂...的 X 倍」，那是被比较对象而非本体，剥离「是...的 N 倍」比较子句
            obj_local = left_win + unit_str_clean + right_win.split("，")[0].split("，")[0]
            window = text[max(0, m.start() - 28):min(len(text), m.end() + 22)]
            metric_win = text[max(0, m.start() - 20):min(len(text), m.end() + 12)]
            metric = _metric_near_number(text, m.start(), m.end()) or _extract_metric(metric_win) or _extract_metric(title)
            period = _extract_period(metric_win) or _extract_period(title)
            low_win = obj_local.lower()
            basis = "actual"
            if any(c in low_win for c in _FORECAST_CUES) or ("预计" in left_win or "预测" in left_win) or re.search(r"(?:到|至|by)[ 	]*20[2-9][0-9][ 	]*年", left_win):
                basis = "forecast"
            elif any(c in low_win for c in _TARGET_CUES) or any(c in right_win[:7] for c in ("降到", "以下", "降至")) or "只有" in left_win:
                basis = "target"
            obj_facets = _object_facets(left_win + " " + right_win[:4])
            ctx_tokens = {
                t for t in tokenize(window)
                if not t.isdigit() and t not in _ALL_METRIC_WORDS
                and t not in ("亿", "亿元", "万元", "年", "月", "日", "公司", "报告")
            }
            raw_str = f"{raw_num}.{frac}" if frac else raw_num
            claims.append({
                "track_id": tid, "source_key": skey,
                "raw": f"{raw_str}{unit_str_clean}", "obj_facets": obj_facets,
                "value": val * scale, "unit_family": unit_family,
                "metric": metric, "period": period, "basis": basis,
                "ctx_tokens": ctx_tokens, "window": window, "subject_prefix": _subject_prefix_of(text, m.start()),
            })
    return claims


def _subject_prefix_of(full_text: str, pos: int) -> str:
    """数字前紧邻的专属主语名（如「比亚迪」「阳光电源」「cliffordnet」），用于区分不同公司/对象。"""
    pre = full_text[max(0, pos - 26):pos]
    pre = re.split(r"[，,。；;：:（）()（）]+", pre)[-1].strip()
    pre = re.sub(r"(?:19|20)\d{2}\s*年?", "", pre).replace(" ", "")
    pre = re.sub(r"(有望|预计|预测|达到|达|仅为|仅|高达|为|约|是|测算)$", "", pre)
    pre = re.sub(r"(推理)?(延迟|良率|毛利率|净利率|成本|价格|产能|出货量|营收|收入|市场规模|规模|精度|准确率|参数规模)$", "", pre)
    pre = re.sub(r"(业务|对象)$", "", pre)
    # 行业通名词前的部分即专属主体名：如「比亚迪储能」→「比亚迪」；若以行业通名词开头则视为无特定主体
    m = re.search(r"(储能|动力电池|行业|市场|电池|电芯|成本|材料)", pre)
    if m and m.start() > 0:
        pre = pre[:m.start()]
    if pre in ("", "公司", "该", "其", "行业", "全球", "中国", "国内", "另一", "机构", "据机构", "分析师", "同行"):
        return ""
    return pre[:12]


def _lcs_len(a: str, b: str) -> int:
    if not a or not b:
        return 0
    prev = [0] * (len(b) + 1)
    best = 0
    for i in range(1, len(a) + 1):
        cur = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


_GENERIC_CTX_WORDS = {
    "业务", "储能", "行业", "市场", "规模", "增长", "同比", "营收", "收入", "保持", "持续", "公司", "报告",
    "官方", "数据", "情况", "发展", "提升", "增加", "表现", "水平", "趋势", "达到", "仅", "高达", "电池",
    "电源", "动力", "系统", "产品", "技术", "全球", "中国", "亿元", "万元", "亿", "万", "元", "为", "是",
}


def _subject_anchors(win_a: str, win_b: str, prefix_a: str = "", prefix_b: str = "") -> list[str]:
    """主体一致性锚点：先校验数字前主体前缀相容，再要求共享非行业泛词的特定对象词。"""
    pa, pb = (prefix_a or "").strip(), (prefix_b or "").strip()
    generic_prefixes = ("", "公司", "实际", "全球", "中国", "该", "其", "另一机构", "机构", "行业", "分析师")
    if pa not in generic_prefixes and pb not in generic_prefixes:
        if pa not in pb and pb not in pa and _lcs_len(pa, pb) < 2:
            return []
    ta = {t for t in tokenize(win_a) if t not in _GENERIC_CTX_WORDS and not re.fullmatch(r"\d+年?", t)}
    tb = {t for t in tokenize(win_b) if t not in _GENERIC_CTX_WORDS and not re.fullmatch(r"\d+年?", t)}
    # 不以子串包含去碎片（中文词间常共享子串如「储能电芯」与「电芯」），直接取交集并剔除句法碎片
    shared = sorted(
        (t for t in (ta & tb)
         if len(t) >= 2 and not any(t.endswith(s) for s in ("为", "仅", "达", "约", "收", "务")) and t not in ("年储", "能业")),
        key=lambda x: (-len(x), x),
    )
    if pa and pb and (pa in pb or pb in pa) and shared:
        return shared
    long_shared = [t for t in shared if len(t) >= 3 or re.fullmatch(r"[a-z][a-z0-9_+-]{3,}", t)]
    if long_shared:
        return long_shared
    clean2 = [t for t in shared if len(t) == 2 and not any(t.endswith(s) for s in ("为", "仅", "达", "约", "高", "低", "强", "快", "大", "多"))]
    return clean2[:3] if len(clean2) >= 2 else []


def _detect_pair_tensions(
    row_a: dict[str, Any], row_b: dict[str, Any], gp: dict[str, Any],
    claims_a: list[dict[str, Any]], claims_b: list[dict[str, Any]],
    numeric_divergence: float = DEFAULT_NUMERIC_DIVERGENCE,
) -> list[dict[str, Any]]:
    """口径一致的跨轨数值冲突与否定感知的极性冲突（主体前缀 + 特定锚点双重校验）。"""
    tensions: list[dict[str, Any]] = []
    tid_a = str(row_a.get("track_id") or "")
    tid_b = str(row_b.get("track_id") or "")

    for ca in claims_a:
        for cb in claims_b:
            if ca["unit_family"] != cb["unit_family"]:
                continue
            if ca["metric"] and cb["metric"] and ca["metric"] != cb["metric"]:
                continue  # 毛利率 vs 净利率等不同指标直接排除
            if ca["period"] and cb["period"] and ca["period"] != cb["period"]:
                continue  # 2023 vs 2024 不同年份直接排除
            if ca["basis"] != cb["basis"]:
                continue  # 预测 vs 实际、目标 vs 实际不混比
            if not _facets_compatible(ca.get("obj_facets") or {}, cb.get("obj_facets") or {}):
                continue  # 对象切面互斥（如全固态电芯 vs 液态电池、电芯 vs 硫化锂材料）不混比
            strong_shared = _subject_anchors(
                ca["window"], cb["window"],
                ca.get("subject_prefix", ""), cb.get("subject_prefix", ""),
            )
            if not strong_shared:
                continue
            shared = ca["ctx_tokens"] & cb["ctx_tokens"]
            union = ca["ctx_tokens"] | cb["ctx_tokens"]
            jacc = len(shared) / max(1, len(union))
            if not (ca["metric"] and ca["metric"] == cb["metric"]) and (len(strong_shared) < 2 or jacc < 0.30):
                continue

            va, vb = ca["value"], cb["value"]
            denom = max(abs(va), abs(vb), 1e-9)
            rel_diff = abs(va - vb) / denom
            ratio_max_min = max(abs(va), abs(vb)) / max(1e-12, min(abs(va), abs(vb)))
            if rel_diff < numeric_divergence or ratio_max_min > 100.0:
                # ratio > 100x 几乎总是复合单位/量纲漏读而非同口径点估计分歧
                continue
            anchor = "/".join(strong_shared[:2])[:40]
            tensions.append({
                "kind": "numeric_conflict",
                "track_a": tid_a, "track_b": tid_b,
                "source_a": ca["source_key"], "source_b": cb["source_key"],
                "entity": anchor,
                "metric": ca["metric"], "period": ca["period"] or cb["period"], "unit_family": ca["unit_family"],
                "value_a": ca["raw"], "value_b": cb["raw"],
                "value_num_a": va, "value_num_b": vb, "rel_diff": round(rel_diff, 3),
                "coherence": gp["coherence"], "wedge_norm": gp["wedge_norm"],
                "detail": (
                    f"跨轨数值张力（{tid_a} vs {tid_b}）：同口径「{ca['metric'] or ca['unit_family']}·{ca['period'] or '同期'}·{anchor}」下，"
                    f"[{ca['source_key']}] 给出 {ca['raw']}，[{cb['source_key']}] 给出 {cb['raw']}（偏差 {rel_diff * 100:.0f}%，wedge={gp['wedge_norm']:.2f}）"
                ),
            })
            break
        if len(tensions) >= 2:
            break

    if not tensions and gp["coherence"] >= 0.18:
        stance_a = _stance_polarity(_track_text(row_a))
        stance_b = _stance_polarity(_track_text(row_b))
        shared_core = [t for t in gp["aligned_terms"][:5] if len(t) >= 3 or "\u4e00" <= t[0] <= "\u9fff"]
        if stance_a != 0 and stance_b != 0 and stance_a == -stance_b and len(shared_core) >= 2:
            src_a = (row_a.get("sources") or [{}])[0].get("key") or tid_a
            src_b = (row_b.get("sources") or [{}])[0].get("key") or tid_b
            anchor = "/".join(shared_core[:3])
            tensions.append({
                "kind": "polarity_conflict",
                "track_a": tid_a, "track_b": tid_b,
                "source_a": str(src_a), "source_b": str(src_b),
                "entity": anchor[:40], "metric": "", "period": "", "unit_family": "",
                "coherence": gp["coherence"], "wedge_norm": gp["wedge_norm"],
                "detail": (
                    f"跨轨极性张力（{tid_a} vs {tid_b}）：围绕「{anchor}」一侧正向断言、另一侧含否定/证伪表述"
                    f"（[{src_a}] 与 [{src_b}]，coherence={gp['coherence']:.2f}），需核验前提条件与适用范围"
                ),
            })
    return tensions


def _stance_polarity(text: str) -> int:
    """按分句统计极性，含否定词前缀的正向词翻转为负向（如「并未领先」「未证实」）。"""
    pos = neg = 0
    for sent in re.split(r"[。！？!?；;\n]+", text):
        if not sent.strip():
            continue
        s_pos = len(_POS_POLARITY_RE.findall(sent))
        s_neg = len(_NEG_POLARITY_RE.findall(sent))
        if _NEG_CUE_RE.search(sent):
            negated_pos = sum(
                1 for m in _POS_POLARITY_RE.finditer(sent)
                if _NEG_CUE_RE.search(sent[max(0, m.start() - 5):m.start()])
            )
            s_pos = max(0, s_pos - negated_pos)
            s_neg += negated_pos
        if s_pos >= 1 and s_pos > s_neg:
            pos += 1
        elif s_neg >= 1 and s_neg > s_pos:
            neg += 1
    return 1 if pos > neg else (-1 if neg > pos else 0)


def _reconcile_tensions(
    tensions: list[dict[str, Any]],
    all_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """用补漏核验轨中的口径说明消解已被解释的冲突；未消解的才进 active 门禁。"""
    active: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    reconcile_rows = [
        r for r in all_rows
        if str(r.get("track_id") or "").startswith("wedge-reconcile")
        or str(r.get("track_id") or "").endswith("-followup")
        or str(r.get("track_id") or "").endswith("-gap")
        or r.get("clifford_mode") in ("wedge_reconcile", "gap_followup")
    ]
    for t in tensions:
        match_evidence: list[str] = []
        for r in reconcile_rows:
            for s in r.get("sources") or []:
                if not isinstance(s, dict):
                    continue
                blob = _source_text(s)
                has_qualifier = bool(re.search(
                    r"(口径|条件|分别为|取决于|基准|精度|场景|batch|fp16|fp32|cpu|gpu|范围|时间窗|分别|"
                    r"explanation|scope|condition|respectively)", blob, re.I))
                num_a = re.sub(r"[^0-9.]", "", str(t.get("value_a") or ""))
                num_b = re.sub(r"[^0-9.]", "", str(t.get("value_b") or ""))
                both_vals = bool(num_a and num_b and num_a in blob and num_b in blob)
                entity_hit = bool(t.get("entity") and str(t["entity"])[:2] in blob)
                if (both_vals and (has_qualifier or entity_hit)) or (
                    has_qualifier and entity_hit and t["kind"] == "polarity_conflict"
                ):
                    sk = str(s.get("key") or s.get("url") or r.get("track_id"))
                    if sk not in match_evidence:
                        match_evidence.append(sk)
        if match_evidence:
            t2 = dict(t, status="explained", explained_by=match_evidence[:3])
            t2["detail"] = t["detail"] + f"（已由补漏口径说明 [{', '.join(match_evidence[:3])}] 给出边界解释，不再作为未决冲突封顶）"
            resolved.append(t2)
        else:
            t2 = dict(t, status="active")
            active.append(t2)
    return active, resolved


