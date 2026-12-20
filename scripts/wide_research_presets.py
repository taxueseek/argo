#!/usr/bin/env python3
"""wide_research_presets.py — 领域多轨预设（industry）、行研量化/证伪门禁与零依赖离线 HTML 研报渲染。"""
from __future__ import annotations
import html, re, time
from pathlib import Path
from typing import Any
VALID_PRESETS: tuple[str, ...] = ("industry", "tech", "academic", "general")

_PRESET_RULES: tuple[tuple[str, tuple[tuple[str, int], ...]], ...] = (
    ("academic", (
        (r"(?i)\b(?:arxiv|doi|preprint|meta-analysis|systematic\s+review|clinical\s+trial|ablation|survey|peer[\s-]review|benchmark\s+dataset)\b", 3),
        (r"(?:论文|文献|综述|学术|预印本|临床试验|荟萃分析|复现争议|消融|期刊|引用网络|研究现状)", 3),
        (r"(?i)\b(?:paper|literature|reproducibility|citations?)\b", 2),
    )),
    ("industry", (
        (r"(?:产业链|市场规模|竞争格局|上下游|渗透率|国产替代|商业模式|产能瓶颈|行业研究|行业分析|行业深度|赛道|行业报告|商业化|盈利模式|市场份额|CR3|CR5)", 3),
        (r"(?i)\b(?:market\s+size|value\s+chain|supply\s+chain|industry\s+analysis|competitive\s+landscape|unit\s+economics|market\s+share)\b", 3),
        (r"(?:龙头企业|代表企业|成本结构|毛利率|定价权|出货量|增速|招股书|年报)", 2),
    )),
    ("tech", (
        (r"(?i)\b(?:architecture|benchmark|latency|throughput|postmortem|runtime|async|kubernetes|docker|postgresql|mysql|redis|rust|golang|tokio|smol|microservice|compiler|distributed\s+system)\b", 3),
        (r"(?:架构原理|架构设计|性能基准|异步运行时|生产实践|实现原理|事务隔离|数据库|分布式|源码分析|底层原理|技术选型|吞吐|延迟|并发)", 3),
        (r"(?i)\b(?:framework|sdk|api|database|engine|migration|roadmap|production\s+issues|pitfalls)\b", 2),
    )),
)


def explain_preset_detection(question: str) -> dict[str, Any]:
    """根据研究问题自动推断最佳 MECE 预设（规则信号 + 语义原型双层判定），返回自明依据。"""
    q = (question or "").strip()
    if not q:
        return {"preset": "general", "method": "default", "scores": {}, "matched_signals": [], "reason": "空问题，默认 general 预设"}
    scores: dict[str, int] = {}
    signals: dict[str, list[str]] = {}
    for preset_name, rules in _PRESET_RULES:
        total = 0
        hits: list[str] = []
        for pat, weight in rules:
            for m in re.finditer(pat, q):
                tok = m.group(0).strip()
                if tok and tok not in hits:
                    hits.append(tok)
                    total += weight
        if total > 0:
            scores[preset_name] = total
            signals[preset_name] = hits[:6]
    sem: dict[str, Any] | None = None
    try:
        from semantic_classifier import classify_wide_preset
    except ImportError:
        classify_wide_preset = None  # type: ignore
    if classify_wide_preset is not None:
        sem = classify_wide_preset(q)

    best_rule = max(("industry", "academic", "tech"), key=lambda k: scores.get(k, 0)) if scores else None
    best_rule_score = scores.get(best_rule, 0) if best_rule else 0
    # 规则强命中（>= 6 或无更强语义对抗）直接采信；单条弱规则（3 分）若语义明确指向 general 且边际大，则尊重 general 避免误归类
    if best_rule and best_rule_score >= 6:
        return {
            "preset": best_rule,
            "method": "rule",
            "scores": scores,
            "matched_signals": signals.get(best_rule, []),
            "reason": f"规则强命中 {best_rule} 预设（score={best_rule_score}, 信号={', '.join(signals.get(best_rule, []))}）",
        }
    if best_rule and best_rule_score >= 3:
        if sem and sem.get("passed_gate") and sem.get("label") == "general" and float(sem.get("margin") or 0.0) >= 0.04:
            terms = list(sem.get("matched_terms") or [])
            return {
                "preset": "general",
                "method": "semantic",
                "scores": {c["label"]: c["score"] for c in (sem.get("top_candidates") or [])},
                "matched_signals": terms,
                "reason": f"语义对抗保留 general（sim={sem['score']:.3f}, margin={sem['margin']:.3f}, 贡献词={', '.join(terms)}）",
            }
        return {
            "preset": best_rule,
            "method": "rule",
            "scores": scores,
            "matched_signals": signals.get(best_rule, []),
            "reason": f"规则命中 {best_rule} 预设（score={best_rule_score}, 信号={', '.join(signals.get(best_rule, []))}）",
        }
    if sem and sem.get("passed_gate") and sem.get("label"):
        lbl = str(sem["label"])
        terms = list(sem.get("matched_terms") or [])
        return {
            "preset": lbl,
            "method": "semantic",
            "scores": {c["label"]: c["score"] for c in (sem.get("top_candidates") or [])},
            "matched_signals": terms,
            "semantic_score": sem["score"],
            "semantic_margin": sem["margin"],
            "reason": f"语义命中 {lbl} 预设（sim={sem['score']:.3f}, margin={sem['margin']:.3f}, 贡献词={', '.join(terms)}）",
        }
    return {
        "preset": "general",
        "method": "default",
        "scores": scores,
        "matched_signals": [],
        "reason": "未命中行业/学术/技术强信号，采用 general 多视角预设",
    }


