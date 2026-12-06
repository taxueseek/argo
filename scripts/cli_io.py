#!/usr/bin/env python3
"""cli_io.py — CLI 标准输入/输出判据的唯一来源。"""
from __future__ import annotations
import json, os, stat, sys, time
from typing import Any
__all__ = ["stdin_is_piped", "stdin_is_memory_stream", "read_stdin_if_piped", "dumps", "dumps_pretty", "ensure_utf8_stdio"]
_COMPACT = (",", ":")
_FIRST_BYTE_WAIT_S = 0.25
_TOTAL_WAIT_S = 3.0
_CHUNK = 65536
_POLL_INTERVAL_S = 0.01
def dumps(obj: Any) -> str:
    """CLI stdout 的 JSON 序列化唯一来源（默认紧凑）。"""
    return json.dumps(obj, ensure_ascii=False, separators=_COMPACT)
def dumps_pretty(obj: Any) -> str:
    """人读场景（归档文件、诊断输出）的缩进序列化。"""
    return json.dumps(obj, ensure_ascii=False, indent=2)
def ensure_utf8_stdio() -> None:
    """把本进程的 stdout/stderr 固定成「机器可读、且不会炸」的编码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.isatty(): stream.reconfigure(errors="backslashreplace")
            else:
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            continue
def stdout_is_tty() -> bool:
    """stdout 是否是终端（人类消费）。"""
    try:
        return os.isatty(sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        return True  # fail-safe：取不到就当终端，不瘦身
def _is_stream_mode(mode: int) -> bool: return stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode)
def stdin_is_piped() -> bool:
    """stdin 是否接了管道、文件重定向或 socketpair（Node.js libuv spawn 在 macOS 上用 socketpair）。"""
    mode = _stdin_mode(); return mode is not None and (stat.S_ISREG(mode) or _is_stream_mode(mode))
def stdin_is_memory_stream() -> bool:
    """stdin 是否为无 OS fd 但仍打开的非 TTY 文本流（如单测 io.StringIO）。"""
    import io
    stdin = getattr(sys, "stdin", None)
    if not isinstance(stdin, io.TextIOBase) or getattr(stdin, "closed", False): return False
    try:
        stdin.fileno(); return False
    except (OSError, ValueError, AttributeError):
        return not stdin.isatty()
def _stdin_mode() -> int | None:
    try:
        return os.fstat(sys.stdin.fileno()).st_mode
    except (OSError, ValueError, AttributeError):
        return None
def read_stdin_if_piped() -> str:
    """读走 stdin 的全部内容；未接管道/重定向时返回空串。"""
    mode = _stdin_mode()
    if mode is None: return ""
    if stat.S_ISREG(mode): return _read_all_text()
    if not _is_stream_mode(mode):
        return ""  # 终端 / /dev/null / 其它字符设备：没有数据
    return _read_pipe_with_deadline()
def _read_all_text() -> str:
    try:
        return sys.stdin.read()
    except (OSError, ValueError, UnicodeDecodeError):
        return ""
def _read_pipe_with_deadline() -> str:
    try:
        fd = sys.stdin.fileno()
    except (OSError, ValueError, AttributeError):
        return ""
    try:
        was_blocking = os.get_blocking(fd); os.set_blocking(fd, False)
    except (OSError, ValueError, AttributeError):
        return _read_all_text()
    deadline_first = time.monotonic() + _FIRST_BYTE_WAIT_S; deadline_total = deadline_first + _TOTAL_WAIT_S
    chunks: list[bytes] = []
    try:
        while True:
            try:
                block = os.read(fd, _CHUNK)
            except BlockingIOError:
                block = None
            except (OSError, ValueError):
                break  # fd 坏了/关了：手上有多少算多少
            if block is not None:
                if not block:
                    break  # EOF：写端关闭，正常收尾
                chunks.append(block); continue
            if not chunks:
                if time.monotonic() >= deadline_first:
                    return ""  # 首字节没来：按「没有 stdin 数据」处理
            elif time.monotonic() >= deadline_total:
                break  # 半开管道：带已读到的部分返回，让调用方响亮地失败
            time.sleep(_POLL_INTERVAL_S)
    finally:
        try:
            if was_blocking: os.set_blocking(fd, True)
        except (OSError, ValueError, AttributeError):
            pass
    payload = b"".join(chunks); encoding = getattr(sys.stdin, "encoding", None) or "utf-8"; return payload.decode(encoding, errors="replace")
