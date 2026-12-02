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
    "unsupported":..,"dangling":..,"quote_mismatch":..},
   "findings":[{sentence, marker, resolved_url, verdict, reason}, ...],
   "hard_failure": bool, "truncated": bool}

同句内每一个引用标记都要能对上账本。数字与引号对照的是该句已解析来源
claim/excerpt 的并集，不把锚点指派给句中第一个标记。正负号和量级单位
（%、亿、万、千、倍，以及 million/billion/trillion/thousand、bn/mn、紧挨的 m/b/k）属于数字串。
区间整体成一个 token，单独的一端不得命中 2024-2025。findings 最多保留
40 条，且样本里要能看见硬失败；verdicts 与 hard_failure 覆盖全部句子。

引用标记的写法：单个 [S1]；括号组 [S1, S2] / [S1-S3] / [S1/S2] / [S1; S2] /
[S1 & S2] 组内每个键都要对上账本。圆括号、全角括号与全角方括号只是排版差异，
(S1, S2)、（S1）、【S1，S2】同样按账本核验。无法映射到账本键的纯数字方括号
[1]、[^1]、[1-3]、[1; 2] 不静默跳过，记 needs_review 提示人工复核——
门禁只降级，不放行它看不懂的东西。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cli_io import dumps  # noqa: E402
import engine_states  # noqa: E402

# 引用键：S1、S12（wide ledger）；N、N12（dossier 全局来源）。键内允许一个排版空白（[S 1]）。
_MARKER_KEY = r"[SN]\s?\d+"
# 括号组：[S1]、[S1, S2]、[S1-S3]、[S1/S2]、[S1; S2]、[S1 & S2]。findall 取整个组，再拆成键。
# 包裹符只是排版差异：圆括号 (S1, S2)、全角括号（S1）、全角方括号【S1，S2】里的键同样
# 能对上账本，按账本核验；此前这些写法整句静默跳过，组内的悬空键（(S1, S99)）直接逃过门禁。
_MARKER_SEPARATORS = r"\s*[,，/、;；&＆\-–—]\s*"
_MARKER_RE = re.compile(
    r"[\[【(（]\s*(" + _MARKER_KEY + r"(?:" + _MARKER_SEPARATORS + _MARKER_KEY + r")*)\s*[\]】)）]",
    re.I,
)
# 形似引用但无法映射到账本键的写法：纯数字方括号，含脚注、区间与各种分隔符
# （[1]、[^1]、[1, 2]、[1-3]、[1; 2]）。记 needs_review，不静默跳过。
_UNPARSED_CITE_RE = re.compile(
    r"\[\s*\^?\d+(?:\s*[,，;；/、\-–—]\s*\^?\d+)*\s*\]",
    re.I,
)
# 围栏代码块与行内代码：其中的 arr[1]、[S1] 字面量不是引用断言。
_CODE_RE = re.compile(r"```.*?```|`[^`\n]*`", re.S)

# 引号内容：中文直角引号、弯引号、英文双引号。单引号与短词组不做数字/引号断言。
_QUOTE_RE = re.compile(r"「([^」]{2,})」|“([^”]{2,})”|\"([^\"]{2,})\"")

# 数字与紧邻单位/货币符号一起提取；带年份、百分比、金额、小数、千分位、
# 版本、比率等完整数字串。负号必须一致：-18% 不得命中 +18% 或 18%，
# 18% 不得命中 -18%。正号可省略：+18% 与 18% 互相命中。
# 紧挨数字的连字符若前面还是数字（2024-2025）是区间，不是负号。
# 多段点号串（12.01.2024、1.2.3）整体成一个 token，不能只取前半段去匹配。
# 单个数字且后接中文字符/空格的标签型数字（Step 1、GPT-4、第 1 页）由 _is_label_like 排除。
_NUMBER_RE = re.compile(
    r"(?:(?<!\d)[+-])?(?:[$¥￥€£]\s*)?(?:(?<!\d)[+-])?\d[\d,]*(?:\.\d+)*"
    r"(?:[-–—]\d[\d,]*(?:\.\d+)*)?"
    r"(?:\s*(?:%|％|亿|万|千|万分之|个百分点|pp|bps|倍|人|元|美元|件|次|年|月|日|季度|Q[1-4]"
    r"|million|billion|trillion|thousand|bn|mn|[mbk]\b))?",
    re.I,
)
_MAGNITUDE_WORDS = ("million", "billion", "trillion", "thousand")
_COMPACT_SUFFIX_RE = re.compile(r"(?i)(?:bn|mn|[mbk])(?![A-Za-z])")
_RANGE_SPACE_RE = re.compile(r"(?<=\d)\s*([-–—])\s*(?=\d)")
_NUMERIC_UNITS = "%％亿万千百bpspp倍人元美元件次年月日季度Q"
# 改变数量级的尾巴。18 不得命中 18%，100 不得命中 100亿。年/月/日/元不在此列。
_MAGNITUDE_TAIL = set("%％亿万千倍")
_SIGNS = set("+-")
_NUMERIC_LAYOUT_RE = re.compile(
    rf"(?<=[$¥￥€£])[ \t]+(?=[0-9+-])"
    rf"|(?<=[0-9$¥￥€£])[ \t]+(?=[{_NUMERIC_UNITS}])"
    rf"|(?<=[{_NUMERIC_UNITS}])[ \t]+(?=[{_NUMERIC_UNITS}])"
)
_SIGN_SPACE_RE = re.compile(r"(?<!\d)([+-])[ \t]+(?=[$¥￥€£\d])")
_CURRENCY_SIGN_RE = re.compile(r"([$¥￥€£])([+-])(?=\d)")
_UNICODE_MINUS_RE = re.compile(r"[−﹣](?=[$¥￥€£\d])")
# 千分位逗号：1,000 与 1000 是同一个数，不能因排版差异判伪造。只认「前面是数字、
# 后面恰好三位且不再跟数字」的逗号，12,34 与 1,0000 这类不成组的写法不动。
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
# 百分号拼写：18 percent / 18 per cent / 18 pct / 18-percent 与 18% 是同一个数。
_PERCENT_WORD_RE = re.compile(r"(?<=\d)[ \t]*(?:-[ \t]*)?(?:percent|per[ \t]+cent|pct)\b", re.I)


