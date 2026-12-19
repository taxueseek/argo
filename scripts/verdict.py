#!/usr/bin/env python3
"""verdict.py — 字段级引用核验（Verify）：期望元数据 vs 权威记录逐字段比对。

与 evidence_loop 的分工（同名异义禁令）：
- 本模块回答「用户手中的引用是否对得上权威库」——书目字段核验，输出四态
  verified / mismatch / not_found / manual_needed；
- evidence_loop 回答「抓到正文后吸收分多少」——正文取证，字段名 verified_count
  指抓取验证数。两者独立命名空间（本模块顶层键用 citation_verdict），禁共用。
- DOI 能打开（HTTP 200）不等于引用正确：张冠李戴时题名/作者/年份 mismatch
  仍拦截，这是本模块存在的第一性理由。

字段范围与 Nature 同理但自研实现：publication 比 title/authors/year/journal/
doi/pmid/pmcid/arxiv_id/openalex_id/semantic_scholar_id；trial 比 nct_id/
title/status/sponsor。作者比对处理 et al. 截断、姓氏单名期望、「Family, Given」
与「Given Family」双序、单字母 given 名缩写；年份只认四位整数；标识符先规范化
再比（复用 identifier.canonical_identifier）。源码下限 3.9。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping, Sequence

import engine_states
from engine_states import (CITATION_FIELD_MATCH, CITATION_FIELD_MISSING, CITATION_FIELD_UNCHECKABLE, CITATION_MANUAL_NEEDED, CITATION_MISMATCH, CITATION_NOT_FOUND, CITATION_VERIFIED)
from identifier import canonical_identifier, canonical_doi

VERDICTS = (CITATION_VERIFIED, CITATION_MISMATCH, CITATION_NOT_FOUND, CITATION_MANUAL_NEEDED)

_PUBLICATION_FIELDS = frozenset({
    "title", "authors", "year", "journal", "doi", "pmid", "pmcid",
    "arxiv_id", "openalex_id", "semantic_scholar_id",
})
_TRIAL_FIELDS = frozenset({"nct_id", "title", "status", "sponsor", "overall_status"})
_IDENTIFIER_KIND = {
    "doi": "doi", "pmid": "pmid", "pmcid": "pmcid", "arxiv_id": "arxiv",
    "openalex_id": "openalex", "semantic_scholar_id": "semantic_scholar", "nct_id": "nct",
}
_FIELD_ALIASES = {"status": "overall_status"}


def verify_record(expected: Mapping[str, Any], actual: Mapping[str, Any] | None) -> dict[str, Any]:
    """期望 vs 权威记录 → {status, fields, method}。actual 为 None 表示标识符查无。"""
    if actual is None:
        return {"status": CITATION_NOT_FOUND, "fields": {}, "method": "identifier_lookup"}
    entity_type = str(actual.get("entity_type") or "publication")
    allowed = _TRIAL_FIELDS if entity_type == "trial" else _PUBLICATION_FIELDS
    fields: dict[str, dict[str, Any]] = {}
    for expected_field, expected_value in (expected or {}).items():
        if expected_field in {"entity_type", "record_id"} or expected_value in (None, "", [], {}):
            continue
        if expected_field not in allowed:
            fields[expected_field] = {"status": CITATION_FIELD_UNCHECKABLE}
            continue
        actual_field = _FIELD_ALIASES.get(expected_field, expected_field)
        actual_value = actual.get(actual_field)
        if actual_value in (None, "", [], {}):
            fields[expected_field] = {"status": CITATION_FIELD_MISSING}
            continue
        if _values_match(expected_field, expected_value, actual_value):
            fields[expected_field] = {"status": CITATION_FIELD_MATCH}
        else:
            fields[expected_field] = {"status": CITATION_MISMATCH, "expected": expected_value, "actual": _display_value(actual_value)}
    statuses = {f["status"] for f in fields.values()}
    if CITATION_MISMATCH in statuses:
        status = CITATION_MISMATCH
    elif not fields or statuses & {CITATION_FIELD_MISSING, CITATION_FIELD_UNCHECKABLE}:
        status = CITATION_MANUAL_NEEDED
    else:
        status = CITATION_VERIFIED
    return {"status": status, "fields": fields, "method": "identifier_lookup"}


def _display_value(value: Any) -> Any:
    if isinstance(value, list):
        out = []
        for item in value:
            if isinstance(item, dict):
                out.append(" ".join(p for p in (item.get("given") or "", item.get("family") or "") if p).strip() or str(item))
            else:
                out.append(str(item))
        return out
    return value


def _values_match(field: str, expected: Any, actual: Any) -> bool:
    if field == "authors":
        return _authors_match(expected, actual)
    if field == "year":
        return _year_value(expected) == _year_value(actual) and _year_value(expected) is not None
    if field in _IDENTIFIER_KIND:
        kind = _IDENTIFIER_KIND[field]
        exp_c = canonical_identifier(kind, expected)
        act_c = canonical_identifier(kind, actual)
        if field == "doi":
            exp_c, act_c = canonical_doi(exp_c), canonical_doi(act_c)
        return exp_c == act_c and bool(exp_c)
    return _normalize_text(expected) == _normalize_text(actual)


def _year_value(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return "".join(ch for ch in text if ch.isalnum() or ch.isspace()).strip()


# --------------------------------------------------------------------------
# 作者比对：et al. 截断不参与；双序与缩写容忍；纯姓氏期望只认姓（防双向反转误配）
# --------------------------------------------------------------------------

def _author_tokens(value: Any) -> list[str]:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    cleaned = "".join(ch if ch.isalnum() else " " for ch in text)
    return cleaned.split()


def _raw_author_items(value: Any) -> list[Any]:
    values = list(value) if isinstance(value, Sequence) and not isinstance(value, (str, bytes)) else [value]
    cleaned: list[Any] = []
    for item in values:
        if isinstance(item, str):
            stripped = re.sub(r"(?:,?\s+|^)et\s+al\.?$", "", item.strip(), flags=re.I)
            if _author_tokens(stripped):
                cleaned.append(stripped)
        elif isinstance(item, Mapping):
            if any(item.get(k) for k in ("name", "full_name", "family", "given")):
                cleaned.append(item)
        elif _author_tokens(item):
            cleaned.append(item)
    return cleaned


def _authors_match(expected: Any, actual: Any) -> bool:
    exp_items = _raw_author_items(expected)
    act_items = _raw_author_items(actual)
    if not exp_items or not act_items or len(exp_items) > len(act_items):
        return False
    return all(_single_author_matches(e, a) for e, a in zip(exp_items, act_items[:len(exp_items)]))


def _extract_author_parts(item: Any) -> tuple[tuple[list[str], list[str]] | None, list[str]]:
    if isinstance(item, Mapping):
        family = _author_tokens(item.get("family") or "")
        given = _author_tokens(item.get("given") or "")
        if family:
            return (family, given), [*given, *family]
        raw = str(item.get("name") or item.get("full_name") or "")
    else:
        raw = str(item or "")
    if "," in raw:
        family_part, given_part = raw.split(",", 1)
        family, given = _author_tokens(family_part), _author_tokens(given_part)
        if family:
            return (family, given), [*given, *family]
    return None, _author_tokens(raw)


def _candidate_name_forms(comma_parts: tuple[list[str], list[str]] | None, tokens: list[str], *, allow_reversed: bool) -> list[tuple[str, list[str]]]:
    if comma_parts is not None:
        family, given = comma_parts
        return [(" ".join(family), given)]
    if len(tokens) == 1:
        return [(tokens[0], [])]
    forms: list[tuple[str, list[str]]] = [(tokens[-1], tokens[:-1])]
    if allow_reversed:
        forms.append((tokens[0], tokens[1:]))
    return forms


def _given_tokens_match(expected_given: list[str], actual_given: list[str]) -> bool:
    if not expected_given or not actual_given:
        return not expected_given and not actual_given
    for exp_tok, act_tok in zip(expected_given, actual_given):
        if exp_tok == act_tok:
            continue
        if len(exp_tok) == 1 and act_tok.startswith(exp_tok):
            continue
        if len(act_tok) == 1 and exp_tok.startswith(act_tok):
            continue
        return False
    return True


def _single_author_matches(expected: Any, actual: Any) -> bool:
    exp_comma, exp_tokens = _extract_author_parts(expected)
    act_comma, act_tokens = _extract_author_parts(actual)
    if not exp_tokens or not act_tokens:
        return False
    if exp_tokens == act_tokens:
        return True
    if len(exp_tokens) == 1 and exp_comma is None:
        surname = exp_tokens[0]
        if len(surname) < 2:
            return False
        if act_comma is not None:
            return surname == " ".join(act_comma[0]) or surname in act_comma[0]
        candidates = {act_tokens[-1]}
        if len(act_tokens[-1]) == 1 or len(act_tokens) >= 2:
            candidates.add(act_tokens[0])
        return surname in candidates
    exp_forms = _candidate_name_forms(exp_comma, exp_tokens, allow_reversed=True)
    act_forms = _candidate_name_forms(act_comma, act_tokens, allow_reversed=True)
    for idx_e, (exp_family, exp_given) in enumerate(exp_forms):
        for idx_a, (act_family, act_given) in enumerate(act_forms):
            if idx_e > 0 and idx_a > 0:
                continue  # 防双向反转把 Given 当 Family 误配（如 Yann S. vs Yann Sullivan）
            if exp_family == act_family and _given_tokens_match(exp_given, act_given):
                return True
    return False
