#!/usr/bin/env python3
"""引擎预算在真实阻塞边界上的回归锁：MCP 半行读取与域族并发排队。"""

from __future__ import annotations

import os
import sys
import tempfile
import threading

os.environ.setdefault("ARGO_STATE_DIR", tempfile.mkdtemp(prefix="argo-budget-edge-test-"))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))

import engine_budget as eb  # noqa: E402


def test_mcp_stdio_partial_line_cannot_block_past_budget():
    """select 可读不等于整行可读：半行写入不得让 readline 阻塞到截止期之后。"""
    from engines_mcp import _StdioChannel

    ch = _StdioChannel.__new__(_StdioChannel)
    ch._timeout = 5.0
    ch._read_buffer = bytearray()
    r_fd, w_fd = os.pipe()

    class _Stdin:
        def write(self, _data):
            pass

        def flush(self):
            pass

    ch._proc = type("P", (), {
        "stdin": _Stdin(),
        "stdout": os.fdopen(r_fd, "rb", buffering=0),
    })()
    acquired = threading.Event()
    errors: list[BaseException] = []

    def _exchange():
        try:
            with eb.bind_budget(0.12):
                ch._exchange({"id": 1, "method": "tools/call"}, notify=False)
        except BaseException as exc:  # 线程内回传，避免断言被线程吞掉
            errors.append(exc)
        finally:
            acquired.set()

    # 只写半行：select 会立即就绪，但 readline 必须等换行或 EOF。
    os.write(w_fd, b'{"jsonrpc":"2.0"')
    worker = threading.Thread(target=_exchange, daemon=True)
    worker.start()
    try:
        assert acquired.wait(0.4), "半行读取阻塞超过了引擎预算"
        assert len(errors) == 1 and isinstance(errors[0], TimeoutError), errors
    finally:
        os.close(w_fd)
        worker.join(timeout=1.0)
        ch._proc.stdout.close()


def test_host_throttle_semaphore_wait_respects_budget():
    """同域并发名额被占用时，排队等待也必须吃引擎预算，不能等满他人请求。"""
    import http_client as hc

    bucket = hc._HostBucket(max_concurrency=1, min_interval_ms=0)
    acquired = threading.Event()
    finished = threading.Event()
    errors: list[BaseException] = []

    def _wait_for_slot():
        try:
            with eb.bind_budget(0.12):
                with bucket.lease():
                    acquired.set()
        except BaseException as exc:  # 线程内回传，避免断言被线程吞掉
            errors.append(exc)
        finally:
            finished.set()

    with bucket.lease():
        worker = threading.Thread(target=_wait_for_slot, daemon=True)
        worker.start()
        assert finished.wait(0.4), "并发名额排队没有在预算内收工"
        assert not acquired.is_set(), "预算已尽前不应拿到被占用的并发名额"
    worker.join(timeout=1.0)
    assert not acquired.is_set(), "释放名额后预算已尽的请求仍被放行"
    assert len(errors) == 1 and isinstance(errors[0], eb.BudgetExhausted), errors
