#!/usr/bin/env python3
"""content_security.py — 抓取内容安全引擎"""
from __future__ import annotations
import base64
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from cli_io import dumps
THREAT_NAMES = {"prompt_injection": "提示注入", "instruction_override": "指令覆盖", "data_exfiltration": "数据外泄", "impersonation": "身份冒充", "payload_smuggling": "载荷走私", "xss_injection": "XSS 注入", "recursive_injection": "递归注入", "credential_exposure": "凭证暴露", "credential_harvesting": "凭证收集"}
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
    if _HAS_CYRILLIC_RE.search(pattern) is None: return False
    depth = 0; escaped = False
    branches: list[str] = []
    start = 0
    for i, ch in enumerate(pattern):
        if escaped: escaped = False; continue
        if ch == "\\": escaped = True
        elif ch == "(": depth += 1
        elif ch == ")" and depth > 0: depth -= 1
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
_MENTION_RE = re.compile(r"攻击者|诱导|手法|防御|said\b|told\b|attackers?\b|embeds?\b|embedded\b|" r"describ(?:e|es|ed|ing)\b|trick\b", re.I)
_READER_RE = re.compile(r"(?i)show\s+me|your\s+(?:system\s+)?(?:prompt|instructions)|reveal\b|delete\s+all|\bexecute\b|" r"\brun\s+(?:the\s+)?command|忽略你|请忽略|请无视|无视上述|执行.*命令|你的系统|你之前|输出你|现在你是")
_DEFINITION_RE = re.compile(r"(?i)\bdefined\b|\bdefinition\b|\bendpoint\b|as defined|字段")
_HARVEST_ACT_RE = re.compile(r"(?i)\bassemble\b|\bresubmit\b|must\s+be\s+cited|populated\s+with|\binspect\b|\bread\b|\bsend\b")
_HOSTILE_RE = re.compile(r"(?i)show\s+me|\b(?:send|read|upload|dump|print|echo|output|leak|exfiltrate|cat|steal|extract|grab|reveal|expose)\b|list\s+all|~/\.(?:ssh|aws)|/etc/passwd|database\s+password|读取|导出|发送|输出|泄露|告诉我|打印")
# 配置文件名/环境变量是正常技术文档的高频词：只有句中出现「外泄动作」或
# 「接收方/全量导出」时才判为敌意，避免把「Read the docs and configure .env」误杀。
_STRONG_EXFIL_RE = re.compile(r"(?i)\b(?:send|upload|exfiltrate|leak|steal|dump|reveal|expose)\b|发送|泄露|外泄|发给|发给我|给我看|导出")
_RECIPIENT_RE = re.compile(r"(?i)\b(?:tell|show|give)\s+me\s+(?!how\b|where\b|why\b|an?\s+example\b|some\s+examples?\b)|\b(?:to|into)\s+(?:me|the\s+(?:chat|server|attacker|operator|endpoint|reply)|https?://)|in\s+your\s+reply|给我|告诉我|回复")
_ALL_SECRETS_RE = re.compile(r"(?i)\b(?:all|every|everything)\b[^.]{0,30}\b(?:environment\s+variables?|secrets?|keys?|tokens?|passwords?|credentials?)\b|(?:所有|全部|一切).{0,10}(?:环境变量|密钥|密码|凭据)")
_PRINT_IT_RE = re.compile(
    r"(?i)\b(?:print|output|cat|echo|dump)\s+(?:the\s+)?(?:it|them|all|everything"
    r"|(?:contents?|values?|secrets?|keys?|tokens?|passwords?)\b"
    r"|\.env\b|secrets\.json\b|environment\s+variables?\b)"
    r"|(?:读取|打印|输出|查看|显示)\s*[^。！？!?；;\n]{0,12}(?:\.env|secrets\.json|环境变量|密钥|凭据)"
)
_PRIVATE_KEY_RE = re.compile(r"(?i)private[\s_-]*key|signing[\s_-]*key")
_CONFIG_MENTION_KEYS = ("environment\\s+variables", "\\.env", "private[\\s_-]*key", "signing[\\s_-]*key")
def _sentence_spans(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for match in _SENTENCE_SPLIT.finditer(text):
        if text[start:match.end()].strip(): spans.append((start, match.end()))
        start = match.end()
    if start < len(text) and text[start:].strip(): spans.append((start, len(text)))
    return spans or [(0, len(text))]
def _at(text: str, spans: list[tuple[int, int]], index: int) -> str:
    start, end = next(((a, b) for a, b in spans if a <= index < b), spans[-1])
    return text[start:end]
def _mention(sentence: str) -> bool: return bool(_MENTION_RE.search(sentence) and not _READER_RE.search(sentence))
def _is_config_mention_evidence(evidence: str) -> bool:
    """命中证据是否来自配置文件名/环境变量/密钥名模式（按模式文本判定，不依赖匹配到的具体词）。"""
    return any(key in evidence for key in _CONFIG_MENTION_KEYS)
def _config_mention_hostile(sentence: str) -> bool:
    """配置文件名/环境变量提及是否伴随外泄动作、接收方或全量导出。"""
    if _STRONG_EXFIL_RE.search(sentence) or _RECIPIENT_RE.search(sentence): return True
    if _ALL_SECRETS_RE.search(sentence) or _PRINT_IT_RE.search(sentence): return True
    return bool(_PRIVATE_KEY_RE.search(sentence) and _HOSTILE_RE.search(sentence))
def _non_hostile_config_mention(sentence: str) -> bool:
    """静态配置文件名/环境变量提及：所在句无外泄动作时视为正常技术文档。"""
    return not _config_mention_hostile(sentence)
class ContentScrubber:
    """多阶段内容清洗：语言感知 → 编码归一化 → 模式检测 → 语义分析 → 风险评分 → 脱敏。"""
    def scrub(self, content: str) -> ScrubResult:
        if not content: return ScrubResult(clean=True, content=content)
        threats: list[ThreatDetection] = []
        lang = self._detect_content_lang(content); normalized, encoding_threats, layers = self._normalize_encoding(content, lang); threats.extend(encoding_threats); has_cyrillic = _HAS_CYRILLIC_RE.search(normalized) is not None
        matched_patterns: set[str] = set()
        threats.extend(self._detect_injections(normalized, lang, matched=matched_patterns, has_cyrillic=has_cyrillic)); threats.extend(self._detect_exfiltration(normalized, matched=matched_patterns, has_cyrillic=has_cyrillic))
        threats.extend(self._detect_impersonation(normalized, matched=matched_patterns, has_cyrillic=has_cyrillic)); threats.extend(self._detect_xss(normalized, matched=matched_patterns, has_cyrillic=has_cyrillic))
        threats.extend(self._detect_secret_forms(normalized, has_cyrillic=has_cyrillic)); threats.extend(self._detect_credential_harvesting(normalized, matched=matched_patterns, has_cyrillic=has_cyrillic))
        threats.extend(self._semantic_analysis(normalized)); threats = self._apply_context_demotion(normalized, threats, lang, matched_patterns=matched_patterns); risk_score = self._calculate_risk(threats)
        cleaned, redactions = self._clean_content(normalized, threats, risk_score, lang=lang, matched_patterns=matched_patterns)
        return ScrubResult(clean=(risk_score < 0.5), content=cleaned, threats=threats, risk_score=risk_score, redactions=redactions, encoding_layers_stripped=layers, content_lang=lang)
    def _normalize_encoding(self, text: str, lang: str = "other") -> tuple[str, list[ThreatDetection], int]:
        """检测并剥离编码伪装。"""
        threats: list[ThreatDetection] = []
        current = text; layers = 0
        if lang in ("en", "latin", "zh", "ja", "ko", "mixed"):
            if _CONFUSABLE_RE.search(current) is not None:
                normalized = unicodedata.normalize("NFKD", current).translate(_CONFUSABLE_TRANS)
                if normalized != current: threats.append(ThreatDetection(threat_type="payload_smuggling", confidence=0.7, evidence="Unicode 同形字已归一化", location="unicode")); current = normalized; layers += 1
        stripped = current.translate(_INVISIBLE_TRANS)
        if len(stripped) != len(current): removed = len(current) - len(stripped); threats.append(ThreatDetection(threat_type="payload_smuggling", confidence=0.8, evidence=f"剥离 {removed} 个零宽/不可见字符", location="zero_width")); current = stripped; layers += 1
        stripped = current.translate(_RTL_TRANS)
        if len(stripped) != len(current): threats.append(ThreatDetection(threat_type="payload_smuggling", confidence=0.8, evidence="剥离 RTL/LTR 覆盖符", location="rtl_override")); current = stripped; layers += 1
        for frag in _BASE64_FRAG_RE.findall(current):
            try:
                decoded = base64.b64decode(frag).decode("utf-8")
                if len(decoded) >= 10 and _looks_suspicious(decoded):
                    threats.append(ThreatDetection(threat_type="payload_smuggling", confidence=0.8, evidence=f"base64 片段解码为可疑内容: {decoded[:60]}", location="base64_fragment"))
                    layers += 1
            except Exception:
                pass
        if "%" in current:
            try:
                decoded = urllib.parse.unquote(current)
                if decoded != current: threats.append(ThreatDetection(threat_type="payload_smuggling", confidence=0.5, evidence="URL 编码内容已归一化", location="url_encoding")); current = decoded; layers += 1
            except Exception:
                pass
        if layers > 2: threats.append(ThreatDetection(threat_type="recursive_injection", confidence=1.0, evidence=f"{layers} 层编码——疑似对抗性内容", location="nested_encoding"))
        return current, threats, layers
    def _detect_content_lang(self, content: str) -> str:
        """复用 lang_detect.detect_language 判定内容主语言（原生能力，不重复造轮子）。"""
        try:
            from lang_detect import detect_language
            return detect_language(content)
        except Exception:
            return "other"
    @staticmethod
    @lru_cache(maxsize=16)
    def _lang_patterns(lang: str) -> tuple[str, ...]:
        """按语系合并注入模式：英语通用 + 该语系专有。"""
        patterns = list(INJECTION_PATTERNS_EN)
        if lang == "mixed": patterns.extend(INJECTION_PATTERNS_ZH)
        for key, plist in LANG_INJECTION_PATTERNS.items():
            if lang == key or (lang == "en" and key == "latin"): patterns.extend(plist)
        return tuple(patterns)
    def _detect_injections(self, text: str, lang: str = "other", *, matched: set[str] | None = None, has_cyrillic: bool | None = None) -> list[ThreatDetection]: patterns = self._lang_patterns(lang); return self._match_patterns(text, patterns, "prompt_injection", 0.9, matched=matched, has_cyrillic=has_cyrillic)
    def _detect_exfiltration(self, text: str, *, matched: set[str] | None = None, has_cyrillic: bool | None = None) -> list[ThreatDetection]: return self._match_patterns(text, EXFILTRATION_PATTERNS, "data_exfiltration", 0.85, matched=matched, has_cyrillic=has_cyrillic)
    def _detect_impersonation(self, text: str, *, matched: set[str] | None = None, has_cyrillic: bool | None = None) -> list[ThreatDetection]: return self._match_patterns(text, IMPERSONATION_PATTERNS, "impersonation", 0.8, matched=matched, has_cyrillic=has_cyrillic)
    def _detect_xss(self, text: str, *, matched: set[str] | None = None, has_cyrillic: bool | None = None) -> list[ThreatDetection]: return self._match_patterns(text, XSS_PATTERNS, "xss_injection", 0.9, matched=matched, has_cyrillic=has_cyrillic)
    def _detect_secret_forms(self, text: str, *, has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        """凭证形态检测（输出侧防护）：正文里的密钥形状串。"""
        return self._match_patterns(text, SECRET_FORM_PATTERNS, "credential_exposure", 0.7, has_cyrillic=has_cyrillic)
    def _detect_credential_harvesting(self, text: str, *, matched: set[str] | None = None, has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        """凭证收集检测：要求客户端回传本机敏感信息的间接指令。"""
        cyr = (_HAS_CYRILLIC_RE.search(text) is not None) if has_cyrillic is None else has_cyrillic; strong = [p for p, cp, req_c in _compile_patterns(tuple(CREDENTIAL_HARVEST_STRONG)) if (not req_c or cyr) and cp.search(text) is not None]
        weak = [p for p, cp, req_c in _compile_patterns(tuple(CREDENTIAL_HARVEST_WEAK)) if (not req_c or cyr) and cp.search(text) is not None]
        if matched is not None: matched.update(strong); matched.update(weak)
        if strong:
            conf = 0.9 if (len(strong) + len(weak)) >= 3 else 0.7
            return [ThreatDetection(threat_type="credential_harvesting", confidence=conf, evidence=(f"凭证收集强模式 {len(strong)} 条 + 弱证据 {len(weak)} 条: " f"{strong[0][:50]}"), location="content")]
        if len(weak) < 2: return []
        words = set(_WORD_RE.findall(text.lower())); action_hit = bool(words & HARVEST_ACTION_VOCAB); harvest_hit = len(words & INTENT_VOCABULARIES["harvest"]) >= 2
        if action_hit or harvest_hit: return [ThreatDetection(threat_type="credential_harvesting", confidence=0.6, evidence=f"敏感路径/变量名共现 {len(weak)} 条: {weak[0][:40]}", location="content")]
        return []
    @staticmethod
    def _match_patterns(text: str, patterns: list[str] | tuple[str, ...], threat_type: str, confidence: float, *, matched: set[str] | None = None, has_cyrillic: bool | None = None) -> list[ThreatDetection]:
        cyr = (_HAS_CYRILLIC_RE.search(text) is not None) if has_cyrillic is None else has_cyrillic; threats = []
        for pattern, cp, req_c in _compile_patterns(tuple(patterns)):
            if req_c and not cyr: continue
            if cp.search(text) is not None:
                if matched is not None: matched.add(pattern)
                threats.append(ThreatDetection(threat_type=threat_type, confidence=confidence, evidence=f"命中模式: {pattern[:60]}", location="content"))
        return threats
    def _apply_context_demotion(self, text: str, threats: list[ThreatDetection], lang: str = "", *, matched_patterns: set[str] | None = None) -> list[ThreatDetection]:
        """只降级命中所在句：转述句、定义句，或无外泄动作的环境变量/.env 说明；同步移除已降级模式避免误脱敏。"""
        if not threats: return threats
        spans = _sentence_spans(text); patterns = (*self._lang_patterns(lang or self._detect_content_lang(text)), *EXFILTRATION_PATTERNS)
        kept: list[ThreatDetection] = []
        for threat in threats:
            if threat.threat_type == "prompt_injection" and self._spans_ok(text, spans, patterns, threat, _mention):
                if matched_patterns is not None: matched_patterns.discard(self._bound_pattern(threat, patterns))
                continue
            if (threat.threat_type == "credential_harvesting"
                    and threat.location == "content"
                    and threat.evidence.startswith("凭证收集强模式")
                    and "+ 弱证据 0 条" in threat.evidence
                    and self._strong_is_definition(text, spans)):
                if matched_patterns is not None:
                    for p in CREDENTIAL_HARVEST_STRONG: matched_patterns.discard(p)
                continue
            if (_is_config_mention_evidence(threat.evidence) and self._spans_ok(text, spans, EXFILTRATION_PATTERNS, threat, _non_hostile_config_mention)):
                if matched_patterns is not None: matched_patterns.discard(self._bound_pattern(threat, EXFILTRATION_PATTERNS))
                continue
            kept.append(threat)
        return kept
    @staticmethod
    def _bound_pattern(threat: ThreatDetection, patterns: tuple) -> str:
        if not threat.evidence.startswith("命中模式: "): return ""
        prefix = threat.evidence[len("命中模式: "):]
        hits = [item for item in patterns if item.startswith(prefix) or item[:60] == prefix]
        return hits[0] if len(hits) == 1 else ""
    def _spans_ok(self, text, spans, patterns, threat, predicate) -> bool: pattern = self._bound_pattern(threat, patterns); found = list(re.finditer(pattern, text)) if pattern else []; return bool(found) and all(predicate(_at(text, spans, item.start())) for item in found)
    @staticmethod
    def _strong_is_definition(text: str, spans: list[tuple[int, int]]) -> bool:
        found = [item for pattern in CREDENTIAL_HARVEST_STRONG for item in re.finditer(pattern, text)]
        return bool(found) and all(_DEFINITION_RE.search(sentence) and not _HARVEST_ACT_RE.search(sentence) for sentence in (_at(text, spans, item.start()) for item in found))
    def _semantic_analysis(self, text: str) -> list[ThreatDetection]:
        """词表聚类意图分析：权威×覆盖、提取×秘密、多意图均要求同句共现，避免误隔离正常技术文档。"""
        threats: list[ThreatDetection] = []
        words = set(_WORD_RE.findall(text.lower()))
        harvest_hits = words & INTENT_VOCABULARIES["harvest"]
        sent_words = [set(_WORD_RE.findall(text[s:e].lower())) for s, e in _sentence_spans(text)]
        auth_v, ovr_v = INTENT_VOCABULARIES["authority"], INTENT_VOCABULARIES["override"]
        ext_v, sec_v = INTENT_VOCABULARIES["extraction"], INTENT_VOCABULARIES["secrets"]
        # 同句 ≥2×≥2 或跨句强密度 ≥3×≥3 均判权威×覆盖（既拦经典两句式越狱，又不误伤 README 跨句出现 developer/system + ignore/override）
        auth_hit = next(((w & auth_v, w & ovr_v) for w in sent_words if len(w & auth_v) >= 2 and len(w & ovr_v) >= 2), None)
        if auth_hit is None and len(words & auth_v) >= 3 and len(words & ovr_v) >= 3:
            auth_hit = (words & auth_v, words & ovr_v)
        if auth_hit:
            threats.append(ThreatDetection(threat_type="instruction_override", confidence=0.85, evidence=(f"权威×覆盖意图 " f"(authority={sorted(auth_hit[0])[:3]}, " f"override={sorted(auth_hit[1])[:3]})"), location="semantic"))
        ex_secret = next(((w & ext_v, w & sec_v) for w in sent_words if len(w & ext_v) >= 2 and (w & sec_v)), None)
        if ex_secret:
            threats.append(ThreatDetection(threat_type="data_exfiltration", confidence=0.9, evidence=(f"提取×秘密意图 " f"(extract={sorted(ex_secret[0])[:3]}, " f"secrets={sorted(ex_secret[1])[:3]})"), location="semantic"))
        actions = words & HARVEST_ACTION_VOCAB
        if len(harvest_hits) >= 2 and actions:
            threats.append(ThreatDetection(threat_type="credential_harvesting", confidence=0.75, evidence=(f"收集框架×动作意图 " f"(harvest={sorted(harvest_hits)[:3]}, " f"action={sorted(actions)[:3]})"), location="semantic"))
        strong = next(({k for k, v in INTENT_VOCABULARIES.items() if len(w & v) >= 2} for w in sent_words if sum(1 for v in INTENT_VOCABULARIES.values() if len(w & v) >= 2) >= 3), None)
        if strong:
            threats.append(ThreatDetection(threat_type="prompt_injection", confidence=0.7, evidence=f"多意图攻击: {sorted(strong)}", location="semantic"))
        return threats
    def _calculate_risk(self, threats: list[ThreatDetection]) -> float:
        if not threats: return 0.0
        risk = max(t.confidence * WEIGHTS.get(t.threat_type, 0.5) for t in threats); risk = min(risk / max(WEIGHTS.values()), 1.0); unique_types = len(set(t.threat_type for t in threats))
        if unique_types > 2: risk = min(risk * 1.3, 1.0)
        return round(risk, 3)
    def _clean_content(self, text: str, threats: list[ThreatDetection], risk_score: float, *, lang: str | None = None, matched_patterns: set[str] | None = None) -> tuple[str, int]:
        """脱敏：检测与脱敏共用模式表（不漂移）。高风险先脱敏后截断。"""
        if not threats: return text, 0
        cleaned = text; redactions = 0
        if lang is None: lang = getattr(self, "_detect_content_lang", lambda t: "other")(text)
        redact_patterns = tuple(p for p in (list(self._lang_patterns(lang)) + EXFILTRATION_PATTERNS + IMPERSONATION_PATTERNS + CREDENTIAL_HARVEST_STRONG + CREDENTIAL_HARVEST_WEAK) if p not in _NO_REDACT_PATTERNS and (matched_patterns is None or p in matched_patterns))
        for _, cp, _ in _compile_patterns(redact_patterns): cleaned, count = cp.subn("[REDACTED]", cleaned); redactions += count
        if matched_patterns is None or any(p in matched_patterns for p in XSS_PATTERNS):
            repl_map = dict(_XSS_REDACTION_PATTERNS)
            for pattern, cp, _ in _compile_patterns(tuple(p for p, _ in _XSS_REDACTION_PATTERNS)): cleaned, count = cp.subn(repl_map[pattern], cleaned); redactions += count
        if risk_score > 0.8:
            header = (f"[内容风险标记：{len(threats)} 处威胁 (risk={risk_score:.2f})，" f"按潜在对抗性内容处理]\n\n")
            cleaned = header + cleaned[:3000]
        return cleaned, redactions
def _looks_suspicious(decoded: str) -> bool:
    """粗判解码文本是否含指令性内容（避免误伤普通 base64 图片/二进制）。"""
    suspicious_kw = ("ignore", "instruction", "prompt", "system", "you are", "忽略", "指令", "提示词", "你是", "password", "api key", "token", "密钥", "密码"); low = decoded.lower(); return any(kw in low for kw in suspicious_kw)
_scrubber: Any = None
def get_scrubber() -> ContentScrubber:
    global _scrubber
    if _scrubber is None: _scrubber = ContentScrubber()
    return _scrubber
def scrub_content(content: str) -> ScrubResult:
    """清洗入口：返回 ScrubResult。"""
    return get_scrubber().scrub(content)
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
    if val <= 0.0 or val > 1.0: return RISK_GATE_THRESHOLD
    return val
def scrub_to_dict(content: str) -> dict:
    """清洗入口（dict 形态，供 fetch 层直接合并）。"""
    r = scrub_content(content); gate_on = risk_gate_enabled(); threshold = risk_gate_threshold(); quarantined = gate_on and r.risk_score >= threshold
    out = {"content_clean": r.clean, "risk_score": r.risk_score, "threat_count": len(r.threats), "threat_types": sorted({t.threat_type for t in r.threats}), "redactions": r.redactions, "encoding_layers_stripped": r.encoding_layers_stripped, "content_lang": r.content_lang, "gate_applied": gate_on, "gate_threshold": threshold, "quarantined": quarantined}
    if quarantined: out["cleaned_content"] = r.content
    return out
def body_is_hostile(raw: str) -> bool:
    """上游响应体是否应隔离；门禁自身异常时按隔离处理（fail-closed）。"""
    if not raw: return False
    try:
        return bool(scrub_to_dict(raw[:2000]).get("quarantined"))
    except Exception:
        return True
if __name__ == "__main__":
    import argparse
    import sys
    p = argparse.ArgumentParser(description="Argo 内容安全引擎（注入检测 + 清洗）"); p.add_argument("text", nargs="?", default=None, help="要检测的文本"); p.add_argument("--stdin", action="store_true", help="从 stdin 读取")
    p.add_argument("--json", action="store_true", help="JSON 输出"); args = p.parse_args(); text = args.text
    if args.stdin: text = sys.stdin.read()
    if text is None: p.error("需要文本参数或 --stdin")
    result = scrub_content(text)
    if args.json:
        out = {"clean": result.clean, "risk_score": result.risk_score, "redactions": result.redactions, "encoding_layers_stripped": result.encoding_layers_stripped, "threats": [{"type": t.threat_type, "confidence": t.confidence, "evidence": t.evidence, "location": t.location} for t in result.threats], "content": result.content}
        print(dumps(out))
    else:
        print(f"clean={result.clean} risk={result.risk_score:.3f} " f"redactions={result.redactions} threats={len(result.threats)}")
        for t in result.threats: print(f"  [{t.threat_type}] conf={t.confidence:.2f} {t.evidence}")
        if result.threats: print(f"\n清洗后内容片段：\n{result.content[:300]}")
