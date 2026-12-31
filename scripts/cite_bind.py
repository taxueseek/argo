#!/usr/bin/env python3
"""cite_bind.py — 报告引用句绑定核验（方案 A，hyperresearch citecheck 的 Argo 原创实现）。"""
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
_RULES: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parent / "cite_rules.json").read_text(encoding="utf-8")
)
_MARKER_KEY = _RULES["marker_key"]
_MARKER_SEPARATORS = _RULES["marker_separators"]
_MARKER_RE = re.compile(_RULES["marker_re"], re.I)
_UNPARSED_CITE_RE = re.compile(_RULES["unparsed_cite_re"], re.I)
_SENTENCE_SPLIT_RE = re.compile(_RULES["sentence_split_re"], re.I)
_MARKER_RANGE_RE = re.compile(_RULES["marker_range_re"], re.I)
_CODE_RE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
_QUOTE_RE = re.compile(_RULES["quote_re"])
_NUMBER_RE = re.compile(_RULES["number_re"], re.I)
_MAGNITUDE_WORDS = tuple(_RULES["magnitude_words"])
_COMPACT_SUFFIX_RE = re.compile(_RULES["compact_suffix_re"], re.I)
_RANGE_SPACE_RE = re.compile(_RULES["range_space_re"])
_NUMERIC_UNITS = _RULES["numeric_units"]
_MAGNITUDE_TAIL = set(_RULES["magnitude_tail"])
_SIGNS = set("+-")
_CJK_UNIT_TAIL = set("年月日季度个项条份页章节次人元万亿千百倍")
_NUMERIC_LAYOUT_RE = re.compile(
    rf"(?<=[$¥￥€£])[ \t]+(?=[0-9+-])"
    rf"|(?<=[0-9$¥￥€£])[ \t]+(?=[{_NUMERIC_UNITS}])"
    rf"|(?<=[{_NUMERIC_UNITS}])[ \t]+(?=[{_NUMERIC_UNITS}])"
)
_SIGN_SPACE_RE = re.compile(_RULES["sign_space_re"])
_CURRENCY_SIGN_RE = re.compile(_RULES["currency_sign_re"])
_UNICODE_MINUS_RE = re.compile(_RULES["unicode_minus_re"])
_THOUSANDS_RE = re.compile(_RULES["thousands_re"])
_PERCENT_WORD_RE = re.compile(_RULES["percent_word_re"], re.I)
_LABEL_CONTEXT_RE = re.compile(_RULES["label_context_re"], re.I)
_SINGLE_DIGIT_RE = re.compile(r"\d")
_LABEL_TAIL_RE = re.compile(r"[\s个项条份页章节]")
_RANGE_DIGIT_RE = re.compile(r"\d[-–—]\d")

def _normalize_numeric_layout(text: str) -> str:
    """折叠数字与单位间的排版空白，并把粘连的正负号收成 ASCII。"""
    text = _UNICODE_MINUS_RE.sub("-", unicodedata.normalize("NFKC", text)); text = _PERCENT_WORD_RE.sub("%", text); text = _THOUSANDS_RE.sub("", text); text = _RANGE_SPACE_RE.sub(r"\1", text); text = _SIGN_SPACE_RE.sub(r"\1", text)
    text = _NUMERIC_LAYOUT_RE.sub("", text); return _CURRENCY_SIGN_RE.sub(r"\2\1", text)
VERDICT_UNSUPPORTED = engine_states.PROBE_UNSUPPORTED
_MAX_FINDINGS = 40
_MAX_SENTENCE = 500
_HARD_VERDICTS = ("dangling", VERDICT_UNSUPPORTED, "quote_mismatch")
_VERDICT_RANK = {
    "auto_pass": 0,
    "needs_review": 1,
    "quote_mismatch": 2,
    VERDICT_UNSUPPORTED: 3,
    "dangling": 4,
}