def _normalize_numeric_layout(text: str) -> str:
    """折叠数字与单位间的排版空白，并把粘连的正负号收成 ASCII。

    不把相邻独立数字拼成一个数，也不把「2024 - 2025」收成负数。
    千分位逗号与百分号拼写在这里归一，报告与来源两侧走同一条规则。
    """
    text = _UNICODE_MINUS_RE.sub("-", unicodedata.normalize("NFKC", text))
    text = _PERCENT_WORD_RE.sub("%", text)
    text = _THOUSANDS_RE.sub("", text)
    # 先收区间空白，避免「2024 - 2025」被收成负数 -2025。
    text = _RANGE_SPACE_RE.sub(r"\1", text)
    text = _SIGN_SPACE_RE.sub(r"\1", text)
    text = _NUMERIC_LAYOUT_RE.sub("", text)
    return _CURRENCY_SIGN_RE.sub(r"\2\1", text)

# 标签型数字上下文：版本、步骤、序号、章节等非断言数字。
_LABEL_CONTEXT_RE = re.compile(
    r"(?:step|version|v|gpt|claude|ieee|iso|rfc|http|https|第|章节|页|图|表|条|款|项|公司|型号|编号|"
    r"code|model|api|sdk|python|node|java|chrome|windows|ios|android)\s*[-#]?\s*$",
    re.I,
)

VERDICT_UNSUPPORTED = engine_states.PROBE_UNSUPPORTED

_MAX_FINDINGS = 40
_MAX_SENTENCE = 500
_HARD_VERDICTS = ("dangling", VERDICT_UNSUPPORTED, "quote_mismatch")
# 一句一个判定。悬空标记优先于锚点未命中：标记对不上时，数字再对也不能放行。
_VERDICT_RANK = {
    "auto_pass": 0,
    "needs_review": 1,
    "quote_mismatch": 2,
    VERDICT_UNSUPPORTED: 3,
    "dangling": 4,
}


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
    """按中英文句末标点切句，保留引用标记所在的完整句。

    分号落在引用组内部（[S1; S2]、[S1; S2; S3]、[1; 2; 3]）时不切：切开后两半都认不出，
    整组静默跳过，组内的悬空键 [S1; S99; S2] 会逃过门禁。"""
    chunks = re.split(
        r"(?<=[。！？!?\n])|(?<=[;；])(?!\s*(?:[SN]\s?|\^)?\d+(?:\s*[,，/、;；&＆\-–—]\s*(?:[SN]\s?|\^)?\d+)*\s*[\]】)）])",
        text,
        flags=re.I,
    )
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


_MARKER_RANGE_RE = re.compile(r"([SN])\s?(\d+)(?:\s*[-–—]\s*([SN])\s?(\d+))?", re.I)


def _unique_markers(sentence: str) -> list[str]:
    """拆出句内全部引用键；括号组 [S1, S2] / (S1; S2) 拆成各键，升序范围 [S1-S3] 展开中间键。"""
    markers: list[str] = []
    for group in _MARKER_RE.findall(sentence):
        for match in _MARKER_RANGE_RE.finditer(group):
            p1, n1_s, p2, n2_s = match.groups()
            p1 = p1.upper()
            n1 = int(n1_s)
            if p2 and n2_s:
                p2 = p2.upper()
                n2 = int(n2_s)
                if p1 == p2 and 0 < n2 - n1 <= 20:
                    expanded = [f"{p1}{k}" for k in range(n1, n2 + 1)]
                else:
                    expanded = [f"{p1}{n1}", f"{p2}{n2}"]
            else:
                expanded = [f"{p1}{n1}"]
            for key in expanded:
                if key not in markers:
                    markers.append(key)
    return markers


