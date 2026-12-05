#!/usr/bin/env python3
"""concept_lookup.py — Argo 静态概念向量快速查表器 (P2, Model2Vec 思想)。

纯 Python 标准库零依赖实现（零 PyTorch/ONNX，零 C 扩展）：
  - 基于 mmap 内存映射读取 backends/concept_vectors.bin
  - 64 维 int8 对称量化向量，单次点积耗时 < 2 微秒
  - 提供跨语言与同义近义概念余弦相似度计算；生产读点只有 local-seek 的
    seek_rank（概念对齐扩展）
  - 任何文件损坏或缺失时严格 fail-open，不阻断调用方

概念分混进 TF-IDF 路由的注入已于 2026-12 移除：2026-11-02 在 201 条路由
语料上实测，概念分改了 9 条主源，至少 5 条明显错、只有 1 条明显对，且会
越过 0.6 强注入阈值绕过域规则已有的否决。路由保持纯词面。
"""

from __future__ import annotations

import math
import mmap
import struct
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
BACKENDS_DIR = ROOT / "backends"
BIN_PATH = BACKENDS_DIR / "concept_vectors.bin"

_NORM_SCALE = 10000.0


class ConceptLookup:
    """零依赖极速概念向量查表器。"""

    def __init__(self, bin_path: Path | str | None = None):
        self._bin_path = Path(bin_path) if bin_path else BIN_PATH
        self._mm: mmap.mmap | None = None
        self._f = None
        self._vocab: dict[str, int] = {}
        self._vec_offset = 0
        self._vocab_size = 0
        self._dim = 64
        self._available = False
        self._load()

    def _load(self) -> None:
        if not self._bin_path.exists():
            return
        try:
            self._f = open(self._bin_path, "rb")
            self._mm = mmap.mmap(self._f.fileno(), 0, access=mmap.ACCESS_READ)
            if len(self._mm) < 32:
                return
            magic, vocab_size, dim, quant_type = struct.unpack_from("<8sIHb", self._mm, 0)
            if magic != b"ARGOVEC1" or dim != 64 or quant_type != 1:
                return
            self._vocab_size = vocab_size
            self._dim = dim

            # 读取词汇表
            offset = 32
            vocab: dict[str, int] = {}
            for i in range(vocab_size):
                if offset >= len(self._mm):
                    return
                w_len = self._mm[offset]
                offset += 1
                w_bytes = self._mm[offset : offset + w_len]
                offset += w_len
                word = w_bytes.decode("utf-8", errors="ignore")
                vocab[word] = i

            self._vocab = vocab
            self._vec_offset = offset
            self._available = True
        except Exception:
            self._available = False
            if self._f:
                try:
                    self._f.close()
                except Exception:
                    pass
            self._mm = None
            self._f = None

    @property
    def is_available(self) -> bool:
        return self._available

    def get_vector(self, token: str) -> memoryview | None:
        """获取单个词元的 64 维 int8 向量 (memoryview 零拷贝，带符号 int8)。"""
        if not self._available or not self._mm:
            return None
        idx = self._vocab.get(token.lower().strip())
        if idx is None:
            return None
        start = self._vec_offset + idx * self._dim
        return memoryview(self._mm)[start : start + self._dim].cast("b")

    def vector_cosine(self, vec_a, vec_b) -> float:
        """计算两个 64 维 int8 向量的余弦相似度 (-1.0 ~ 1.0)。"""
        if not vec_a or not vec_b:
            return 0.0
        # 64 维纯整数点积累加
        dot = sum(a * b for a, b in zip(vec_a, vec_b))
        return max(-1.0, min(1.0, float(dot) / _NORM_SCALE))

    def text_vector(self, text: str) -> list[int] | None:
        """将短语或查询聚合为归一化的 64 维 int8 概念向量。"""
        if not self._available or not text:
            return None
        # 提取候选词元：整词 + 仅 CJK 片段的二元组。
        #
        # 为什么英文/拉丁词不拆二元组（2026-11-02 实测）：词表里有 pr/ts/go/js/
        # ml/ai/db 等 16 个两字母概念词，英文单词的字符组会撞上它们——
        # "printing press" 拆出 "pr" 让 GitHub（pull request）余弦 0.835，
        # "tomato plants" 拆出 "ts" 让 dev.to（TypeScript）余弦 0.912，
        # 两条查询的主源因此分别被劫持到 github / devto。
        raw_tokens = []
        for part in text.lower().split():
            clean = part.strip(",.!?;:()[]{}\"'“”‘’，。！？；：")
            if not clean:
                continue
            raw_tokens.append(clean)
            if len(clean) >= 2 and any("\u4e00" <= ch <= "\u9fff" for ch in clean):
                raw_tokens.extend(clean[i : i + 2] for i in range(len(clean) - 1))

        matched_vecs = []
        for t in raw_tokens:
            v = self.get_vector(t)
            if v is not None:
                matched_vecs.append(v)

        if not matched_vecs:
            return None

        # 向量求和后做 L2 归一化并缩放至 100.0
        acc = [0.0] * self._dim
        for vec in matched_vecs:
            for i in range(self._dim):
                acc[i] += float(vec[i])

        norm_sq = sum(x * x for x in acc)
        if norm_sq <= 0:
            return None
        scale = 100.0 / math.sqrt(norm_sq)
        return [int(round(x * scale)) for x in acc]

    def concept_similarity(self, text_a: str, text_b: str) -> float:
        """计算两个文本的静态概念余弦相似度。"""
        va = self.text_vector(text_a)
        if va is None:
            return 0.0
        vb = self.text_vector(text_b)
        if vb is None:
            return 0.0
        return self.vector_cosine(va, vb)


_GLOBAL_LOOKUP: Optional[ConceptLookup] = None


def get_concept_lookup() -> ConceptLookup:
    """获取 ConceptLookup 单例。"""
    global _GLOBAL_LOOKUP
    if _GLOBAL_LOOKUP is None:
        _GLOBAL_LOOKUP = ConceptLookup()
    return _GLOBAL_LOOKUP