def _clip(text: str, limit: int = _MAX_SENTENCE) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit: return text
    cut = limit
    # 不要把数字串（含货币/小数/区间/单位）截成半截；优先退到标点或空白边界。
    for match in _NUMBER_RE.finditer(text):
        if match.start() < cut < match.end():
            cut = match.start(); break
    if cut <= 0: cut = limit
    for idx in range(cut, max(0, cut - 80), -1):
        if text[idx - 1] in " ,，;；。!?！？、":
            cut = idx; break
    return text[:cut].rstrip()

def _source_text(source: dict[str, Any]) -> str:
    """ledger source 的可核验文本：claim + excerpt；缺 excerpt 时仅 claim。"""
    parts = [str(source.get("claim") or "")]; excerpt = str(source.get("excerpt") or "")
    if excerpt and excerpt != "No excerpt supplied.":
        parts.append(excerpt)
    return "\n".join(parts)

def _sentences(text: str) -> list[str]:
    """按中英文句末标点切句，保留引用标记所在的完整句。"""
    out: list[str] = []
    for raw in _SENTENCE_SPLIT_RE.split(text):
        s = re.sub(r"^\s*[-*•]+\s+", "", raw.strip())
        if s:
            out.append(s)
    return out

def _is_label_like(sentence: str, start: int, end: int) -> bool:
    before = sentence[max(0, start - 24):start]
    token = sentence[start:end].strip()
    if _LABEL_CONTEXT_RE.search(before):
        return True
    if _SINGLE_DIGIT_RE.fullmatch(token) and end < len(sentence):
        tail = sentence[end:end + 2]
        if _LABEL_TAIL_RE.match(tail):
            return True
    return False

def _numeric_claims(sentence: str) -> list[str]:
    """抽取数字断言；要求完整数字串（含单位）能在来源文本里逐字命中。"""
    out: list[str] = []
    for match in _NUMBER_RE.finditer(sentence):
        token = match.group(0).strip()
        if not token or _is_label_like(sentence, match.start(), match.end()):
            continue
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

def _unique_markers(sentence: str) -> list[str]:
    """拆出句内全部引用键；括号组 [S1, S2] / (S1; S2) 拆成各键，升序范围 [S1-S3] 展开中间键。"""
    markers: list[str] = []
    for group in _MARKER_RE.findall(sentence):
        for match in _MARKER_RANGE_RE.finditer(group):
            p1, n1_s, p2, n2_s = match.groups(); p1 = p1.upper(); n1 = int(n1_s)
            if p2 and n2_s:
                p2 = p2.upper(); n2 = int(n2_s)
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
    word_at = after_at + 1 if after == " " else after_at; probe_lower = probe.lower()
    for word in _MAGNITUDE_WORDS:
        if body[word_at:word_at + len(word)].lower() == word and not probe_lower.endswith(word):
            end = word_at + len(word)
            if end == len(body) or not body[end].isalpha():
                return True
    if _COMPACT_SUFFIX_RE.match(body, after_at) and not _COMPACT_SUFFIX_RE.search(probe[-3:]):
        return True
    return after in "-–—" and after_at + 1 < len(body) and body[after_at + 1].isdigit() and not _RANGE_DIGIT_RE.search(probe)

def _contains_number(body: str, token: str) -> bool:
    """完整数字串命中。"""
    require_minus = token[:1] == "-"
    probe = token[1:] if token[:1] in _SIGNS else token
    if not probe:
        return False
    body_lower = body.lower(); probe_lower = probe.lower(); start = 0
    while True:
        index = body_lower.find(probe_lower, start)
        if index < 0:
            return False
        before = body[index - 1] if index else ""; after_at = index + len(probe); after = body[after_at] if after_at < len(body) else ""
        longer_before = before.isdigit() or (before in {".", ","} and index >= 2 and body[index - 2].isdigit())
        # 中文日期/量词结尾的 token（如「2026年」）后面紧跟数字（「2026年12月」）不算更长的数字
        unit_tail = probe[-1] in _CJK_UNIT_TAIL
        longer_after = (after.isdigit() and not unit_tail) or (
            after in {".", ","} and after_at + 1 < len(body) and body[after_at + 1].isdigit()
        )
        range_hyphen = before == "-" and index >= 2 and body[index - 2].isdigit(); minus_before = before == "-" and not range_hyphen; magnitude_extension = _magnitude_extension(body, probe, after, after_at)
        sign_ok = minus_before if require_minus else not minus_before
        if not longer_before and not longer_after and not magnitude_extension and sign_ok:
            return True
        start = index + 1