def _unparsed_citations(sentence: str) -> list[str]:
    """形似引用但无法映射到账本键的片段，如 [1]、[^1]、[1-3]、[1; 2]。"""
    return [m for m in _UNPARSED_CITE_RE.findall(sentence)][:4]


def _magnitude_extension(body: str, probe: str, after: str, after_at: int) -> bool:
    """18 不得命中 18 million / 18bn / 18%，2024 不得命中 2024-2025。"""
    if after in _MAGNITUDE_TAIL and probe[-1:] not in _MAGNITUDE_TAIL:
        return True
    if after.isalpha() and _COMPACT_SUFFIX_RE.search(probe[-3:]):
        return True
    word_at = after_at + 1 if after == " " else after_at
    probe_lower = probe.lower()
    for word in _MAGNITUDE_WORDS:
        if body[word_at:word_at + len(word)].lower() == word and not probe_lower.endswith(word):
            end = word_at + len(word)
            if end == len(body) or not body[end].isalpha():
                return True
    if _COMPACT_SUFFIX_RE.match(body, after_at) and not _COMPACT_SUFFIX_RE.search(probe[-3:]):
        return True
    return after in "-–—" and after_at + 1 < len(body) and body[after_at + 1].isdigit() and not re.search(r"\d[-–—]\d", probe)


def _contains_number(body: str, token: str) -> bool:
    """完整数字串命中。

    负号必须一致，正号可以不写。更长的数字（18% / 118%，100 / 1000 或 100.5）
    和少写的量级单位（100 / 100亿）仍然拒绝。数字之间的连字符（2024-2025）不是负号。
    """
    require_minus = token[:1] == "-"
    probe = token[1:] if token[:1] in _SIGNS else token
    if not probe:
        return False
    body_lower = body.lower()
    probe_lower = probe.lower()
    start = 0
    while True:
        index = body_lower.find(probe_lower, start)
        if index < 0:
            return False
        before = body[index - 1] if index else ""
        after_at = index + len(probe)
        after = body[after_at] if after_at < len(body) else ""
        longer_before = before.isdigit() or (before in {".", ","} and index >= 2 and body[index - 2].isdigit())
        longer_after = after.isdigit() or (
            after in {".", ","} and after_at + 1 < len(body) and body[after_at + 1].isdigit()
        )
        range_hyphen = before == "-" and index >= 2 and body[index - 2].isdigit()
        minus_before = before == "-" and not range_hyphen
        magnitude_extension = _magnitude_extension(body, probe, after, after_at)
        sign_ok = minus_before if require_minus else not minus_before
        if not longer_before and not longer_after and not magnitude_extension and sign_ok:
            return True
        start = index + 1


def _anchor_issue(body: str, numeric: list[str], quoted: list[str]) -> tuple[str | None, str]:
    """锚点对照已解析来源的并集。正文为空时不把缺数字说成伪造。"""
    body = _normalize_numeric_layout(body)
    if not body.strip():
        return "needs_review", "来源无 claim/excerpt，无法机器核验"
    for token in numeric:
        if not _contains_number(body, token):
            return VERDICT_UNSUPPORTED, f"数字串「{token}」未在来源 claim/excerpt 完整出现"
    quote_body = " ".join(body.split()) if quoted else ""
    for quote in quoted:
        if quote not in quote_body:
            return "quote_mismatch", f"引号内容「{_clip(quote, 60)}」未在来源 claim/excerpt 逐字出现"
    return None, ""


def _store_finding(findings: list[dict[str, Any]], finding: dict[str, Any]) -> bool:
    """明细最多 40 条。超出后仍用硬失败替换样本里的软判定，避免样本全是通过句。"""
    if len(findings) < _MAX_FINDINGS:
        findings.append(finding)
        return False
    if finding["verdict"] in _HARD_VERDICTS:
        for index in range(len(findings) - 1, -1, -1):
            if findings[index]["verdict"] not in _HARD_VERDICTS:
                findings[index] = finding
                break
    return True


