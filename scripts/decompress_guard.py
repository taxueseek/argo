#!/usr/bin/env python3
"""decompress_guard.py — 响应体解压的唯一入口（带解压后字节上限与完整性校验）。

为什么单独一个模块：连接池（conn_pool）、引擎 HTTP（engines_http）与增强客户端
（http_client）三处都要按 Content-Encoding 解压响应体，此前各写一套 zlib/gzip 调用：
- 连接池那套用 `decompressobj(...).flush(max(0, cap - len(out)))`，解压结果恰好等于上限时
  `flush(0)` 抛 ValueError；截断流 `eof=False` 时静默返回半截数据并剥掉编码头；
  超上限时保留编码头交下游 `gzip.decompress` 二次解压，上限形同虚设（2026-12-26 实测
  32 KB 的 gzip 炸弹经 engines_http 变成 32 MB 字节串）。
- http_client 那套 `gzip.GzipFile(...).read()` 完全没有上限。

本模块把「上限 + 完整性」收口到一处：超上限抛 DecompressLimitError，损坏/截断抛
DecompressError（不返回半截数据，也不静默放行），编码不是 gzip/deflate 返回 None。
"""
from __future__ import annotations


class DecompressError(ValueError):
    """响应体压缩流损坏或被截断。"""


class DecompressLimitError(DecompressError):
    """解压后体积超过上限。"""


def _decompress_brotli_limited(body: bytes, max_bytes: int) -> bytes:
    """分块解压 Brotli 并施加解压后字节上限；缺少 brotli 依赖时向上抛 ImportError。"""
    import brotli

    dec = brotli.Decompressor()
    chunks: list[bytes] = []
    total = 0
    step = 65536
    br_err = getattr(brotli, "error", ValueError)
    for offset in range(0, len(body), step):
        try:
            piece = dec.process(body[offset : offset + step])
        except br_err as e:
            raise DecompressError(f"响应压缩流无法解压（br）: {e}") from e
        if piece:
            total += len(piece)
            if total > max_bytes:
                raise DecompressLimitError(f"响应解压后超过 {max_bytes} 字节上限")
            chunks.append(piece)
    if not dec.is_finished():
        raise DecompressError("响应压缩流被截断（br 未到流结束标记）")
    return b"".join(chunks)


def decompress_limited(body: bytes, encoding: str, max_bytes: int) -> bytes | None:
    """按 Content-Encoding 解压并施加解压后上限。

    返回解压后的字节；编码不是 gzip/deflate/br 或 body 为空返回 None；
    解压后超过 max_bytes 抛 DecompressLimitError；流损坏/截断抛 DecompressError；
    编码为 br 且本机未安装 brotli 时抛 ImportError（由调用方决定是否降级 curl）。
    """
    ce = (encoding or "").strip().lower()
    if not body or ce not in ("gzip", "x-gzip", "deflate", "br"):
        return None
    if ce == "br":
        return _decompress_brotli_limited(body, max_bytes)
    import zlib

    wbits_list = [16 + zlib.MAX_WBITS] if ce in ("gzip", "x-gzip") else [zlib.MAX_WBITS, -zlib.MAX_WBITS]
    last_err: Exception | None = None
    for wbits in wbits_list:
        d = zlib.decompressobj(wbits)
        try:
            out = d.decompress(body, max_bytes + 1)
        except zlib.error as e:
            last_err = e
            continue
        if len(out) > max_bytes:
            raise DecompressLimitError(f"响应解压后超过 {max_bytes} 字节上限")
        if not d.eof:
            raise DecompressError("响应压缩流被截断（未到流结束标记）")
        tail = d.flush()
        if len(out) + len(tail) > max_bytes:
            raise DecompressLimitError(f"响应解压后超过 {max_bytes} 字节上限")
        return out + tail
    raise DecompressError(f"响应压缩流无法解压（{ce}）: {last_err}")