def _anchor_issue(body: str, numeric: list[str], quoted: list[str], *, normalized: bool = False) -> tuple[str | None, str]:
    """锚点对照已解析来源的并集。正文为空时不把缺数字说成伪造。"""
    if not normalized:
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

def _citation_rates(counts: dict[str, int], supported: int, cited: int, effective: int) -> dict[str, Any]:
    """ALCE 双率（派生于逐句判定）：

    recall = 有机器可验锚点的论断句中，数字与引号锚点全部命中的比例
      （auto_pass / (auto_pass + 硬失败句数)；悬空与伪造句均入分母且不入分子，
      纯叙述句 needs_review 不入分母——它们没有可验锚点，
      计入会把「无数字的正文」误判为低召回）。
    precision = 全部引用出现中，落在通过句且来源实际可解析的占比
      （effective / cited；悬空标记与未解析写法不计有效）。
    无分母时为 None（不可计算），不得伪装成 0。"""
    hard = counts.get("dangling", 0) + counts.get(VERDICT_UNSUPPORTED, 0) + counts.get("quote_mismatch", 0)
    recall_den = counts.get("auto_pass", 0) + hard
    return {
        "citation_recall": round(counts.get("auto_pass", 0) / recall_den, 4) if recall_den else None,
        "citation_precision": round(effective / cited, 4) if cited else None,
        "supported_sentences": supported,
        "cited_markers": cited,
        "effective_citations": effective,
    }

def _store_finding(findings: list[dict[str, Any]], finding: dict[str, Any]) -> bool:
    """明细最多 40 条。超出后仍用硬失败替换样本里的软判定，避免样本全是通过句。"""
    if len(findings) < _MAX_FINDINGS:
        findings.append(finding); return False
    if finding["verdict"] in _HARD_VERDICTS:
        for index in range(len(findings) - 1, -1, -1):
            if findings[index]["verdict"] not in _HARD_VERDICTS:
                findings[index] = finding; break
    return True

