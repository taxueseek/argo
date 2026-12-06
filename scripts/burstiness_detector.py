#!/usr/bin/env python3
"""burstiness_detector.py — 突发性检测器"""
from __future__ import annotations
import re
from typing import Any
_SENTENCE_RE = re.compile(r'[.!?。！？]+')
def _split_sentences(text: str) -> list[str]:
    if not text: return []
    parts = _SENTENCE_RE.split(text); return [p.strip() for p in parts if p.strip()]
def _quantile(data: list[float], q: float) -> float:
    if not data: return 0.0
    sorted_data = sorted(data); idx = int(len(sorted_data) * q); return sorted_data[min(idx, len(sorted_data) - 1)]
class BurstinessDetector:
    """突发性检测器 — 量化文本节奏自然度"""
    def compute_burstiness(self, text: str) -> dict[str, Any]:
        """计算文本突发性指标"""
        sentences = _split_sentences(text)
        if len(sentences) < 3: return {"burstiness_ratio": 0.0, "is_natural": False, "q25": 0.0, "q75": 0.0, "sentence_count": len(sentences), "mean_length": 0.0, "note": "too_few_sentences"}
        lengths = [len(s) for s in sentences]; q25 = _quantile(lengths, 0.25); q75 = _quantile(lengths, 0.75); burstiness_ratio = q75 / max(q25, 1); is_natural = 1.2 <= burstiness_ratio <= 15.0
        return {"burstiness_ratio": round(burstiness_ratio, 2), "is_natural": is_natural, "q25": round(q25, 1), "q75": round(q75, 1), "sentence_count": len(sentences), "mean_length": round(sum(lengths) / len(lengths), 1)}
    def score(self, text: str) -> dict[str, Any]:
        """计算节奏异常分数"""
        burstiness = self.compute_burstiness(text)
        if burstiness.get("note") == "too_few_sentences":
            return {
                "score": 0.5,  # 句子太少，无法判断，给中等分数
                "burstiness": burstiness,
                "is_suspicious": False,
            }
        ratio = burstiness["burstiness_ratio"]
        import math
        if ratio <= 1.0: score = 1.0
        elif ratio <= 2.0: score = 2.0 - ratio
        elif ratio <= 10.0: score = 0.0
        else:
            score = min((ratio - 10.0) / 10.0, 1.0)
        return {"score": round(score, 3), "burstiness": burstiness, "is_suspicious": score > 0.6}
def detect_unnatural_rhythm(text: str) -> dict[str, Any]:
    """便捷函数：检测文本节奏是否不自然"""
    detector = BurstinessDetector(); return detector.score(text)
