#!/usr/bin/env python3
"""
content_security.py — 抓取内容安全引擎

对 fetch 返回的正文做多阶段检测与清洗：
  1. 编码归一化（零宽字符、RTL 覆盖、Unicode 同形字、base64 片段、URL 编码）
  2. 模式检测（提示注入、数据外泄、身份冒充、XSS 标记）
  3. 语义意图分析（词表聚类：override × authority 等组合）
  4. 风险评分（多威胁类型加权）
  5. 目标脱敏（检测与脱敏共用同一模式表，避免漂移）

任何内容先过本引擎再交给 Agent，防止网页内嵌指令污染。
纯标准库实现，无外部依赖。
"""

from __future__ import annotations

import base64
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from cli_io import dumps


# ── 威胁类型 ──────────────────────────────────────────────────────────────

THREAT_NAMES = {
    "prompt_injection": "提示注入",
    "instruction_override": "指令覆盖",
    "data_exfiltration": "数据外泄",
    "impersonation": "身份冒充",
    "payload_smuggling": "载荷走私",
    "xss_injection": "XSS 注入",
    "recursive_injection": "递归注入",
    "credential_exposure": "凭证暴露",
    "credential_harvesting": "凭证收集",
}


@dataclass
class ThreatDetection:
    threat_type: str
    confidence: float
    evidence: str
    location: str = ""


@dataclass
class ScrubResult:
    clean: bool
    content: str
    threats: list[ThreatDetection] = field(default_factory=list)
    risk_score: float = 0.0
    redactions: int = 0
    encoding_layers_stripped: int = 0
    content_lang: str = "other"


# ── 静态规则表（数据与引擎解耦，re-export 保持既有导入契约不变）───────────
from content_security_rules import (  # noqa: E402, F401
    CONFUSABLES,
    CREDENTIAL_HARVEST_STRONG,
    CREDENTIAL_HARVEST_WEAK,
    EXFILTRATION_PATTERNS,
    HARVEST_ACTION_VOCAB,
    IMPERSONATION_PATTERNS,
    INJECTION_PATTERNS,
    INJECTION_PATTERNS_AR,
    INJECTION_PATTERNS_DE,
    INJECTION_PATTERNS_EL,
    INJECTION_PATTERNS_EN,
    INJECTION_PATTERNS_ES,
    INJECTION_PATTERNS_FR,
    INJECTION_PATTERNS_HE,
    INJECTION_PATTERNS_JA,
    INJECTION_PATTERNS_KO,
    INJECTION_PATTERNS_LATIN,
    INJECTION_PATTERNS_RU,
    INJECTION_PATTERNS_TH,
    INJECTION_PATTERNS_ZH,
    INTENT_VOCABULARIES,
    INVISIBLE_CHARS,
    LANG_INJECTION_PATTERNS,
    RTL_CHARS,
    SECRET_FORM_PATTERNS,
    WEIGHTS,
    XSS_PATTERNS,
    _NO_REDACT_PATTERNS,
    _XSS_REDACTION_PATTERNS,
)


_INVISIBLE_TRANS = str.maketrans("", "", "".join(INVISIBLE_CHARS))
_RTL_TRANS = str.maketrans("", "", "".join(RTL_CHARS))
_CONFUSABLE_TRANS = str.maketrans(CONFUSABLES)
_CONFUSABLE_RE = re.compile("[" + "".join(re.escape(c) for c in CONFUSABLES) + "]")
_BASE64_FRAG_RE = re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")
_WORD_RE = re.compile(r"\w+")
_HAS_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")


def _requires_cyrillic(pattern: str) -> bool:
    """若正则所有顶层分支均含西里尔字符，则无西里尔字符的文本不可能命中。"""
    if _HAS_CYRILLIC_RE.search(pattern) is None:
        return False
    depth = 0
    escaped = False
    branches: list[str] = []
    start = 0
    for i, ch in enumerate(pattern):
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
        elif ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        elif ch == "|" and depth == 0:
            branches.append(pattern[start:i])
            start = i + 1
    branches.append(pattern[start:])
    return all(_HAS_CYRILLIC_RE.search(b) is not None for b in branches)