def check_report(
    text: str,
    sources: list[dict[str, Any]],
    *,
    review_narrative: bool = True,
) -> dict[str, Any]:
    """逐句核验引用绑定。返回结构化判定，供 CLI 与 wide_research.merge 共用。"""
    findings: list[dict[str, Any]] = []
    counts = {"auto_pass": 0, "needs_review": 0, VERDICT_UNSUPPORTED: 0,
              "dangling": 0, "quote_mismatch": 0}
    total = 0; truncated = False
    cited_markers = 0; effective_citations = 0
    source_by_key: dict[str, dict[str, Any]] = {}
    for source in sources:
        k = str(source.get("key") or "").upper()
        if k and k not in source_by_key:
            source_by_key[k] = source
    norm_source_text: dict[str, str] = {}
    for raw_sentence in _sentences(_CODE_RE.sub(" ", text)):
        markers = _unique_markers(raw_sentence); unparsed = _unparsed_citations(raw_sentence)
        if not markers and not unparsed:
            continue
        stripped = _UNPARSED_CITE_RE.sub("", _MARKER_RE.sub("", raw_sentence)); sentence = _normalize_numeric_layout(_clip(stripped))
        resolved: list[dict[str, Any]] = []
        resolved_texts: list[str] = []
        dangling: list[str] = []
        for marker in markers:
            uk = marker.upper()
            source = source_by_key.get(uk)
            if source is None:
                dangling.append(marker)
            else:
                resolved.append(source)
                nt = norm_source_text.get(uk)
                if nt is None:
                    nt = _normalize_numeric_layout(_source_text(source))
                    norm_source_text[uk] = nt
                resolved_texts.append(nt)
        body = "\n".join(resolved_texts); numeric = _numeric_claims(sentence); quoted = _quoted_claims(sentence)
        if not review_narrative and not dangling and not numeric and not quoted and not unparsed:
            continue
        total += 1
        hit: list[str] = []
        reasons: list[str] = []
        if dangling:
            hit.append("dangling"); reasons.append("引用标记 " + "、".join(dangling) + " 在来源账本中无对应条目")
        if resolved:
            issue, why = _anchor_issue(body, numeric, quoted, normalized=True)
            if issue:
                hit.append(issue); reasons.append(why)
        if unparsed:
            hit.append("needs_review"); reasons.append("引用写法 " + "、".join(unparsed) + " 不受支持，无法机器核验")
        verbatim = False
        if not hit and not numeric and not quoted:
            probe = re.sub(r"[。！？!?；;，,]+$", "", " ".join(sentence.split())).strip()
            body_flat = " ".join(body.split())
            if len(probe) >= int(_RULES.get("exact_min_chars", 8)) and probe in body_flat:
                verbatim = True
        if not hit and not numeric and not quoted and not verbatim:
            hit.append("needs_review"); reasons.append("纯叙述句无数字/引号锚点，需人工复核语义")
        verdict = max(hit, key=_VERDICT_RANK.__getitem__) if hit else "auto_pass"; counts[verdict] += 1
        cited_markers += len(markers)
        if verdict == "auto_pass":
            effective_citations += len(resolved)
        finding = {
            "sentence": sentence,
            "marker": dangling[0] if dangling else (markers[0] if markers else unparsed[0]),
            "resolved_url": str(resolved[0].get("url") or "") if resolved else "",
            "verdict": verdict,
            "reason": "；".join(reasons) or ("整句逐字命中来源 claim/excerpt" if verbatim else "数字与引号锚点逐字命中来源 claim/excerpt"),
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
        **_citation_rates(counts, counts["auto_pass"], cited_markers, effective_citations),
    }

def combine_reports(*results: dict[str, Any] | None) -> dict[str, Any]:
    """合并正文与附录两次核验。计数相加；明细仍最多 40 条，且保留硬失败样本。"""
    counts = {"auto_pass": 0, "needs_review": 0, VERDICT_UNSUPPORTED: 0,
              "dangling": 0, "quote_mismatch": 0}
    findings: list[dict[str, Any]] = []
    total = 0; truncated = False
    cited_markers = 0; effective_citations = 0; supported_sentences = 0
    for result in results:
        if not result:
            continue
        total += int(result.get("total") or 0); verdicts = result.get("verdicts") or {}
        cited_markers += int(result.get("cited_markers") or 0)
        effective_citations += int(result.get("effective_citations") or 0)
        supported_sentences += int(result.get("supported_sentences") or 0)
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
        **_citation_rates(counts, supported_sentences, cited_markers, effective_citations),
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
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0]); src = parser.add_mutually_exclusive_group(); src.add_argument("--report", help="报告 Markdown 文件"); src.add_argument("--text", default="", help="直接传报告正文（测试用）")
    led = parser.add_mutually_exclusive_group(); led.add_argument("--ledger", help="来源账本 JSON 文件"); led.add_argument("--sources", default="", help="直接传账本 JSON 数组"); args = parser.parse_args(argv)
    try:
        text = Path(args.report).expanduser().read_text(encoding="utf-8") if args.report else args.text; sources = load_sources(args.ledger, args.sources)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"cite-bind: 输入不可读: {exc}", file=sys.stderr)
        return 2
    result = check_report(text, sources); print(dumps(result)); return 1 if result["hard_failure"] else 0
if __name__ == "__main__":
    raise SystemExit(main())