def detect_preset(question: str) -> str:
    """自动推断最佳 MECE 预设（industry / academic / tech / general）。"""
    return explain_preset_detection(question)["preset"]


def build_industry_tracks(question: str, maximum: int = 4) -> list[dict[str, Any]]:
    """为行业研究构建标准 MECE 4 轨（规模/产业链/竞争商业模式/驱动痛点与证伪）。"""
    q = (question or "").strip()
    if not q: raise ValueError("build_industry_tracks requires a non-empty question/topic.")
    tracks = [
        {"id": "track-market-sizing", "title": "市场规模、增速与测算口径", "question": f"{q} 市场规模 增速 渗透率 统计口径 年报 行业协会", "rationale": "Establish verified market size, growth rate, measurement scope, and scenario assumptions.", "depends_on": [], "engines_boost": ["eastmoney", "byted", "anysearch"]},
        {"id": "track-value-chain", "title": "产业链上下游、成本利润与瓶颈卡点", "question": f"{q} 产业链 上下游 成本结构 毛利率 产能瓶颈 国产替代 代表企业", "rationale": "Map upstream/midstream/downstream players, margin pools, bottlenecks, and substitution.", "depends_on": [], "engines_boost": ["eastmoney", "zhihu", "byted"]},
        {"id": "track-competition-model", "title": "竞争格局、代表玩家与商业模式", "question": f"{q} 竞争格局 市场份额 CR3 CR5 商业模式 盈利模式 护城河 定价权", "rationale": "Evaluate market concentration, leader share shifts, unit economics, and pricing power.", "depends_on": [], "engines_boost": ["eastmoney", "zhihu", "anysearch"]},
        {"id": "track-drivers-trends", "title": "政策环境、行业痛点、趋势阶段与证伪条件", "question": f"{q} 政策监管 驱动因素 行业痛点 技术路线 风险 证伪", "rationale": "Synthesize PEST constraints, demand/tech drivers, structural pain points, and falsification signals.", "depends_on": ["track-market-sizing", "track-value-chain", "track-competition-model"], "engines_boost": ["byted", "zhihu", "anysearch"]},
    ]
    return tracks[: max(1, min(maximum, len(tracks)))]

