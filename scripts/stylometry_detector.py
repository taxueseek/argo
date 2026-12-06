#!/usr/bin/env python3
"""stylometry_detector.py — 文体特征检测器"""
from __future__ import annotations
import re, math
from typing import Any
_FUNCTION_WORDS = frozenset([
    "the", "be", "to", "of", "and", "a", "in", "that", "have", "i",
    "it", "for", "not", "on", "with", "he", "as", "you", "do", "at",
    "this", "but", "his", "by", "from", "they", "we", "say", "her", "she",
    "or", "an", "will", "my", "one", "all", "would", "there", "their",
    "what", "so", "up", "out", "if", "about", "who", "get", "which", "go",
    "me", "when", "make", "can", "like", "time", "no", "just", "him", "know",
    "take", "people", "into", "year", "your", "good", "some", "could", "them",
    "see", "other", "than", "then", "now", "look", "only", "come", "its", "over",
    "think", "also", "back", "after", "use", "two", "how", "our", "work",
    "first", "well", "way", "even", "new", "want", "because", "any", "these",
    "give", "day", "most", "us",
    "的", "了", "在", "是", "我", "有", "和", "就", "不", "人", "都", "一",
    "一个", "上", "也", "很", "到", "说", "要", "去", "你", "会", "着",
    "没有", "看", "好", "自己", "这", "他", "她", "它", "们", "那", "些",
    "什么", "怎么", "为什么", "多少", "几", "谁", "哪", "哪个", "哪些",
])
_TEMPLATE_WORDS = frozenset(["综上所述", "值得注意的是", "总而言之", "首先", "其次", "最后", "in conclusion", "it is worth noting", "in summary", "firstly", "secondly", "moreover", "furthermore", "additionally", "consequently", "therefore", "nevertheless", "nonetheless", "in addition", "as a result", "in fact"])
_SENTENCE_RE = re.compile(r'[.!?。！？]+')
_WORD_RE = re.compile(r'[a-zA-Z]+|\u4e00-\u9fff')
def _split_sentences(text: str) -> list[str]:
    if not text: return []
    parts = _SENTENCE_RE.split(text); return [p.strip() for p in parts if p.strip()]
def _tokenize(text: str) -> list[str]:
    if not text: return []
    return _WORD_RE.findall(text.lower())
def _variance(data: list[float]) -> float:
    if len(data) < 2: return 0.0
    mean = sum(data) / len(data); return sum((x - mean) ** 2 for x in data) / len(data)
def _quantile(data: list[float], q: float) -> float:
    if not data: return 0.0
    sorted_data = sorted(data); idx = int(len(sorted_data) * q); return sorted_data[min(idx, len(sorted_data) - 1)]
class StylometryDetector:
    """文体特征检测器 — 识别 AI 生成/内容农场文本"""
    def extract_features(self, text: str) -> dict[str, float]:
        """提取文体特征"""
        if not text or len(text.strip()) < 10: return {"type_token_ratio": 0.0, "sentence_length_variance": 0.0, "punctuation_density": 0.0, "function_word_ratio": 0.0, "repeated_ngram_ratio": 0.0, "template_word_ratio": 0.0}
        sentences = _split_sentences(text); words = _tokenize(text); unique_words = len(set(words)); total_words = len(words)
        type_token_ratio = unique_words / max(total_words, 1); sentence_lengths = [len(s) for s in sentences]; sentence_length_variance = _variance(sentence_lengths)
        punctuation_count = text.count(',') + text.count('，') + text.count('、'); punctuation_density = punctuation_count / max(len(text), 1)
        function_word_count = sum(1 for w in words if w in _FUNCTION_WORDS); function_word_ratio = function_word_count / max(total_words, 1)
        repeated_ngram_ratio = self._repeated_ngram_ratio(words, n=3); template_word_count = sum(1 for w in words if w in _TEMPLATE_WORDS); template_word_ratio = template_word_count / max(total_words, 1)
        return {"type_token_ratio": round(type_token_ratio, 4), "sentence_length_variance": round(sentence_length_variance, 2), "punctuation_density": round(punctuation_density, 4), "function_word_ratio": round(function_word_ratio, 4), "repeated_ngram_ratio": round(repeated_ngram_ratio, 4), "template_word_ratio": round(template_word_ratio, 4)}
    def _repeated_ngram_ratio(self, words: list[str], n: int = 3) -> float:
        if len(words) < n: return 0.0
        ngrams = [tuple(words[i:i+n]) for i in range(len(words) - n + 1)]
        unique_ngrams = len(set(ngrams)); total_ngrams = len(ngrams)
        if total_ngrams == 0: return 0.0
        return 1.0 - (unique_ngrams / total_ngrams)
    def score(self, text: str) -> dict[str, Any]:
        """计算文体异常分数"""
        if not text or len(text.strip()) < 20: return {"score": 0.0, "features": {}, "is_suspicious": False}
        features = self.extract_features(text); variance_score = 1.0 - min(features["sentence_length_variance"] / 100, 1.0); lexical_score = max(0, 1.0 - features["type_token_ratio"] / 0.3)
        template_score = min(max(features["template_word_ratio"] - 0.02, 0) / 0.02, 1.0); function_score = max(0, (0.38 - features["function_word_ratio"]) / 0.08); repetition_score = min(features["repeated_ngram_ratio"] * 2, 1.0)
        score = (variance_score * 0.25 + lexical_score * 0.15 + template_score * 0.20 + function_score * 0.10 + repetition_score * 0.30)
        return {"score": round(min(score, 1.0), 3), "features": features, "is_suspicious": score > 0.35}
def detect_ai_generated(text: str) -> dict[str, Any]:
    """便捷函数：检测文本是否 AI 生成"""
    detector = StylometryDetector(); return detector.score(text)
