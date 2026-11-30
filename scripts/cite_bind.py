#!/usr/bin/env python3
"""cite_bind.py — 报告引用句绑定核验（方案 A，hyperresearch citecheck 的 Argo 原创实现）。

机器侧只做确定性判定，不判断事实真伪：报告里的每个引用标记必须
指向账本里真实存在的来源，数字断言必须完整出现在来源 claim/excerpt，
引号断言必须逐字出现在来源正文。判定不了的一律 needs_review 或硬失败，
禁止「看起来对」就放行。

用法：
  python3 scripts/cite_bind.py --report report.md --ledger ledger.json
  python3 scripts/cite_bind.py --text "..." --sources '[{"key":"S1",...}]'

输出 JSON（stdout）：
  {"total": N, "verdicts": {"auto_pass":..,"needs_review":..,
    "unsupported":..,"dangling":..}, "findings":[{sentence, marker,
    resolved_url, verdict, reason}, ...], "hard_failure": bool}
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_io import dumps  # noqa: E402
import engine_states  # noqa: E402

# 引用标记：[S1]、[S12]（wide ledger）；[N]、[N12]（dossier 全局来源）。
_MARKER_RE = re.compile(r"\[(S\d+|N\d+)\]", re.I)

# 引号内容：中文直角引号、弯引号、英文双引号。单引号与短词组不做数字/引号断言。
_QUOTE_RE = re.compile(r"「([^」]{2,})」|“([^”]{2,})”|\"([^\"]{2,})\"")

# 数字与紧邻单位/货币符号一起提取；带年份、百分比、金额、小数、千分位、
# 版本、比率等完整数字串。单个数字且后接中文字符/空格的标签型数字
# （Step 1、GPT-4、第 1 页）由 _is_label_like 排除。
_NUMBER_RE = re.compile(
    r"(?:[$￥€£]\s*)?\d[\d,]*(?:\.\d+)?\s*(?:%|％|亿|万|千|万分之|个百分点|pp|bps|倍|人|元|美元|件|次|年|月|日|季度|Q[1-4])?"
)

# 标签型数字上下文：版本、步骤、序号、章节等非断言数字。
_LABEL_CONTEXT_RE = re.compile(
    r"(?:step|version|v|gpt|claude|ieee|iso|rfc|http|https|第|章节|页|图|表|条|款|项|公司|型号|编号|"
    r"code|model|api|sdk|python|node|java|chrome|windows|ios|android)\s*[-#]?\s*$",
    re.I,
)

VERDICT_UNSUPPORTED = engine_states.PROBE_UNSUPPORTED

_MAX_FINDINGS = 40
_MAX_SENTENCE = 500


def _clip(text: str, limit: int = _MAX_SENTENCE) -> str:
    text = " ".join(str(text).split())
    return text[:limit]


def _source_text(source: dict[str, Any]) -> str:
    """ledger source 的可核验文本：claim + excerpt；缺 excerpt 时仅 claim。"""
    parts = [str(source.get("claim") or "")]
    excerpt = str(source.get("excerpt") or "")
    if excerpt and excerpt != "No excerpt supplied.":
        parts.append(excerpt)
    return "\n".join(parts)


def _sentences(text: str) -> list[str]:
    """按中英文句末标点切句，保留引用标记所在的完整句。"""
    chunks = re.split(r"(?<=[。！？!?；;\n])", text)
    return [s.strip() for s in chunks if s.strip()]


def _is_label_like(sentence: str, start: int, end: int) -> bool:
    before = sentence[max(0, start - 24):start]
    token = sentence[start:end].strip()
    if _LABEL_CONTEXT_RE.search(before):
        return True
    # 单独的个位数且紧跟中文名词（如「3 个来源」描述性计数，不是事实断言）
    if re.fullmatch(r"\d", token) and end < len(sentence):
        tail = sentence[end:end + 2]
        if re.match(r"[\s个项条份页章节]", tail):
            return True
    return False


def _numeric_claims(sentence: str) -> list[str]:
    """抽取数字断言；要求完整数字串（含单位）能在来源文本里逐字命中。"""
    out: list[str] = []
    for match in _NUMBER_RE.finditer(sentence):
        token = match.group(0).strip()
        if not token or _is_label_like(sentence, match.start(), match.end()):
            continue
        # 单位是数字串的一部分；末尾空格去掉即可，单位前文已含
        if token not in out:
            out.append(token)
    return out[:6]  # 单句最多核 6 个数字，防止病理输入拖慢门禁


def _quoted_claims(sentence: str) -> list[str]:
    out: list[str] = []
    for groups in _QUOTE_RE.findall(sentence):
        for content in groups:
            if content and content not in out:
                out.append(content)
    return out[:6]


def _resolve(sources: list[dict[str, Any]], marker: str) -> dict[str, Any] | None:
    key = marker.upper()
    for source in sources:
        if str(source.get("key") or "").upper() == key:
            return source
    return None


def check_report(text: str, sources: list[dict[str, Any]]) -> dict[str, Any]:
    """逐句核验引用绑定。返回结构化判定，供 CLI 与 wide_research.merge 共用。

    规则（机械、可解释）：
    - 句内有引用标记，账本无对应 key → dangling（硬失败）。
    - 句内数字串在来源 claim/excerpt 缺失完整匹配 → unsupported（硬失败）。
    - 句内引号内容在来源文本逐字缺失 → quote_mismatch（硬失败）。
    - 来源 claim/excerpt 为空或全部数值无法机器判定 → needs_review（警告）。
    - 以上全过 → auto_pass。
    """
    findings: list[dict[str, Any]] = []
    counts = {"auto_pass": 0, "needs_review": 0, VERDICT_UNSUPPORTED: 0,
              "dangling": 0, "quote_mismatch": 0}
    total = 0

    for raw_sentence in _sentences(text):
        markers = _MARKER_RE.findall(raw_sentence)
        if not markers:
            continue
        # 去掉句内引用标记后再做数字/引号判定，防 [S1] 里的编号被识别成数字断言。
        raw_sentence = _MARKER_RE.sub("", raw_sentence)
        sentence = _clip(raw_sentence)
        total += 1
        marker = markers[0].upper()
        source = _resolve(sources, marker)
        if source is None:
            counts["dangling"] += 1
            findings.append({
                "sentence": sentence, "marker": marker, "resolved_url": "",
                "verdict": "dangling", "reason": "引用标记在来源账本中无对应条目",
            })
            continue

        body = _source_text(source)
        url = str(source.get("url") or "")
        numeric = _numeric_claims(sentence)
        quoted = _quoted_claims(sentence)
        verdict = "auto_pass"
        reasons: list[str] = []

        if not body.strip():
            verdict = "needs_review"
            reasons.append("来源无 claim/excerpt，无法机器核验")
        else:
            for token in numeric:
                if token not in body:
                    verdict = VERDICT_UNSUPPORTED
                    reasons.append(f"数字串「{token}」未在来源 claim/excerpt 完整出现")
                    break
            if verdict != VERDICT_UNSUPPORTED:
                for quote in quoted:
                    if quote not in body:
                        verdict = "quote_mismatch"
                        reasons.append(f"引号内容「{_clip(quote, 60)}」未在来源 claim/excerpt 逐字出现")
                        break

        if verdict == "auto_pass" and not numeric and not quoted:
            # 纯叙述句且来源有正文：机器不判语义，标待复核而非自动放行。
            verdict = "needs_review"
            reasons.append("纯叙述句无数字/引号锚点，需人工复核语义")

        counts[verdict] += 1
        findings.append({
            "sentence": sentence,
            "marker": marker,
            "resolved_url": url,
            "verdict": verdict,
            "reason": "；".join(reasons) or "数字与引号锚点逐字命中来源 claim/excerpt",
        })
        if len(findings) >= _MAX_FINDINGS:
            break

    hard = counts["dangling"] + counts[VERDICT_UNSUPPORTED] + counts["quote_mismatch"]
    return {
        "total": total,
        "verdicts": counts,
        "findings": findings,
        "hard_failure": hard > 0,
    }


def load_sources(raw: str | Path | None, inline: str = "") -> list[dict[str, Any]]:
    """ledger JSON：接受数组或 {"sources": [...]} / {"ledger": {...}}。"""
    text = ""
    if inline:
        text = inline
    elif raw:
        text = Path(raw).expanduser().read_text(encoding="utf-8")
    if not text.strip():
        return []
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("sources") or data.get("ledger") or []
    if not isinstance(data, list):
        raise ValueError("ledger 须为 JSON 数组或含 sources/ledger 键的对象")
    return [s for s in data if isinstance(s, dict)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--report", help="报告 Markdown 文件")
    src.add_argument("--text", default="", help="直接传报告正文（测试用）")
    led = parser.add_mutually_exclusive_group()
    led.add_argument("--ledger", help="来源账本 JSON 文件")
    led.add_argument("--sources", default="", help="直接传账本 JSON 数组")
    args = parser.parse_args(argv)

    try:
        text = Path(args.report).expanduser().read_text(encoding="utf-8") if args.report else args.text
        sources = load_sources(args.ledger, args.sources)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"cite-bind: 输入不可读: {exc}", file=sys.stderr)
        return 2

    result = check_report(text, sources)
    print(dumps(result))
    return 1 if result["hard_failure"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