def build_tech_tracks(question: str, maximum: int = 4) -> list[dict[str, Any]]:
    """为技术/架构调研构建 MECE 4 轨（架构原理/性能基准/生产案例与局限/演进与替代方案）。"""
    q = (question or "").strip()
    if not q: raise ValueError("build_tech_tracks requires a non-empty question/topic.")
    yr = time.localtime().tm_year
    tracks = [
        {"id": "track-architecture", "title": "核心架构、实现原理与官方文档", "question": f"{q} architecture design implementation official documentation", "rationale": "Verify canonical design, mechanisms, and primary engineering documentation.", "depends_on": [], "engines_boost": ["octen", "github", "anysearch"]},
        {"id": "track-benchmarks", "title": "性能基准、量化指标与横向对比", "question": f"{q} benchmark latency throughput performance comparison", "rationale": "Collect reproducible quantitative metrics and head-to-head comparisons.", "depends_on": [], "engines_boost": ["octen", "anysearch", "github"]},
        {"id": "track-production", "title": "生产实践、缺陷反例与边界限制", "question": f"{q} production issues limitations pitfalls postmortem", "rationale": "Surface real-world failure modes, operational limits, and skeptical evidence.", "depends_on": [], "engines_boost": ["hackernews", "github", "octen"]},
        {"id": "track-alternatives", "title": "生态演进、替代路线与选型建议", "question": f"{q} alternatives vs migration roadmap {yr}", "rationale": "Compare competing approaches and synthesize decision boundaries.", "depends_on": ["track-architecture", "track-benchmarks", "track-production"], "engines_boost": ["octen", "anysearch", "hackernews"]},
    ]
    return tracks[: max(1, min(maximum, len(tracks)))]

def build_academic_tracks(question: str, maximum: int = 4) -> list[dict[str, Any]]:
    """为学术文献调研构建 MECE 4 轨（综述与奠基/方法与实验/反例与复现争议/前沿开放问题）。"""
    q = (question or "").strip()
    if not q: raise ValueError("build_academic_tracks requires a non-empty question/topic.")
    yr = time.localtime().tm_year
    acad_boost = ["arxiv", "openalex", "semantic_scholar", "crossref"]
    tracks = [
        {"id": "track-survey", "title": "综述文献与奠基工作", "question": f"{q} survey review paper arxiv seminal", "rationale": "Anchor core definitions, taxonomy, and foundational peer-reviewed work.", "depends_on": [], "intent": "academic", "engines_boost": acad_boost},
        {"id": "track-methods", "title": "核心方法、数据集与实验基准", "question": f"{q} method benchmark dataset evaluation ablation", "rationale": "Extract methodological advances, baselines, and reported metrics.", "depends_on": [], "intent": "academic", "engines_boost": acad_boost},
        {"id": "track-critique", "title": "复现争议、消融失效与局限批评", "question": f"{q} limitations critique reproducibility failure analysis", "rationale": "Actively search for disconfirming studies, negative results, and methodological caveats.", "depends_on": [], "intent": "academic", "engines_boost": acad_boost},
        {"id": "track-frontier", "title": "最新进展与开放问题", "question": f"{q} state of the art {yr - 1} {yr} open problems future work", "rationale": "Map recent breakthroughs and unresolved research gaps.", "depends_on": ["track-survey", "track-methods", "track-critique"], "intent": "academic", "engines_boost": acad_boost},
    ]
    return tracks[: max(1, min(maximum, len(tracks)))]

def build_general_tracks(question: str, maximum: int = 4) -> list[dict[str, Any]]:
    """通用多视角取证 4 轨（一手事实/定量与案例/反方争议/跨语言补充）。"""
    q = (question or "").strip()
    if not q: raise ValueError("build_general_tracks requires a non-empty question/topic.")
    tracks = [
        {"id": "track-primary-facts", "title": "一手事实、官方出处与核心定义", "question": f"{q}", "rationale": "Gather primary sources, official statements, and baseline facts.", "depends_on": []},
        {"id": "track-data-cases", "title": "关键数据、案例与最新动态", "question": f"{q} 数据 报告 案例 最新", "rationale": "Collect quantitative evidence, concrete examples, and recent updates.", "depends_on": []},
        {"id": "track-counter-risks", "title": "质疑反例、局限与争议观点", "question": f"{q} 争议 风险 局限 问题 反例", "rationale": "Surface counter-evidence, failure cases, and unresolved disagreements.", "depends_on": []},
        {"id": "track-global-angle", "title": "英文/国际一手视角对照", "question": f"{q} analysis report official", "rationale": "Cross-check against international primary sources and English-language coverage.", "depends_on": []},
    ]
    return tracks[: max(1, min(maximum, len(tracks)))]