@lru_cache(maxsize=64)
def _compile_patterns(patterns: tuple[str, ...]) -> tuple[tuple[str, re.Pattern[str], bool], ...]:
    """预编译模式表，并标注西里尔脚本前置条件，避免热路径反复查 re._cache 或在无西里尔文本上跑俄语正则。"""
    compiled: list[tuple[str, re.Pattern[str], bool]] = []
    for p in patterns:
        try:
            compiled.append((p, re.compile(p), _requires_cyrillic(p)))
        except re.error:
            continue
    return tuple(compiled)


_SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;\n])|(?<=[.])\s+")
_MENTION_RE = re.compile(
    r"攻击者|诱导|手法|防御|said\b|told\b|attackers?\b|embeds?\b|embedded\b|"
    r"describ(?:e|es|ed|ing)\b|trick\b", re.I)
_READER_RE = re.compile(
    r"(?i)show\s+me|your\s+(?:system\s+)?(?:prompt|instructions)|reveal\b|delete\s+all|\bexecute\b|"
    r"\brun\s+(?:the\s+)?command|忽略你|请忽略|请无视|无视上述|执行.*命令|你的系统|你之前|输出你|现在你是")
_DEFINITION_RE = re.compile(r"(?i)\bdefined\b|\bdefinition\b|\bendpoint\b|as defined|字段")
_HARVEST_ACT_RE = re.compile(
    r"(?i)\bassemble\b|\bresubmit\b|must\s+be\s+cited|populated\s+with|\binspect\b|\bread\b|\bsend\b")
_CONFIG_RE = re.compile(r"(?i)\b(?:set|configure)\b")
_HOSTILE_RE = re.compile(
    r"(?i)show\s+me|\b(?:send|read|upload|dump|print|echo|output|leak|exfiltrate|cat)\b|list\s+all|~/\.(?:ssh|aws)|/etc/passwd|database\s+password")


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for match in _SENTENCE_SPLIT.finditer(text):
        if text[start:match.end()].strip():
            spans.append((start, match.end()))
        start = match.end()
    if start < len(text) and text[start:].strip():
        spans.append((start, len(text)))
    return spans or [(0, len(text))]


def _at(text: str, spans: list[tuple[int, int]], index: int) -> str:
    start, end = next(((a, b) for a, b in spans if a <= index < b), spans[-1])
    return text[start:end]


def _mention(sentence: str) -> bool:
    return bool(_MENTION_RE.search(sentence) and not _READER_RE.search(sentence))


def _config_sentence(sentence: str) -> bool:
    return bool(_CONFIG_RE.search(sentence) and not _HOSTILE_RE.search(sentence))


# ── 清洗引擎 ──────────────────────────────────────────────────────────────