def check_report(
    text: str,
    sources: list[dict[str, Any]],
    *,
    review_narrative: bool = True,
) -> dict[str, Any]:
    """逐句核验引用绑定。返回结构化判定，供 CLI 与 wide_research.merge 共用。

    规则（机械、可解释）：
    - 句内每一个引用标记都要在账本里有 key；任一悬空 → dangling（硬失败）。
    - 数字与引号对照该句已解析来源 claim/excerpt 的并集，不指派给第一个标记。
    - 并集里缺完整数字串 → unsupported；缺逐字引号 → quote_mismatch。
    - 来源正文为空，或纯叙述没有数字/引号锚点 → needs_review（警告）。
    - 纯数字方括号等无法映射到账本键的写法（[1]、[^1]、[1-3]）→ needs_review
      （警告），不静默跳过；同一句另有悬空标记时取更严的 dangling。
      圆括号 / 全角括号包裹的键 (S1)、（S1）、【S1，S2】按账本正常核验。
    - 悬空与锚点缺失同时出现时，判定取更严的一档，原因两条都保留。
    - 以上全过 → auto_pass。
    - review_narrative=False 时，已解析的纯叙述句不计入（caveat / 未决项
      里的「见 [S1]」不单独把整份报告降到 medium）。悬空、伪造数字、错引号
      和看不懂的写法仍然计入。
    """
    findings: list[dict[str, Any]] = []
    counts = {"auto_pass": 0, "needs_review": 0, VERDICT_UNSUPPORTED: 0,
              "dangling": 0, "quote_mismatch": 0}
    total = 0
    truncated = False

    for raw_sentence in _sentences(_CODE_RE.sub(" ", text)):
        markers = _unique_markers(raw_sentence)
        unparsed = _unparsed_citations(raw_sentence)
        if not markers and not unparsed:
            continue
        # 去掉句内引用标记与不受支持的引用写法后再做数字/引号判定，
        # 防 [S1] 与 [1] 里的编号被识别成数字断言。
        stripped = _UNPARSED_CITE_RE.sub("", _MARKER_RE.sub("", raw_sentence))
        sentence = _normalize_numeric_layout(_clip(stripped))

        resolved: list[dict[str, Any]] = []
        dangling: list[str] = []
        for marker in markers:
            source = _resolve(sources, marker)
            if source is None:
                dangling.append(marker)
            else:
                resolved.append(source)

        body = "\n".join(_source_text(source) for source in resolved)
        numeric = _numeric_claims(sentence)
        quoted = _quoted_claims(sentence)
        if not review_narrative and not dangling and not numeric and not quoted and not unparsed:
            continue
        total += 1
        hit: list[str] = []
        reasons: list[str] = []
        if dangling:
            hit.append("dangling")
            reasons.append("引用标记 " + "、".join(dangling) + " 在来源账本中无对应条目")
        if resolved:
            issue, why = _anchor_issue(body, numeric, quoted)
            if issue:
                hit.append(issue)
                reasons.append(why)
        if unparsed:
            hit.append("needs_review")
            reasons.append("引用写法 " + "、".join(unparsed) + " 不受支持，无法机器核验")
        if not hit and not numeric and not quoted:
            # 纯叙述句且来源有正文：机器不判语义，标待复核而非自动放行。
            hit.append("needs_review")
            reasons.append("纯叙述句无数字/引号锚点，需人工复核语义")

        verdict = max(hit, key=_VERDICT_RANK.__getitem__) if hit else "auto_pass"
        counts[verdict] += 1
        finding = {
            "sentence": sentence,
            "marker": dangling[0] if dangling else (markers[0] if markers else unparsed[0]),
            "resolved_url": str(resolved[0].get("url") or "") if resolved else "",
            "verdict": verdict,
            "reason": "；".join(reasons) or "数字与引号锚点逐字命中来源 claim/excerpt",
        }
        if _store_finding(findings, finding):
            truncated = True

    hard = counts["dangling"] + counts[VERDICT_UNSUPPORTED] + counts["quote_mismatch"]
    return {
        "total": total,
        "verdicts": counts,
        "findings": findings,
        "hard_failure": hard > 0,
        "truncated": truncated,
    }


def combine_reports(*results: dict[str, Any] | None) -> dict[str, Any]:
    """合并正文与附录两次核验。计数相加；明细仍最多 40 条，且保留硬失败样本。"""
    counts = {"auto_pass": 0, "needs_review": 0, VERDICT_UNSUPPORTED: 0,
              "dangling": 0, "quote_mismatch": 0}
    findings: list[dict[str, Any]] = []
    total = 0
    truncated = False
    for result in results:
        if not result:
            continue
        total += int(result.get("total") or 0)
        verdicts = result.get("verdicts") or {}
        for key in counts:
            counts[key] += int(verdicts.get(key) or 0)
        truncated = truncated or bool(result.get("truncated"))
        for finding in result.get("findings") or []:
            if _store_finding(findings, finding):
                truncated = True
    hard = counts["dangling"] + counts[VERDICT_UNSUPPORTED] + counts["quote_mismatch"]
    return {
        "total": total,
        "verdicts": counts,
        "findings": findings,
        "hard_failure": hard > 0,
        "truncated": truncated,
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