def build_preset_tracks(preset: str, question: str, maximum: int = 4) -> list[dict[str, Any]]:
    """按预设名分发 MECE 多轨构建。"""
    key = (preset or "").strip().lower()
    if key == "industry": return build_industry_tracks(question, maximum)
    if key == "tech": return build_tech_tracks(question, maximum)
    if key == "academic": return build_academic_tracks(question, maximum)
    if key == "general": return build_general_tracks(question, maximum)
    raise ValueError(f"未知预设 {preset!r}，可选: {', '.join(VALID_PRESETS)}")
def audit_industry_report(answer: str, caveats: list[str], unanswered: list[str]) -> list[dict[str, str]]:
    """行研专项核查：检查证伪条件与定量口径/假设分离纪律。"""
    warnings: list[dict[str, str]] = []
    combined = "\n".join([answer or "", *(caveats or []), *(unanswered or [])])
    if not combined.strip(): return warnings
    has_falsification = bool(re.search(r"(?:证伪|不成立|失效条件|falsif|disconfirm|前提条件|敏感性|悲观|基准|乐观|情景)", combined, re.I))
    if not has_falsification: warnings.append({"id": "industry_missing_falsification", "detail": ("Industry report lacks explicit falsification signals, scenario bounds, " "or invalidation conditions; cap conclusion strength at medium.")})
    has_quant = bool(re.search(r"\d+(?:\.\d+)?\s*(?:%|亿|万|美元|元|bn|mn|billion|million)", answer or "", re.I))
    has_quant_basis = bool(re.search(r"(?:口径|时间窗|假设|推算|估算|年报|统计局|出厂价|终端价|GMV|CAGR|营收|出货量|scope|assumption|estimate)", combined, re.I))
    if has_quant and not has_quant_basis: warnings.append({"id": "industry_missing_quant_basis", "detail": ("Industry report cites quantitative figures without stating measurement scope, " "time window, or separating verified facts from assumptions.")})
    return warnings
def _inline_md_to_html(text: str) -> str:
    escaped = html.escape(text, quote=True); escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped); escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', escaped)
    escaped = re.sub(r"\[(S\d+(?:\s*[,，-]\s*S?\d+)*)\]", r'<span class="cite">[\1]</span>', escaped)
    return escaped
