#!/usr/bin/env python3
"""wide_research_presets.py — 领域多轨预设（industry）、行研量化/证伪门禁与零依赖离线 HTML 研报渲染。"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any


def build_industry_tracks(question: str, maximum: int = 4) -> list[dict[str, Any]]:
    """为行业研究构建标准 MECE 4 轨（规模/产业链/竞争商业模式/驱动痛点与证伪）。"""
    q = (question or "").strip()
    if not q:
        raise ValueError("build_industry_tracks requires a non-empty question/topic.")
    tracks = [
        {
            "id": "track-market-sizing",
            "title": "市场规模、增速与测算口径",
            "question": f"{q} 市场规模 增速 渗透率 统计口径 年报 行业协会",
            "rationale": "Establish verified market size, growth rate, measurement scope, and scenario assumptions.",
            "depends_on": [],
        },
        {
            "id": "track-value-chain",
            "title": "产业链上下游、成本利润与瓶颈卡点",
            "question": f"{q} 产业链 上下游 成本结构 毛利率 产能瓶颈 国产替代 代表企业",
            "rationale": "Map upstream/midstream/downstream players, margin pools, bottlenecks, and substitution.",
            "depends_on": [],
        },
        {
            "id": "track-competition-model",
            "title": "竞争格局、代表玩家与商业模式",
            "question": f"{q} 竞争格局 市场份额 CR3 CR5 商业模式 盈利模式 护城河 定价权",
            "rationale": "Evaluate market concentration, leader share shifts, unit economics, and pricing power.",
            "depends_on": [],
        },
        {
            "id": "track-drivers-trends",
            "title": "政策环境、行业痛点、趋势阶段与证伪条件",
            "question": f"{q} 政策监管 驱动因素 行业痛点 技术路线 风险 证伪",
            "rationale": "Synthesize PEST constraints, demand/tech drivers, structural pain points, and falsification signals.",
            "depends_on": ["track-market-sizing", "track-value-chain", "track-competition-model"],
        },
    ]
    return tracks[: max(1, min(maximum, len(tracks)))]


def audit_industry_report(
    answer: str,
    caveats: list[str],
    unanswered: list[str],
) -> list[dict[str, str]]:
    """行研专项核查：检查证伪条件与定量口径/假设分离纪律。"""
    warnings: list[dict[str, str]] = []
    combined = "\n".join([answer or "", *(caveats or []), *(unanswered or [])])
    if not combined.strip():
        return warnings

    has_falsification = bool(re.search(
        r"(?:证伪|不成立|失效条件|falsif|disconfirm|前提条件|敏感性|悲观|基准|乐观|情景)",
        combined,
        re.I,
    ))
    if not has_falsification:
        warnings.append({
            "id": "industry_missing_falsification",
            "detail": (
                "Industry report lacks explicit falsification signals, scenario bounds, "
                "or invalidation conditions; cap conclusion strength at medium."
            ),
        })

    has_quant = bool(re.search(r"\d+(?:\.\d+)?\s*(?:%|亿|万|美元|元|bn|mn|billion|million)", answer or "", re.I))
    has_quant_basis = bool(re.search(
        r"(?:口径|时间窗|假设|推算|估算|年报|统计局|出厂价|终端价|GMV|CAGR|营收|出货量|scope|assumption|estimate)",
        combined,
        re.I,
    ))
    if has_quant and not has_quant_basis:
        warnings.append({
            "id": "industry_missing_quant_basis",
            "detail": (
                "Industry report cites quantitative figures without stating measurement scope, "
                "time window, or separating verified facts from assumptions."
            ),
        })
    return warnings


def _inline_md_to_html(text: str) -> str:
    escaped = html.escape(text, quote=True)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2" target="_blank" rel="noopener">\1</a>', escaped)
    escaped = re.sub(r"\[(S\d+(?:\s*[,，-]\s*S?\d+)*)\]", r'<span class="cite">[\1]</span>', escaped)
    return escaped


def render_html_report(question: str, markdown_text: str) -> str:
    """零依赖把定稿 Markdown 研报渲染为带侧栏目录的单文件离线 HTML。"""
    lines = markdown_text.splitlines()
    body_parts: list[str] = []
    toc_items: list[tuple[int, str, str]] = []
    in_list = False
    in_table = False
    h_idx = 0

    def _close_blocks() -> None:
        nonlocal in_list, in_table
        if in_list:
            body_parts.append("</ul>")
            in_list = False
        if in_table:
            body_parts.append("</tbody></table></div>")
            in_table = False

    for raw in lines:
        stripped = raw.rstrip().strip()
        if not stripped:
            _close_blocks()
            continue

        hm = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if hm:
            _close_blocks()
            level = len(hm.group(1))
            title = hm.group(2).strip()
            h_idx += 1
            anchor = f"sec-{h_idx}"
            if level in (2, 3):
                toc_items.append((level, anchor, title))
            body_parts.append(f'<h{level} id="{anchor}">{_inline_md_to_html(title)}</h{level}>')
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            if in_list:
                body_parts.append("</ul>")
                in_list = False
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.match(r"^:?-{2,}:?$", c) for c in cells):
                continue
            if not in_table:
                in_table = True
                body_parts.append('<div class="table-wrap"><table><thead><tr>')
                body_parts.extend(f"<th>{_inline_md_to_html(c)}</th>" for c in cells)
                body_parts.append("</tr></thead><tbody>")
            else:
                body_parts.append("<tr>" + "".join(f"<td>{_inline_md_to_html(c)}</td>" for c in cells) + "</tr>")
            continue

        if in_table:
            _close_blocks()

        lm = re.match(r"^[-*]\s+(.*)$", stripped)
        if lm:
            if not in_list:
                body_parts.append("<ul>")
                in_list = True
            body_parts.append(f"<li>{_inline_md_to_html(lm.group(1))}</li>")
            continue

        if in_list:
            body_parts.append("</ul>")
            in_list = False

        if stripped.startswith(">"):
            body_parts.append(f"<blockquote>{_inline_md_to_html(stripped.lstrip('>').strip())}</blockquote>")
        else:
            body_parts.append(f"<p>{_inline_md_to_html(stripped)}</p>")

    _close_blocks()
    toc_html = "".join(
        f'<a class="toc-l{lvl}" href="#{anc}">{html.escape(title)}</a>'
        for lvl, anc, title in toc_items
    )
    empty_toc = '<span style="font-size:12px;color:#9ca3af">无章节目录</span>'
    toc_block = toc_html or empty_toc
    body_html = "".join(body_parts)
    doc_title = html.escape(question or "Wide Research Report")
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


def persist_html_report(md_path: str, question: str, markdown_text: str) -> str:
    target = Path(md_path).with_suffix(".html")
    target.write_text(render_html_report(question, markdown_text), encoding="utf-8")
    return str(target)
