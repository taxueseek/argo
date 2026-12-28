"""jsrun — 不开浏览器跑网页 JS（含线程安全热 V8 Isolate 池）。"""
from __future__ import annotations
import contextlib, json, queue, re, secrets
from pathlib import Path
try:
    from py_mini_racer import MiniRacer, JSUndefined, JSTimeoutException
except ImportError as _e:  # pragma: no cover
    MiniRacer = None; _IMPORT_ERR = _e; JSUndefined = type("_JSUndefinedMissing", (), {}); JSTimeoutException = type("_JSTimeoutMissing", (Exception,), {})
_SHIM_PATH = Path(__file__).parent / "shim.js"
_SHIM_CODE: str | None = None
_TAINT_RE = re.compile(
    r"\b(?:const|let|var|class|function)\b|Object\.(?:definePropert|setPrototypeOf)|Reflect\.defineProperty|__proto__|prototype\s*\.|\b(?:window|globalThis|self)\s*\."
)
def _get_shim_code() -> str:
    global _SHIM_CODE
    if _SHIM_CODE is None: _SHIM_CODE = _SHIM_PATH.read_text(encoding="utf-8")
    return _SHIM_CODE
def _to_py(v):
    import collections.abc as _abc
    if v is None or v is JSUndefined or isinstance(v, (bool, int, float, str)): return None if v is JSUndefined else v
    if isinstance(v, _abc.Mapping): return {k: _to_py(val) for k, val in v.items()}
    if isinstance(v, (bytes, bytearray)):
        return v  # bytes 保持原样，不转 list[int]
    if isinstance(v, _abc.Sequence): return [_to_py(x) for x in v]
    return v  # 函数等不可转换对象原样交还
class JsRun:
    """单上下文。每实例一个独立 V8 isolate；高频调用推荐 JsRun.acquire() 复用热池。"""
    def __init__(self, environment: dict | None = None):
        if MiniRacer is None: raise RuntimeError(f"缺少 mini-racer：pip install mini-racer（{_IMPORT_ERR}）")
        self._ctx = MiniRacer()
        self._tainted = False
        self._init_env(environment)
    def _init_env(self, environment: dict | None = None) -> None:
        env = json.dumps(environment or {}, ensure_ascii=False); entropy = secrets.token_hex(16)
        self._ctx.eval(f"var __jsrun_env__ = {env}; var __jsrun_entropy__ = '{entropy}';")
        self._ctx.eval(_get_shim_code())
    def reset(self, environment: dict | None = None) -> None:
        """在复用同一 V8 isolate 时清理新增全局并重置环境、cookie、存储与定时器队列。"""
        if self._ctx is not None and not self._tainted:
            try:
                if not self._ctx.eval("__jsrun__.cleanup()"):
                    self._tainted = True
            except Exception:
                self._tainted = True
        if self._ctx is None or self._tainted:
            self.close()
            if MiniRacer is None: raise RuntimeError(f"缺少 mini-racer：pip install mini-racer（{_IMPORT_ERR}）")
            self._ctx = MiniRacer()
            self._tainted = False
        self._init_env(environment)
    @classmethod
    @contextlib.contextmanager
    def acquire(cls, environment: dict | None = None):
        """从进程级热池借用 V8 isolate（自动重置环境与归还），消除重复冷建 isolate 延迟。"""
        inst = _DEFAULT_POOL.borrow(environment)
        healthy = True
        try:
            yield inst
        except BaseException:
            healthy = False
            raise
        finally:
            if healthy and not inst._tainted:
                _DEFAULT_POOL.release(inst)
            else:
                inst.close()
    def run(self, source: str, timeout_ms: int = 5000) -> object:
        """执行 JS 脚本，返回完成值（递归转 Python 容器）。"""
        if _TAINT_RE.search(source):
            self._tainted = True
        timeout_sec = (timeout_ms / 1000.0) if timeout_ms and timeout_ms > 0 else None
        try:
            return _to_py(self._ctx.eval(source, timeout_sec=timeout_sec))
        except JSTimeoutException as e:
            self._tainted = True
            raise TimeoutError(f"js-run 执行超时（{timeout_ms}ms）") from e
        except TimeoutError:
            self._tainted = True
            raise
        except Exception as e:
            self._tainted = True
            raise RuntimeError(f"js-run 执行失败: {e}") from e
    def advance(self, ms: int, timeout_ms: int = 5000) -> int:
        """推进逻辑时间 ms 毫秒，返回触发的定时器回调数（带超时保护防死循环定时器挂死）。"""
        timeout_sec = (timeout_ms / 1000.0) if timeout_ms and timeout_ms > 0 else None
        try:
            return self._ctx.eval(f"__jsrun__.advance({int(ms)})", timeout_sec=timeout_sec)
        except JSTimeoutException as e:
            self._tainted = True
            raise TimeoutError(f"js-run advance 超时（{timeout_ms}ms）") from e
    def set_cookie(self, value: str) -> None: self._ctx.eval(f'document.cookie = {json.dumps(value)};')
    def get_cookie(self) -> str: return self._ctx.eval("document.cookie")
    def close(self) -> None:
        """释放 V8 上下文。"""
        if self._ctx is not None:
            try:
                self._ctx.close()  # mini-racer 支持显式关闭
            except (AttributeError, Exception):
                pass  # 旧版本不支持时靠 GC
            self._ctx = None
    def __enter__(self) -> "JsRun": return self
    def __exit__(self, *exc) -> None: self.close()

class JsRunPool:
    """线程安全热 V8 Isolate 池（上限 max_size，超时或损坏实例自动丢弃）。"""
    def __init__(self, max_size: int = 4) -> None:
        self._pool: queue.LifoQueue[JsRun] = queue.LifoQueue(maxsize=max(1, int(max_size)))
    def borrow(self, environment: dict | None = None) -> JsRun:
        while True:
            try:
                inst = self._pool.get_nowait()
            except queue.Empty:
                return JsRun(environment)
            try:
                inst.reset(environment)
                return inst
            except Exception:
                inst.close()
    def release(self, inst: JsRun) -> None:
        if inst._ctx is None: return
        try:
            self._pool.put_nowait(inst)
        except queue.Full:
            inst.close()
    def clear(self) -> None:
        while True:
            try:
                self._pool.get_nowait().close()
            except queue.Empty:
                break

_DEFAULT_POOL = JsRunPool(max_size=4)