def render_html_report(question: str, markdown_text: str) -> str:
    """零依赖把定稿 Markdown 研报渲染为带侧栏目录的单文件离线 HTML。"""
    lines = markdown_text.splitlines()
    body_parts: list[str] = []
    toc_items: list[tuple[int, str, str]] = []
    in_list = False; in_table = False; h_idx = 0
    def _close_blocks() -> None:
        nonlocal in_list, in_table
        if in_list: body_parts.append("</ul>"); in_list = False
        if in_table: body_parts.append("</tbody></table></div>"); in_table = False
    for raw in lines:
        stripped = raw.rstrip().strip()
        if not stripped: _close_blocks(); continue
        hm = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if hm:
            _close_blocks(); level = len(hm.group(1)); title = hm.group(2).strip(); h_idx += 1; anchor = f"sec-{h_idx}"
            if level in (2, 3): toc_items.append((level, anchor, title))
            body_parts.append(f'<h{level} id="{anchor}">{_inline_md_to_html(title)}</h{level}>'); continue
        if stripped.startswith("|") and stripped.endswith("|"):
            if in_list: body_parts.append("</ul>"); in_list = False
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.match(r"^:?-{2,}:?$", c) for c in cells): continue
            if not in_table: in_table = True; body_parts.append('<div class="table-wrap"><table><thead><tr>'); body_parts.extend(f"<th>{_inline_md_to_html(c)}</th>" for c in cells); body_parts.append("</tr></thead><tbody>")
            else:
                body_parts.append("<tr>" + "".join(f"<td>{_inline_md_to_html(c)}</td>" for c in cells) + "</tr>")
            continue
        if in_table: _close_blocks()
        lm = re.match(r"^[-*]\s+(.*)$", stripped)
        if lm:
            if not in_list: body_parts.append("<ul>"); in_list = True
            body_parts.append(f"<li>{_inline_md_to_html(lm.group(1))}</li>"); continue
        if in_list: body_parts.append("</ul>"); in_list = False
        if stripped.startswith(">"): body_parts.append(f"<blockquote>{_inline_md_to_html(stripped.lstrip('>').strip())}</blockquote>")
        else:
            body_parts.append(f"<p>{_inline_md_to_html(stripped)}</p>")
    _close_blocks()
    toc_html = "".join(
        f'<a class="toc-l{lvl}" href="#{anc}">{html.escape(title)}</a>'
        for lvl, anc, title in toc_items
    )
    empty_toc = '<span style="font-size:12px;color:#9ca3af">无章节目录</span>'
    toc_block = toc_html or empty_toc; body_html = "".join(body_parts); doc_title = html.escape(question or "Wide Research Report")
    return (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{doc_title}</title>"
        "<style>"
        "body{margin:0;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Segoe UI',sans-serif;"
        "color:#1f2937;background:#f8fafc;line-height:1.7}"
        ".layout{display:grid;grid-template-columns:240px 1fr;max-width:1200px;margin:0 auto;min-height:100vh}"
        "aside{background:#fff;border-right:1px solid #e5e7eb;padding:20px 16px;position:sticky;top:0;height:100vh;overflow:auto}"
        "aside h2{font-size:13px;text-transform:uppercase;color:#6b7280;margin:0 0 12px}"
        "aside a{display:block;text-decoration:none;color:#374151;font-size:13px;padding:4px 6px;border-radius:4px}"
        "aside a:hover{background:#eff6ff;color:#1d4ed8}"
        "aside a.toc-l3{padding-left:18px;font-size:12px;color:#6b7280}"
        "main{padding:32px 44px;background:#fff;max-width:900px}"
        "h1{font-size:26px;margin-top:0;border-bottom:2px solid #e5e7eb;padding-bottom:10px}"
        "h2{font-size:20px;margin-top:28px;color:#111827}"
        "h3{font-size:16px;margin-top:20px;color:#1f2937}"
        "blockquote{margin:12px 0;padding:10px 14px;border-left:3px solid #2563eb;background:#eff6ff;color:#1e3a8a}"
        ".cite{font-size:12px;color:#1d4ed8;background:#dbeafe;padding:1px 5px;border-radius:4px;font-weight:600}"
        ".table-wrap{overflow-x:auto;margin:14px 0}"
        "table{width:100%;border-collapse:collapse;font-size:14px}"
        "th,td{border:1px solid #e5e7eb;padding:8px 10px;text-align:left}"
        "th{background:#f3f4f6;font-weight:600}"
        "code{background:#f3f4f6;padding:1px 4px;border-radius:3px;font-size:90%}"
        "@media(max-width:860px){.layout{grid-template-columns:1fr}aside{position:static;height:auto;border-right:none;border-bottom:1px solid #e5e7eb}main{padding:20px}}"
        '</style></head><body><div class="layout">'
        f"<aside><h2>目录</h2>{toc_block}</aside>"
        f"<main>{body_html}</main></div></body></html>"
    )
def persist_html_report(md_path: str, question: str, markdown_text: str) -> str: target = Path(md_path).with_suffix(".html"); target.write_text(render_html_report(question, markdown_text), encoding="utf-8"); return str(target)