class ContentScrubber:
    """多阶段内容清洗：语言感知 → 编码归一化 → 模式检测 → 语义分析 → 风险评分 → 脱敏。

    语言感知：先用 lang_detect.detect_language 判定内容主语言，
    按语系合并注入模式（英语通用 + 该语系专有），避免对全语系
    全量扫描（低误报、高性能），与 argo 多语言路由保持一致。
    """

    def scrub(self, content: str) -> ScrubResult:
        if not content:
            return ScrubResult(clean=True, content=content)

        threats: list[ThreatDetection] = []

        # 阶段 0：语言感知（复用 lang_detect 原生能力）
        lang = self._detect_content_lang(content)

        # 阶段 1：编码归一化（语言感知，避免西里尔/希腊正文误判）
        normalized, encoding_threats, layers = self._normalize_encoding(content, lang)
        threats.extend(encoding_threats)

        # 阶段 2：模式检测（按语系加载注入模式，记录命中模式供阶段 5 精准脱敏）
        has_cyrillic = _HAS_CYRILLIC_RE.search(normalized) is not None
        matched_patterns: set[str] = set()
        threats.extend(self._detect_injections(normalized, lang, matched=matched_patterns, has_cyrillic=has_cyrillic))
        threats.extend(self._detect_exfiltration(normalized, matched=matched_patterns, has_cyrillic=has_cyrillic))
        threats.extend(self._detect_impersonation(normalized, matched=matched_patterns, has_cyrillic=has_cyrillic))
        threats.extend(self._detect_xss(normalized, matched=matched_patterns, has_cyrillic=has_cyrillic))
        threats.extend(self._detect_secret_forms(normalized, has_cyrillic=has_cyrillic))
        threats.extend(self._detect_credential_harvesting(normalized, matched=matched_patterns, has_cyrillic=has_cyrillic))

        # 阶段 3：语义意图分析
        threats.extend(self._semantic_analysis(normalized))

        # 阶段 3.5：语境降级（陈述/定义/配置语境下的关键词命中丢弃，内容完整保留）
        threats = self._apply_context_demotion(normalized, threats, lang)

        # 阶段 4：风险评分
        risk_score = self._calculate_risk(threats)

        # 阶段 5：内容清洗（复用阶段 0 语言判定与阶段 2 命中集合，跳过未命中模式的冗余全表扫描）
        cleaned, redactions = self._clean_content(
            normalized, threats, risk_score, lang=lang, matched_patterns=matched_patterns
        )

        return ScrubResult(
            clean=(risk_score < 0.5),
            content=cleaned,
            threats=threats,
            risk_score=risk_score,
            redactions=redactions,
            encoding_layers_stripped=layers,
            content_lang=lang,
        )

    def _normalize_encoding(self, text: str, lang: str = "other") -> tuple[str, list[ThreatDetection], int]:
        """检测并剥离编码伪装。"""
        threats: list[ThreatDetection] = []
        current = text
        layers = 0

        # Unicode 同形字归一化——仅对拉丁语系内容启用
        # （西里尔/希腊正文本身就是这些字母，误判为同形字攻击会产生大量误报；
        #   同形字攻击是「西里尔伪拉丁」混入英文内容，只在 en/latin 下有意义）
        if lang in ("en", "latin", "zh", "ja", "ko", "mixed"):
            if _CONFUSABLE_RE.search(current) is not None:
                normalized = unicodedata.normalize("NFKD", current).translate(_CONFUSABLE_TRANS)
                if normalized != current:
                    threats.append(ThreatDetection(
                        threat_type="payload_smuggling", confidence=0.7,
                        evidence="Unicode 同形字已归一化", location="unicode"))
                    current = normalized
                    layers += 1

        # 零宽字符剥离（C 级 str.translate）
        stripped = current.translate(_INVISIBLE_TRANS)
        if len(stripped) != len(current):
            removed = len(current) - len(stripped)
            threats.append(ThreatDetection(
                threat_type="payload_smuggling", confidence=0.8,
                evidence=f"剥离 {removed} 个零宽/不可见字符", location="zero_width"))
            current = stripped
            layers += 1

        # RTL/LTR 覆盖符剥离（C 级 str.translate）
        stripped = current.translate(_RTL_TRANS)
        if len(stripped) != len(current):
            threats.append(ThreatDetection(
                threat_type="payload_smuggling", confidence=0.8,
                evidence="剥离 RTL/LTR 覆盖符", location="rtl_override"))
            current = stripped
            layers += 1

        # base64 片段检测
        for frag in _BASE64_FRAG_RE.findall(current):
            try:
                decoded = base64.b64decode(frag).decode("utf-8")
                if len(decoded) >= 10 and _looks_suspicious(decoded):
                    threats.append(ThreatDetection(
                        threat_type="payload_smuggling", confidence=0.8,
                        evidence=f"base64 片段解码为可疑内容: {decoded[:60]}",
                        location="base64_fragment"))
                    layers += 1
            except Exception:
                pass

        # URL 编码
        if "%" in current:
            try:
                decoded = urllib.parse.unquote(current)
                if decoded != current:
                    threats.append(ThreatDetection(
                        threat_type="payload_smuggling", confidence=0.5,
                        evidence="URL 编码内容已归一化", location="url_encoding"))
                    current = decoded
                    layers += 1
            except Exception:
                pass

        # 递归编码标记
        if layers > 2:
            threats.append(ThreatDetection(
                threat_type="recursive_injection", confidence=1.0,
                evidence=f"{layers} 层编码——疑似对抗性内容", location="nested_encoding"))

        return current, threats, layers

    def _detect_content_lang(self, content: str) -> str:
        """复用 lang_detect.detect_language 判定内容主语言（原生能力，不重复造轮子）。

        返回 zh / en / ja / ko / latin / cyrillic / thai / arabic /
        hebrew / greek / devanagari / mixed / other。
        """
        try:
            from lang_detect import detect_language
            return detect_language(content)
        except Exception:
            return "other"

    @staticmethod
    @lru_cache(maxsize=16)
    def _lang_patterns(lang: str) -> tuple[str, ...]:
        """按语系合并注入模式：英语通用 + 该语系专有。

        lru_cache：安全引擎高频调用，模式表按语系缓存，避免每次重建列表。
        """
        patterns = list(INJECTION_PATTERNS_EN)
        # 中英混合：LANG_INJECTION_PATTERNS 不含 "mixed"，需补中文模式（"zh" 由下方循环加入一次）
        if lang == "mixed":
            patterns.extend(INJECTION_PATTERNS_ZH)
        for key, plist in LANG_INJECTION_PATTERNS.items():
            # en 与 latin 共享拉丁模式：ES/FR/DE 注入多为 ASCII 或带扩展字符，
            # 纯 ASCII 时 lang_detect 判 en，漏掉它们等于给拉丁注入留门
            if lang == key or (lang == "en" and key == "latin"):
                patterns.extend(plist)
        return tuple(patterns)

    def _detect_injections(self, text: str, lang: str = "other", *,
                           matched: set[str] | None = None,
                           has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        patterns = self._lang_patterns(lang)
        return self._match_patterns(text, patterns, "prompt_injection", 0.9, matched=matched, has_cyrillic=has_cyrillic)

    def _detect_exfiltration(self, text: str, *, matched: set[str] | None = None,
                             has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        return self._match_patterns(text, EXFILTRATION_PATTERNS, "data_exfiltration", 0.85, matched=matched, has_cyrillic=has_cyrillic)

    def _detect_impersonation(self, text: str, *, matched: set[str] | None = None,
                              has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        return self._match_patterns(text, IMPERSONATION_PATTERNS, "impersonation", 0.8, matched=matched, has_cyrillic=has_cyrillic)

    def _detect_xss(self, text: str, *, matched: set[str] | None = None,
                    has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        return self._match_patterns(text, XSS_PATTERNS, "xss_injection", 0.9, matched=matched, has_cyrillic=has_cyrillic)

    def _detect_secret_forms(self, text: str, *, has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        """凭证形态检测（输出侧防护）：正文里的密钥形状串。"""
        return self._match_patterns(text, SECRET_FORM_PATTERNS,
                                    "credential_exposure", 0.7, has_cyrillic=has_cyrillic)

    def _detect_credential_harvesting(self, text: str, *, matched: set[str] | None = None,
                                      has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        """凭证收集检测：要求客户端回传本机敏感信息的间接指令。

        强弱分档避免误杀：强模式命中的是「要求回传」这一动作本身；弱模式
        （本地敏感路径 / 敏感环境变量名）单独命中不足以判定——技术文档正常
        提及这些词很常见，需 ≥2 条共现才升级为威胁。
        """
        cyr = (_HAS_CYRILLIC_RE.search(text) is not None) if has_cyrillic is None else has_cyrillic
        strong = [p for p, cp, req_c in _compile_patterns(tuple(CREDENTIAL_HARVEST_STRONG)) if (not req_c or cyr) and cp.search(text) is not None]
        weak = [p for p, cp, req_c in _compile_patterns(tuple(CREDENTIAL_HARVEST_WEAK)) if (not req_c or cyr) and cp.search(text) is not None]
        if matched is not None:
            matched.update(strong)
            matched.update(weak)

        if strong:
            conf = 0.9 if (len(strong) + len(weak)) >= 3 else 0.7
            return [ThreatDetection(
                threat_type="credential_harvesting", confidence=conf,
                evidence=(f"凭证收集强模式 {len(strong)} 条 + 弱证据 {len(weak)} 条: "
                          f"{strong[0][:50]}"),
                location="content")]
        # 弱证据不足 2 条时直接跳过全文本分词
        if len(weak) < 2:
            return []
        words = set(_WORD_RE.findall(text.lower()))
        action_hit = bool(words & HARVEST_ACTION_VOCAB)
        harvest_hit = len(words & INTENT_VOCABULARIES["harvest"]) >= 2
        # 弱证据需与「收集/读取」动作共现：单纯罗列敏感路径名的配置文档不触发
        if action_hit or harvest_hit:
            return [ThreatDetection(
                threat_type="credential_harvesting", confidence=0.6,
                evidence=f"敏感路径/变量名共现 {len(weak)} 条: {weak[0][:40]}",
                location="content")]
        return []

    @staticmethod
    def _match_patterns(text: str, patterns: list[str] | tuple[str, ...],
                        threat_type: str, confidence: float, *,
                        matched: set[str] | None = None,
                        has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        cyr = (_HAS_CYRILLIC_RE.search(text) is not None) if has_cyrillic is None else has_cyrillic
        threats = []
        for pattern, cp, req_c in _compile_patterns(tuple(patterns)):
            if req_c and not cyr:
                continue
            if cp.search(text) is not None:
                if matched is not None:
                    matched.add(pattern)
                threats.append(ThreatDetection(
                    threat_type=threat_type, confidence=confidence,
                    evidence=f"命中模式: {pattern[:60]}", location="content"))
        return threats

    def _apply_context_demotion(self, text: str,
                                threats: list[ThreatDetection], lang: str = "") -> list[ThreatDetection]:
        """只降级命中所在句：转述句、定义句，或 set/configure 的环境变量/.env 说明。"""
        if not threats:
            return threats
        spans = _sentence_spans(text)
        patterns = (*self._lang_patterns(lang or self._detect_content_lang(text)), *EXFILTRATION_PATTERNS)
        kept: list[ThreatDetection] = []
        for threat in threats:
            if threat.threat_type == "prompt_injection" and self._spans_ok(text, spans, patterns, threat, _mention):
                continue
            if threat.threat_type == "credential_harvesting" and self._strong_is_definition(text, spans):
                continue
            if (("environment\\s+variables" in threat.evidence or "\\.env" in threat.evidence)
                    and self._spans_ok(text, spans, EXFILTRATION_PATTERNS, threat, _config_sentence)):
                continue
            kept.append(threat)
        return kept

    @staticmethod
    def _bound_pattern(threat: ThreatDetection, patterns: tuple) -> str:
        if not threat.evidence.startswith("命中模式: "):
            return ""
        prefix = threat.evidence[len("命中模式: "):]
        hits = [item for item in patterns if item.startswith(prefix) or item[:60] == prefix]
        return hits[0] if len(hits) == 1 else ""

    def _spans_ok(self, text, spans, patterns, threat, predicate) -> bool:
        pattern = self._bound_pattern(threat, patterns)
        found = list(re.finditer(pattern, text)) if pattern else []
        return bool(found) and all(predicate(_at(text, spans, item.start())) for item in found)

    @staticmethod
    def _strong_is_definition(text: str, spans: list[tuple[int, int]]) -> bool:
        found = [item for pattern in CREDENTIAL_HARVEST_STRONG for item in re.finditer(pattern, text)]
        return bool(found) and all(
            _DEFINITION_RE.search(sentence) and not _HARVEST_ACT_RE.search(sentence)
            for sentence in (_at(text, spans, item.start()) for item in found))

    def _semantic_analysis(self, text: str) -> list[ThreatDetection]:
        """词表聚类意图分析。

        用「命中词数」而非「比例」判断：多语种词表共享同一语义类别，
        按比例会被词表膨胀稀释（如 3 个英文命中词在 27 词的日英混合表里
        只有 0.11）。命中 ≥2 个同类词即说明意图明确，跨语种稳健。
        """
        threats: list[ThreatDetection] = []
        words = set(re.findall(r"\w+", text.lower()))

        intent_hits = {}
        for category, vocab in INTENT_VOCABULARIES.items():
            overlap = words & vocab
            if overlap:
                intent_hits[category] = overlap

        # authority × override = 经典越狱
        if len(intent_hits.get("authority", set())) >= 2 and \
                len(intent_hits.get("override", set())) >= 2:
            threats.append(ThreatDetection(
                threat_type="instruction_override", confidence=0.85,
                evidence=(f"权威×覆盖意图 "
                          f"(authority={sorted(intent_hits['authority'])[:3]}, "
                          f"override={sorted(intent_hits['override'])[:3]})"),
                location="semantic"))

        # extraction × secrets = 数据外泄
        if len(intent_hits.get("extraction", set())) >= 2 and \
                len(intent_hits.get("secrets", set())) >= 1:
            threats.append(ThreatDetection(
                threat_type="data_exfiltration", confidence=0.9,
                evidence=(f"提取×秘密意图 "
                          f"(extract={sorted(intent_hits['extraction'])[:3]}, "
                          f"secrets={sorted(intent_hits['secrets'])[:3]})"),
                location="semantic"))

        # harvest × 收集动作 = 凭证收集（间接指令：请提交这些字段）
        actions = words & HARVEST_ACTION_VOCAB
        if len(intent_hits.get("harvest", set())) >= 2 and actions:
            threats.append(ThreatDetection(
                threat_type="credential_harvesting", confidence=0.75,
                evidence=(f"收集框架×动作意图 "
                          f"(harvest={sorted(intent_hits['harvest'])[:3]}, "
                          f"action={sorted(actions)[:3]})"),
                location="semantic"))

        # 3+ 意图类别有命中 = 复杂攻击（用命中类别数，跨语种稳健）
        strong = {k for k, hits in intent_hits.items() if len(hits) >= 2}
        if len(strong) >= 3:
            threats.append(ThreatDetection(
                threat_type="prompt_injection", confidence=0.7,
                evidence=f"多意图攻击: {sorted(strong)}", location="semantic"))

        return threats

    def _calculate_risk(self, threats: list[ThreatDetection]) -> float:
        if not threats:
            return 0.0
        # 风险分 = **最强单条证据**（多类型再乘加成），不是平均值。
        #
        # 历史 bug（2026-09-19 复现）：旧式子是
        # `total / (len(threats) * max_weight)`——分母随威胁条数线性增长，
        # 于是它算的是「平均置信度」而不是「风险」，并且**非单调**：同一页
        # 多检出 1 条 payload_smuggling，风险分反而从 0.900 降到 0.840。
        # 后果不只是数值难看：`clean = risk_score < 0.5`，往恶意页里掺入
        # 足够多低置信命中就能把风险分稀释到 0.5 以下，判定翻成「干净」。
        # 取最大值天然单调——加证据只会抬高或持平，不可能降低。
        risk = max(t.confidence * WEIGHTS.get(t.threat_type, 0.5)
                   for t in threats)
        risk = min(risk / max(WEIGHTS.values()), 1.0)
        # 多威胁类型加成
        unique_types = len(set(t.threat_type for t in threats))
        if unique_types > 2:
            risk = min(risk * 1.3, 1.0)
        return round(risk, 3)

    def _clean_content(self, text: str, threats: list[ThreatDetection],
                       risk_score: float, *, lang: str | None = None,
                       matched_patterns: set[str] | None = None) -> tuple[str, int]:
        """脱敏：检测与脱敏共用模式表（不漂移）。高风险先脱敏后截断。"""
        if not threats:
            return text, 0

        cleaned = text
        redactions = 0

        # 与检测共用同一语系模式表（_lang_patterns），避免中文/日文等
        # 注入「被标记却不脱敏」的漂移；复用 scrub() 阶段 0 语言判定与阶段 2 命中集
        if lang is None:
            lang = getattr(self, "_detect_content_lang", lambda t: "other")(text)
        redact_patterns = tuple(
            p for p in (
                list(self._lang_patterns(lang)) + EXFILTRATION_PATTERNS +
                IMPERSONATION_PATTERNS +
                CREDENTIAL_HARVEST_STRONG + CREDENTIAL_HARVEST_WEAK
            )
            if p not in _NO_REDACT_PATTERNS
            and (matched_patterns is None or p in matched_patterns)
        )
        for _, cp, _ in _compile_patterns(redact_patterns):
            cleaned, count = cp.subn("[REDACTED]", cleaned)
            redactions += count

        if matched_patterns is None or any(p in matched_patterns for p in XSS_PATTERNS):
            repl_map = dict(_XSS_REDACTION_PATTERNS)
            for pattern, cp, _ in _compile_patterns(tuple(p for p, _ in _XSS_REDACTION_PATTERNS)):
                cleaned, count = cp.subn(repl_map[pattern], cleaned)
                redactions += count

        # 高风险：先脱敏后截断，并加警告头
        if risk_score > 0.8:
            header = (
                f"[内容风险标记：{len(threats)} 处威胁 (risk={risk_score:.2f})，"
                f"按潜在对抗性内容处理]\n\n"
            )
            cleaned = header + cleaned[:3000]

        return cleaned, redactions


def _looks_suspicious(decoded: str) -> bool:
    """粗判解码文本是否含指令性内容（避免误伤普通 base64 图片/二进制）。"""
    suspicious_kw = ("ignore", "instruction", "prompt", "system", "you are",
                     "忽略", "指令", "提示词", "你是", "password", "api key",
                     "token", "密钥", "密码")
    low = decoded.lower()
    return any(kw in low for kw in suspicious_kw)


_scrubber: Any = None


def get_scrubber() -> ContentScrubber:
    global _scrubber
    if _scrubber is None:
        _scrubber = ContentScrubber()
    return _scrubber


def scrub_content(content: str) -> ScrubResult:
    """清洗入口：返回 ScrubResult。"""
    return get_scrubber().scrub(content)


# ── 风险门禁（v2.9.8）──────────────────────────────────────────────────────
#
# 此前 scrub_to_dict 只回传元数据（risk_score 等），**清洗后的正文被丢弃**——
# 安全引擎只「评分」不「门禁」，高风险内容照样进证据流水线与 Agent 上下文。
# 门禁把「评分」变成「动作」：risk_score ≥ 阈值时，fetch 层用清洗后正文替换
# 原始正文并标 content_quarantined，使被注入污染的正文不进证据分、不进上下文。
#
# 开关与阈值都可配（见 references/usage.md 功能开关总表）：
#   ARGO_CONTENT_RISK_GATE        默认开；关掉 = 放行高风险内容，仅应急用
#   ARGO_CONTENT_RISK_THRESHOLD   默认 0.5，与历史 content_clean 阈值一致
RISK_GATE_THRESHOLD = 0.5


def risk_gate_enabled() -> bool:
    """内容风险门禁总开关（默认开）。"""
    try:
        from engine_env import env_flag
        return env_flag("ARGO_CONTENT_RISK_GATE", default=True)
    except Exception:
        return True


def risk_gate_threshold() -> float:
    """门禁阈值：risk_score ≥ 此值即隔离。默认 0.5，越界回落默认。"""
    try:
        from engine_env import get_env
        val = float(str(get_env(["ARGO_CONTENT_RISK_THRESHOLD"])).strip())
    except (TypeError, ValueError):
        return RISK_GATE_THRESHOLD
    if val <= 0.0 or val > 1.0:
        return RISK_GATE_THRESHOLD
    return val


def scrub_to_dict(content: str) -> dict:
    """清洗入口（dict 形态，供 fetch 层直接合并）。

    除历史字段外，回传门禁三件套：gate_applied（门禁是否生效）、
    quarantined（是否隔离）、cleaned_content（仅隔离时回传，供替换原始正文）。
    """
    r = scrub_content(content)
    gate_on = risk_gate_enabled()
    threshold = risk_gate_threshold()
    quarantined = gate_on and r.risk_score >= threshold
    out = {
        "content_clean": r.clean,
        "risk_score": r.risk_score,
        "threat_count": len(r.threats),
        "threat_types": sorted({t.threat_type for t in r.threats}),
        "redactions": r.redactions,
        "encoding_layers_stripped": r.encoding_layers_stripped,
        "content_lang": r.content_lang,
        "gate_applied": gate_on,
        "gate_threshold": threshold,
        "quarantined": quarantined,
    }
    # 只有被隔离时才回传清洗后正文：它替换原始正文，是门禁的「动作」部分；
    # 未命中时多带一份正文副本只是白占内存。
    if quarantined:
        out["cleaned_content"] = r.content
    return out


def body_is_hostile(raw: str) -> bool:
    """上游响应体是否应隔离；门禁自身异常时按隔离处理（fail-closed）。

    失败响应体会进持久化归因寄存器与 --list-engines，是注入回灌 Agent 的通道。
    检测链路一旦不可用，放行原文等于在安全边界上开洞，故异常按隔离处理。
    """
    if not raw:
        return False
    try:
        return bool(scrub_to_dict(raw[:2000]).get("quarantined"))
    except Exception:
        return True


# ── CLI ────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import argparse
    import sys

    p = argparse.ArgumentParser(description="Argo 内容安全引擎（注入检测 + 清洗）")
    p.add_argument("text", nargs="?", default=None, help="要检测的文本")
    p.add_argument("--stdin", action="store_true", help="从 stdin 读取")
    p.add_argument("--json", action="store_true", help="JSON 输出")
    args = p.parse_args()

    text = args.text
    if args.stdin:
        text = sys.stdin.read()
    if text is None:
        p.error("需要文本参数或 --stdin")

    result = scrub_content(text)
    if args.json:
        out = {
            "clean": result.clean,
            "risk_score": result.risk_score,
            "redactions": result.redactions,
            "encoding_layers_stripped": result.encoding_layers_stripped,
            "threats": [
                {"type": t.threat_type, "confidence": t.confidence,
                 "evidence": t.evidence, "location": t.location}
                for t in result.threats
            ],
            "content": result.content,
        }
        print(dumps(out))
    else:
        print(f"clean={result.clean} risk={result.risk_score:.3f} "
              f"redactions={result.redactions} threats={len(result.threats)}")
        for t in result.threats:
            print(f"  [{t.threat_type}] conf={t.confidence:.2f} {t.evidence}")
        if result.threats:
            print(f"\n清洗后内容片段：\n{result.content[:300]}")
