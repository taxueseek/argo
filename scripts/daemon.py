#!/usr/bin/env python3
"""daemon.py — argo 常驻进程：把每次 CLI 调用的固定成本变成本次 UDS 往返。"""
from __future__ import annotations
import argparse, contextlib, errno, glob, io, json, os, runpy, signal, socket, sys, threading, time
SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
ARGO_HOME = os.path.dirname(SCRIPTS_DIR)
if SCRIPTS_DIR not in sys.path: sys.path.insert(0, SCRIPTS_DIR)
from pathlib import Path  # noqa: E402
from argo_paths import _replace_with_retry, state_path, state_root  # noqa: E402
from cli_io import ensure_utf8_stdio  # noqa: E402
import engine_states  # 状态词表唯一真源（2026-11-09 收口）
from cache_guard import no_cache_enabled  # 无缓存开关的唯一解析入口
SOCK_NAME = "daemon.sock"
PID_NAME = "daemon.pid"
LOG_NAME = "daemon.log"
POINTER_NAME = ".daemon_sock"  # 指针文件：落 bin/argo 可预测的缓存根，内容=真实 socket 路径
MARKER_NAME = ".daemon_autostart"  # 自启节流文件：落 _cache_root()
MAX_REQ_BYTES = 1 << 20  # 单请求上限 1MB（args 很小，此值纯防失控）
_SEND_TIMEOUT_S = 300.0
RUNNABLE = {"search": "search", "clarify": "clarify", "evidence": "evidence", "paths": "argo_paths", "doctor": "source_audit", "stats": "stats_cli", "budget": "budget_cli", "cite": "cite_cli", "fetch": "fetch_v3", "extract": "extract", "preflight": "batch_probe", "seek": "seek", "research": "research_cli", "wide-research": "wide_research"}
_fp_memo: tuple[float, str] | None = None
_FP_TTL_S = 5.0  # 5s 内突发/连续请求免扫 300+ 文件 stat，源码改动仍在 5s 内检出
def _code_fingerprint(force: bool = False) -> str:
    global _fp_memo
    now = time.monotonic()
    if not force and _fp_memo is not None and now - _fp_memo[0] < _FP_TTL_S: return _fp_memo[1]
    import hashlib
    h = hashlib.sha1()
    targets: list[str] = sorted(glob.glob(os.path.join(SCRIPTS_DIR, "*.py")))
    base = os.path.dirname(SCRIPTS_DIR)
    for rel in ("sub-skills/local-search", "sub-skills/local-seek", "sub-skills/argo-search"): targets.extend(sorted(glob.glob(os.path.join(base, rel, "**", "*.py"), recursive=True)))
    for p in targets:
        try:
            st = os.stat(p)
        except OSError:
            continue
        h.update(f"{os.path.relpath(p, base)}:{st.st_mtime_ns}:{st.st_size}\n" .encode("utf-8"))
    try:
        st = os.stat(os.path.join(ARGO_HOME, "bin", "argo"))
        h.update(f"bin/argo:{st.st_mtime_ns}:{st.st_size}\n".encode("utf-8"))
    except OSError:
        pass
    digest = h.hexdigest(); _fp_memo = (now, digest); return digest
_TREE_TAG: str | None = None
def _tree_tag() -> str:
    global _TREE_TAG
    if _TREE_TAG is None:
        import hashlib
        _TREE_TAG = hashlib.sha1(ARGO_HOME.encode("utf-8")).hexdigest()[:12]
    return _TREE_TAG
def _cache_root() -> str:
    env_dir = os.environ.get("ARGO_STATE_DIR", "").strip()
    if env_dir: return env_dir
    if os.name == "nt": base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"); return os.path.join(base, "unified-search")
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg: return os.path.join(xdg, "unified-search")
    return os.path.expanduser("~/.cache/unified-search")
def _sock_path() -> str:
    native = str(state_path(SOCK_NAME + "-" + _tree_tag()))
    if os.name == "nt" or len(native.encode("utf-8")) <= 100: return native
    import hashlib
    h = hashlib.sha1(str(state_root()).encode("utf-8")).hexdigest()[:10]
    d = f"/tmp/argo-daemon-{os.getuid()}"; return os.path.join(d, f"{h}-{_tree_tag()}.sock")
def _pointer_path() -> str: return os.path.join(_cache_root(), POINTER_NAME + "-" + _tree_tag())
def _marker_path() -> str: return os.path.join(_cache_root(), MARKER_NAME + "-" + _tree_tag())
def _pid_path() -> str: return str(state_path(PID_NAME + "-" + _tree_tag()))
def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        import subprocess
        try:
            r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True, timeout=5, encoding="utf-8", errors="replace"); return f'"{pid}"' in (r.stdout or "")
        except OSError:
            return False
    try:
        os.kill(pid, 0); return True
    except OSError:
        return False
def _pid_is_daemon(pid: int) -> bool:
    import subprocess
    if os.name == "nt":
        try:
            ps_cmd = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True, timeout=5, encoding="utf-8", errors="replace"); cmd = (r.stdout or "").strip()
        except OSError:
            return False
    else:
        try:
            r = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5, encoding="utf-8", errors="replace"); cmd = (r.stdout or "").strip()
        except OSError:
            return False
    if not cmd: return False
    toks = cmd.split()
    if "start" not in toks:  # 两种形态都以 start 收尾；无 start 一律排除
        return False
    if any(t.endswith("daemon.py") for t in toks) and SCRIPTS_DIR in cmd:
        return True  # 形态 A
    has_argo = any(os.path.basename(t.strip("'\"")) in ("argo", "argo.exe") for t in toks); return has_argo and "daemon" in toks
def _log_path() -> str: return str(state_path(LOG_NAME + "-" + _tree_tag()))
_LOG_MAX_BYTES = 1 * 1024 * 1024
def _rotate_log_if_needed() -> None:
    p = _log_path()
    try:
        if os.path.exists(p) and os.path.getsize(p) > _LOG_MAX_BYTES:
            old = p + ".1"
            if os.path.exists(old): os.unlink(old)
            _replace_with_retry(p, old)
    except OSError:
        pass
class _TimestampedStdout:
    """行级时间戳包装：daemon.log 曾零时间戳，重启频率与崩溃间隔无法回答"""
    def __init__(self, raw): self._raw = raw; self._at_line_start = True
    def write(self, s):
        if not s: return 0
        now = time.strftime("%Y-%m-%dT%H:%M:%S")
        out = []
        for chunk in s.splitlines(keepends=True):
            if self._at_line_start and chunk.strip(): out.append(f"[{now}] ")
            out.append(chunk); self._at_line_start = chunk.endswith("\n")
        return self._raw.write("".join(out))
    def flush(self): self._raw.flush()
def _atomic_write(path: str, text: str) -> None:
    from argo_paths import atomic_write_text
    atomic_write_text(Path(path), text)
def ping(sock_path: str, timeout: float = 1.0) -> dict:
    """对 socket 发 ping；活着返回响应 dict，死了抛 OSError。"""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(timeout)
    try:
        s.connect(sock_path)
        s.sendall(b'{"op":"ping"}\n')
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk: break
            buf += chunk
        return json.loads(buf.decode("utf-8", "replace"))
    finally:
        s.close()
def _alive() -> dict | None:
    sp = _sock_path()
    if not os.path.exists(sp):
        with contextlib.suppress(OSError): os.unlink(_pointer_path())
        return None
    try:
        return ping(sp)
    except OSError as e:
        if e.errno in (errno.ECONNREFUSED, errno.ENOENT):
            for p in (sp, _pointer_path()):
                with contextlib.suppress(OSError): os.unlink(p)
        return None
    except Exception:
        return None
from dataclasses import dataclass, field

_UNSET = object()
_EXEC_LOCK = threading.Lock()
_EXEC_WAIT_S = 0.05
_CONCURRENT_SEM = threading.BoundedSemaphore(8)
_MAX_ENV_OVERRIDE_BYTES = 32768


@dataclass
class ExecContext:
    """并发安全请求上下文：显式承载参数、环境、工作目录与 I/O，不改进程全局状态。"""
    script: str
    args: list[str]
    env: dict[str, str] = field(default_factory=dict)
    cwd: str = ""
    stdin: io.StringIO = field(default_factory=io.StringIO)
    stdout: io.StringIO = field(default_factory=io.StringIO)
    stderr: io.StringIO = field(default_factory=io.StringIO)


_BOOT_ENV: dict[str, str] | None = None


def _env_differs_from_process(req_env: object) -> bool:
    """请求携带的 env 是否无法由当前进程环境原样满足（避免与串行临时覆盖 TOCTOU）。

    并发快路径不应用请求 env，前提是进程环境对这些键仍等于启动基线。被调脚本在串行
    路径里运行期改过 os.environ 时（daemon 只恢复自己覆盖过的键），进程环境会偏离
    基线；此时即便请求值等于基线，也必须退回串行重新应用，否则请求带着漂移后的值执行。
    """
    if not isinstance(req_env, dict) or not req_env:
        return False
    base = _BOOT_ENV if _BOOT_ENV is not None else os.environ
    for k, v in req_env.items():
        key = str(k)
        if base.get(key) != str(v) or os.environ.get(key) != str(v):
            return True
    return False


def _ensure_script_import_path(script: str | None) -> None:
    """为子技能脚本补齐 sys.path（串行与并发快路径共用单一真源，避免并发路径缺 seek 报 ModuleNotFoundError）。"""
    if script == "seek":
        seek_dir = os.path.join(ARGO_HOME, "sub-skills", "local-seek", "scripts")
        if seek_dir not in sys.path:
            sys.path.insert(0, seek_dir)


def _resolve_concurrent_module(script: str | None, req: dict):
    """若目标模块声明 DAEMON_CONCURRENT=True 且请求不改进程全局 env，则返回模块以走并发快路径。"""
    module = RUNNABLE.get(script or "")
    if module is None:
        return None
    if _env_differs_from_process(req.get("env")):
        return None
    _ensure_script_import_path(script)
    import importlib
    mod = importlib.import_module(module)
    if getattr(mod, "DAEMON_CONCURRENT", False) and callable(getattr(mod, "main", None)):
        return mod
    return None


def _run_concurrent(mod, req: dict, ckey=_UNSET, *, _cache_checked: bool = False) -> dict:
    """并发直通执行：不持 _EXEC_LOCK，不修改 os.environ/sys.argv/sys.stdout/cwd。"""
    _t_req = time.perf_counter()
    script = req.get("script") or ""
    args = req.get("args") or []
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return {"ok": False, "error": "args 必须是字符串列表"}
    stdin_text = req.get("stdin")
    if stdin_text is not None and not isinstance(stdin_text, str):
        return {"ok": False, "error": "stdin 必须是字符串"}
    if not _cache_checked:
        if ckey is _UNSET:
            ckey = _resp_cache_key(script, args, req.get("env"), req.get("cwd") or "", stdin_text)
        if ckey is not None:
            with _CACHE_LOCK:
                hit = _RESP_CACHE.get(ckey)
                if hit is not None: _resp_cache_touch(ckey)
            if hit is not None and (time.monotonic() - hit[0]) < _RESP_CACHE_TTL_S:
                return _replayed(hit[1], _t_req)
    t0 = time.perf_counter()
    ctx = ExecContext(
        script=script,
        args=list(args),
        env={},
        cwd=req.get("cwd") or "",
        stdin=io.StringIO(stdin_text or ""),
    )
    code = 0
    try:
        ret = mod.main(ctx)
        if isinstance(ret, int):
            code = ret
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException as e:
        code = 1
        ctx.stderr.write(f"\n[daemon] {type(e).__name__}: {e}\n")
    resp = {
        "ok": True,
        "exit_code": code,
        "stdout": ctx.stdout.getvalue(),
        "stderr": ctx.stderr.getvalue(),
        "took_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
    if ckey is not None and code == 0 and resp["stdout"]:
        with _CACHE_LOCK:
            _resp_cache_put(ckey, resp)
    return resp


def _dispatch_request(req: dict, ckey=_UNSET, *, _cache_checked: bool = False) -> dict:
    """统一执行调度：并发安全模块走无锁并发槽，其余走 _EXEC_LOCK 兼容路径。"""
    cmod = _resolve_concurrent_module(req.get("script"), req)
    if cmod is not None:
        if not _CONCURRENT_SEM.acquire(timeout=_EXEC_WAIT_S):
            return {"ok": False, "busy": True, "error": "daemon 并发槽已满（客户端应回退冷路径）"}
        try:
            return _run_concurrent(cmod, req, ckey=ckey, _cache_checked=_cache_checked)
        finally:
            _CONCURRENT_SEM.release()
    if not _EXEC_LOCK.acquire(timeout=_EXEC_WAIT_S):
        return {"ok": False, "busy": True, "error": "daemon 正忙（客户端应回退冷路径）"}
    try:
        return _run_request(req, ckey=ckey, _cache_checked=_cache_checked)
    finally:
        _EXEC_LOCK.release()
def _apply_env_overrides(overrides) -> dict:
    """应用请求级环境变量。超过 32KB 整包拒绝，一项都不写。"""
    if not isinstance(overrides, dict):
        return {}
    clean: list[tuple[str, str]] = []
    total = 0
    for k, v in overrides.items():
        if not isinstance(k, str) or not isinstance(v, str) or not k:
            continue
        total += len(k) + len(v)
        if total > _MAX_ENV_OVERRIDE_BYTES:
            return {}
        clean.append((k, v))
    saved: dict = {}
    for k, v in clean:
        saved[k] = os.environ.get(k)
        os.environ[k] = v
    return saved
def _restore_env(saved: dict) -> None:
    for k, prev in saved.items():
        if prev is None: os.environ.pop(k, None)
        else:
            os.environ[k] = prev
_RESP_CACHE: dict[tuple, tuple[float, dict]] = {}
_CACHE_LOCK = threading.Lock()
_RESP_CACHE_MAX = 256
_RESP_CACHE_TTL_S = 60.0
_RESP_CACHE_MAX_BYTES = 16 * 1024 * 1024  # 响应缓存总字节上限 16 MiB，防大报告常驻膨胀
_resp_cache_bytes = 0
def _resp_entry_size(resp: dict) -> int:
    return len(str(resp.get("stdout") or "")) + len(str(resp.get("stderr") or "")) + 256
def _resp_cache_put(ckey: tuple, resp: dict) -> None:
    """写入响应缓存（调用方须持 _CACHE_LOCK）：满条数或满字节时淘汰最久未使用项（LRU）。"""
    global _resp_cache_bytes
    now = time.monotonic()
    # 先顺手清理已过期的队首条目，避免大响应占着内存不释放
    while _RESP_CACHE:
        first_k = next(iter(_RESP_CACHE))
        if now - _RESP_CACHE[first_k][0] > _RESP_CACHE_TTL_S:
            _, expired = _RESP_CACHE.pop(first_k)
            _resp_cache_bytes = max(0, _resp_cache_bytes - _resp_entry_size(expired))
        else:
            break
    prev = _RESP_CACHE.pop(ckey, None)
    if prev is not None:
        _resp_cache_bytes = max(0, _resp_cache_bytes - _resp_entry_size(prev[1]))
    sz = _resp_entry_size(resp)
    if sz > _RESP_CACHE_MAX_BYTES:
        return  # 单条超过总上限时不入缓存
    _RESP_CACHE[ckey] = (now, resp)
    _resp_cache_bytes += sz
    while len(_RESP_CACHE) > _RESP_CACHE_MAX or _resp_cache_bytes > _RESP_CACHE_MAX_BYTES:
        if not _RESP_CACHE:
            break
        _, evicted = _RESP_CACHE.pop(next(iter(_RESP_CACHE)))
        _resp_cache_bytes = max(0, _resp_cache_bytes - _resp_entry_size(evicted))
def _resp_cache_touch(ckey: tuple) -> None:
    """命中时刷新顺序（调用方须持 _CACHE_LOCK）：删后重插把条目挪到末尾成最新。"""
    hit = _RESP_CACHE.pop(ckey, None)
    if hit is not None: _RESP_CACHE[ckey] = hit
_CACHEABLE_SCRIPTS = frozenset({"search", "clarify", "paths", "stats", "budget", "seek", "research", "wide-research"})
_STATEFUL_BUDGET_SUBCMDS = frozenset({"set", "unset", "clear", "reset"})
_STATEFUL_RESEARCH_FLAGS = frozenset({"--write-report", "--write-html", "--pointer-only", "--auto-note", "--allow-recompute", "--run-dir", "--archive-dir", "--archive-tag", "--archive-note", "--search-archive", "merge", "followup"})
_BOOT_NO_CACHE = False
def _seek_dir_stamp(args: list[str], cwd: str = "") -> tuple[int, int]:
    target = cwd or "."
    for i, a in enumerate(args):
        if a in ("--path", "-p") and i + 1 < len(args):
            target = args[i + 1]; break
        if a.startswith("--path="):
            target = a.split("=", 1)[1]; break
    expanded = os.path.expanduser(target)
    if cwd and not os.path.isabs(expanded):
        expanded = os.path.join(cwd, expanded)
    p = os.path.realpath(expanded)
    m1 = m2 = 0
    try: m1 = os.stat(p).st_mtime_ns
    except OSError: pass
    for rel in (".git/index", ".git/HEAD"):
        try: m2 = max(m2, os.stat(os.path.join(p, rel)).st_mtime_ns)
        except OSError: pass
    return m1, m2
def _requests_grok_engine(args: list[str]) -> bool:
    """判断 search CLI 参数是否显式请求了 Grok 引擎（含逗号组合）。"""
    from route_policy import GROK_ENGINES
    for i, arg in enumerate(args):
        if arg == "--":
            break
        option, _, value = arg.partition("=")
        if arg.startswith("-e"):
            value = arg[2:].removeprefix("=")
        elif not (option.startswith("--en") and "--engine".startswith(option)):
            continue
        if not value and i + 1 < len(args):
            value = args[i + 1]
        if any(part.strip() in GROK_ENGINES for part in value.split(",")):
            return True
    return False
def _resp_cache_key(script: str, args: list[str], env: dict | None, cwd: str = "", stdin_text: str | None = None) -> tuple | None:
    if script not in _CACHEABLE_SCRIPTS: return None
    if any(a in ("--no-cache", "--refresh", "--live") for a in args): return None
    if script == "budget" and any(a in _STATEFUL_BUDGET_SUBCMDS for a in args): return None
    if script in ("research", "wide-research") and any(a in _STATEFUL_RESEARCH_FLAGS or a.startswith(("--run-dir=", "--archive-dir=", "--archive-tag=", "--archive-note=", "--search-archive=")) for a in args): return None
    e = env or {}
    if "ARGO_NO_CACHE" in e:
        if no_cache_enabled(env=e): return None
    elif _BOOT_NO_CACHE:
        return None
    if script == "seek":
        env_sig = tuple(sorted((k, str(v)) for k, v in e.items()))
        return (script, tuple(args), env_sig, cwd, _seek_dir_stamp(args, cwd))
    try:
        from config import config_stamp
        stamp = config_stamp()
    except Exception:
        stamp = 0.0
    env_sig = tuple(sorted((k, str(v)) for k, v in e.items()))
    stdin_sig = None
    if stdin_text is not None:
        import hashlib
        stdin_sig = hashlib.sha1(stdin_text.encode("utf-8", "replace")).hexdigest()
    return (script, tuple(args), env_sig, stamp, stdin_sig)
def _replayed(hit: dict, t_req: float) -> dict:
    """响应缓存回放：耗时与缓存标记写成本次调用的，不回放首次请求的数字。

    回放的是首次请求的 stdout，其中 timing.process_ms 等是那一次的耗时、cached 是那一次的
    标记。原样返回会让调用方把旧耗时当成这次的开销（实测 600ms 的请求回放成 41s）。
    只处理单个 JSON 对象且带 timing 的输出；其余输出原样返回。
    """
    took = round((time.perf_counter() - t_req) * 1000.0, 2)
    resp = dict(hit, took_ms=took)
    text = hit.get("stdout") or ""
    if '"timing"' not in text:
        return resp
    try:
        payload = json.loads(text)
    except ValueError:
        return resp
    timing = payload.get("timing") if isinstance(payload, dict) else None
    if not isinstance(timing, dict):
        return resp
    for key in ("stages_ms", "import_ms"):
        if key in timing: timing[key] = 0.0
    if isinstance(timing.get("stages"), list): timing["stages"] = []
    for key in ("overhead_ms", "process_ms", "elapsed_ms"):
        if key in timing: timing[key] = took
    if "elapsed_ms" in payload: payload["elapsed_ms"] = round(took)
    payload["cached"] = True
    if not payload.get("cache_level"): payload["cache_level"] = engine_states.CACHE_LEVEL_UNKNOWN
    try:
        from cli_io import dumps

        resp["stdout"] = dumps(payload)
    except Exception:
        return dict(hit, took_ms=took)
    return resp
def _run_request(req: dict, ckey=_UNSET, *, _cache_checked: bool = False) -> dict:
    _t_req = time.perf_counter()
    script = req.get("script"); module = RUNNABLE.get(script or ""); args = req.get("args") or []
    if module is None: return {"ok": False, "error": f"script 不在白名单: {script!r}"}
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args): return {"ok": False, "error": "args 必须是字符串列表"}
    stdin_text = req.get("stdin")
    if stdin_text is not None and not isinstance(stdin_text, str): return {"ok": False, "error": "stdin 必须是字符串"}
    if not _cache_checked:
        if ckey is _UNSET:
            ckey = _resp_cache_key(script, args, req.get("env"), req.get("cwd") or "", stdin_text)
        if ckey is not None:
            with _CACHE_LOCK:
                hit = _RESP_CACHE.get(ckey)
                if hit is not None: _resp_cache_touch(ckey)
            if hit is not None and (time.monotonic() - hit[0]) < _RESP_CACHE_TTL_S: return _replayed(hit[1], _t_req)
    _ensure_script_import_path(script)
    script_path = os.path.join(SCRIPTS_DIR, f"{module}.py"); t0 = time.perf_counter(); out, err = io.StringIO(), io.StringIO(); code = 0; old_argv, old_cwd, old_stdin = sys.argv, os.getcwd(), sys.stdin; saved_env = _apply_env_overrides(req.get("env"))
    try:
        cwd = req.get("cwd")
        if cwd and os.path.isdir(cwd): os.chdir(cwd)
        if stdin_text is not None: sys.stdin = io.StringIO(stdin_text)
        sys.argv = [script_path] + args
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                import importlib
                mod = importlib.import_module(module); main_fn = getattr(mod, "main", None)
                if module == "search":
                    # 搜索的「进程耗时」以 search_cli 的计时起点为准；模块在常驻进程里只导入一次，
                    # 不重拨的话报出的是 daemon 已运行的时长。本次请求没有重新导入，导入耗时记 0。
                    import search_cli as _cli  # noqa: E402
                    _cli._TRUE_IMPORT_T0 = t0; _cli._TRUE_IMPORTS_DONE = t0
                if callable(main_fn):
                    ret = main_fn()
                    if isinstance(ret, int): code = ret
                else:
                    runpy.run_module(module, run_name="__main__")
            except SystemExit as e:
                code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except BaseException as e:  # 引擎栈漏出的非 SystemExit：按 CLI 语义退出码 1
        code = 1
        err.write(f"\n[daemon] {type(e).__name__}: {e}\n")
    finally:
        _restore_env(saved_env); sys.argv = old_argv; sys.stdin = old_stdin
        with contextlib.suppress(OSError): os.chdir(old_cwd)
    resp = {"ok": True, "exit_code": code, "stdout": out.getvalue(), "stderr": err.getvalue(), "took_ms": round((time.perf_counter() - t0) * 1000, 1)}
    if ckey is not None and code == 0 and resp["stdout"]:
        with _CACHE_LOCK:
            _resp_cache_put(ckey, resp)
    return resp
def _peer_closed(conn: socket.socket) -> bool:
    import select
    try:
        r, _, _ = select.select([conn], [], [], 0)
        if not r: return False
        return conn.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True
_STOP_GRACE_S = 20.0
class _Server:
    def __init__(self, idle_exit_s: float) -> None:
        global _BOOT_NO_CACHE
        _BOOT_NO_CACHE = no_cache_enabled()
        self.idle_exit_s = idle_exit_s; self.stop_evt = threading.Event(); self.active = 0; self.active_lock = threading.Lock(); self.last_activity = time.monotonic(); self.started_at = time.monotonic()
        self.in_run = 0  # 正在执行的 run 数（0/1，受 _EXEC_LOCK 约束）
        self.fp = ""  # 启动时的源码指纹；请求时比对，变更即 stale
    def handle(self, conn: socket.socket) -> None:
        with self.active_lock: self.active += 1
        try:
            conn.settimeout(60)  # 兼容旧值 300s：哑连接不应把空闲退出推迟五分钟
            pending = b""
            while not self.stop_evt.is_set():
                while b"\n" not in pending and len(pending) < MAX_REQ_BYTES:
                    chunk = conn.recv(65536)
                    if not chunk: break
                    pending += chunk
                if not pending: break
                if b"\n" in pending:
                    buf, pending = pending.split(b"\n", 1)
                    too_long = len(buf) > MAX_REQ_BYTES
                else:
                    buf, pending = pending, b""
                    too_long = len(buf) >= MAX_REQ_BYTES
                resp: dict = {"ok": False, "error": "空请求"}
                req: dict = {}
                if too_long:
                    resp = {"ok": False, "error": "请求超长"}
                    buf = b""
                if buf.strip():
                    op = None
                    try:
                        parsed = json.loads(buf.decode("utf-8", "replace"))
                        if isinstance(parsed, dict): req = parsed
                        op = req.get("op")
                        if op == "ping":
                            now = time.monotonic()
                            resp = {"ok": True, "pid": os.getpid(), "state": (engine_states.DAEMON_BUSY if self.in_run else engine_states.DAEMON_RUNNING), "in_run": self.in_run, "uptime_s": round(now - self.started_at, 1), "idle_s": round(now - self.last_activity, 1), "fp": self.fp}
                        elif op == "stop":
                            resp = {"ok": True, "stopping": True}
                            self.stop_evt.set()
                        elif op == "run": resp = self._handle_run(conn, req)
                        else:
                            resp = {"ok": False, "error": f"未知 op: {op!r}"}
                    except Exception as e:
                        print(f"[ERROR] op={op!r} handler {type(e).__name__}: {e}", file=sys.stderr)
                        resp = {"ok": False, "error": f"{type(e).__name__}: {e}"}
                try:
                    _send_tmo = float(req.get("send_timeout"))
                except (TypeError, ValueError):
                    _send_tmo = _SEND_TIMEOUT_S
                conn.settimeout(_send_tmo if _send_tmo > 0 else None); conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                if not req.get("keep_alive"): break
                conn.settimeout(60)
        except OSError:
            pass  # 客户端超时先走：响应丢弃即可，引擎侧照常完成
        finally:
            with contextlib.suppress(OSError): conn.close()
            with self.active_lock: self.active -= 1
    def _handle_run(self, conn: socket.socket, req: dict) -> dict:
        if self.stop_evt.is_set(): return {"ok": False, "error": "daemon 退役中（客户端应回退冷路径）"}
        fp = _code_fingerprint()
        if self.fp and fp and fp != self.fp:
            self.stop_evt.set()  # 旧代码 daemon 退役，下次冷调用按需起新
            return {"ok": False, "stale": True, "error": "仓库源码已变更：daemon 退出，客户端回退冷路径"}
        script = req.get("script"); args = req.get("args") or []
        ckey = _UNSET
        if isinstance(args, list) and all(isinstance(a, str) for a in args):
            if script == "search" and _requests_grok_engine(args):
                # 付费请求只在调用者进程执行：避开常驻环境、响应缓存及断线后的二次计费。
                return {"ok": False, "busy": True, "error": "Grok 搜索须由客户端单次执行"}
            ckey = _resp_cache_key(script or "", args, req.get("env"), req.get("cwd") or "", req.get("stdin") if isinstance(req.get("stdin"), str) else None)
            if ckey is not None:
                with _CACHE_LOCK:
                    hit = _RESP_CACHE.get(ckey)
                    if hit is not None: _resp_cache_touch(ckey)
                if hit is not None and (time.monotonic() - hit[0]) < _RESP_CACHE_TTL_S:
                    self.last_activity = time.monotonic()
                    return _replayed(hit[1], time.perf_counter())
        cmod = _resolve_concurrent_module(script, req)
        if cmod is not None:
            if not _CONCURRENT_SEM.acquire(timeout=_EXEC_WAIT_S):
                return {"ok": False, "busy": True, "error": "daemon 并发槽已满（客户端应回退冷路径）"}
            try:
                if self.stop_evt.is_set(): return {"ok": False, "error": "daemon 退役中（客户端应回退冷路径）"}
                if _peer_closed(conn): return {"ok": False, "error": "客户端已断开，跳过执行"}
                with self.active_lock:
                    self.last_activity = time.monotonic(); self.in_run += 1
                try:
                    resp = _run_concurrent(cmod, req, ckey=ckey, _cache_checked=(ckey is not _UNSET))
                finally:
                    with self.active_lock:
                        self.in_run -= 1; self.last_activity = time.monotonic()
                return resp
            finally:
                _CONCURRENT_SEM.release()
        if not _EXEC_LOCK.acquire(timeout=_EXEC_WAIT_S): return {"ok": False, "busy": True, "error": "daemon 正忙（客户端应回退冷路径）"}
        try:
            if self.stop_evt.is_set(): return {"ok": False, "error": "daemon 退役中（客户端应回退冷路径）"}
            if _peer_closed(conn): return {"ok": False, "error": "客户端已断开，跳过执行"}
            with self.active_lock:
                self.last_activity = time.monotonic(); self.in_run += 1
            try:
                resp = _run_request(req, ckey=ckey, _cache_checked=(ckey is not _UNSET))
            finally:
                with self.active_lock:
                    self.in_run -= 1
            self.last_activity = time.monotonic(); return resp
        finally:
            _EXEC_LOCK.release()
    def serve_forever(self) -> None:
        sp = _sock_path(); d = os.path.dirname(sp)
        if d: os.makedirs(d, exist_ok=True)
        if d.startswith("/tmp/argo-daemon-"):
            os.chmod(d, 0o700)  # 短路径位落在共享 /tmp：目录必须锁回本用户
        # POSIX 下持文件锁贯穿 daemon 生命周期，从根源杜绝并发双启互相抢 bind socket
        _lock_fd = None
        if os.name != "nt":
            try:
                import fcntl
                lock_path = _pid_path() + ".lock"
                os.makedirs(os.path.dirname(lock_path), exist_ok=True)
                _lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
                # 退役中的旧实例可能仍持锁（socket 已摘、正在收尾）：短暂重试等它释放，
                # 否则陈旧自愈的新实例会直接放弃启动，start 等成「启动超时」。
                _lock_deadline = time.monotonic() + 3.0
                while True:
                    try:
                        fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= _lock_deadline:
                            raise
                        time.sleep(0.05)
            except BlockingIOError:
                print(f"[daemon] 已有实例持有锁，跳过重复启动 pid={os.getpid()}", flush=True)
                if _lock_fd is not None:
                    with contextlib.suppress(OSError): os.close(_lock_fd)
                return
            except OSError:
                if _lock_fd is not None:
                    with contextlib.suppress(OSError): os.close(_lock_fd)
                _lock_fd = None
        listen_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listen_sock.bind(sp)
        except OSError as e:
            print(f"[daemon] bind 失败 {sp}: {e}", flush=True)
            if _lock_fd is not None:
                with contextlib.suppress(OSError): os.close(_lock_fd)
            raise
        os.chmod(sp, 0o600)  # UDS 连接权限=文件权限；默认 umask 会放出组/其他可连
        global _BOOT_ENV
        _BOOT_ENV = {k: v for k, v in os.environ.items()}
        try:
            import tail_completion as _tc
            _tc.set_daemon_mode(True)
        except ImportError:
            pass
        listen_sock.listen(16)
        self.fp = _code_fingerprint()  # 请求期比对；源码一变即 stale（见 _handle_run）
        _atomic_write(_pid_path(), f"{os.getpid()}\n"); _atomic_write(_pointer_path(), sp + "\n")
        def _on_term(_sig, _frm) -> None: self.stop_evt.set()
        signal.signal(signal.SIGTERM, _on_term); signal.signal(signal.SIGINT, _on_term)
        def _run_idle_maintenance() -> None:
            try:
                from source_canary import maybe_run_background_canary
                maybe_run_background_canary()
            except (ImportError, OSError, RuntimeError):
                pass
            try:
                import zhihu_quota
                if zhihu_quota._secret():
                    zhihu_quota.fetch_quota(refresh=False, timeout=5.0)
            except (ImportError, OSError, RuntimeError):
                pass
            try:
                from fetch_lane_planner import flush_lane_memory
                flush_lane_memory()
            except (ImportError, OSError, RuntimeError):
                pass
            try:
                import conn_pool
                conn_pool.clear()
            except (ImportError, OSError, RuntimeError):
                pass
            try:
                import fetch_browser
                if hasattr(fetch_browser, "close_warm_cdp"):
                    fetch_browser.close_warm_cdp()
            except (ImportError, OSError, RuntimeError):
                pass
        def _watchdog() -> None:
            idle_maint_done = False
            while not self.stop_evt.wait(5.0):
                idle_s = time.monotonic() - self.last_activity
                if idle_maint_done and idle_s < 30.0:
                    idle_maint_done = False  # 恢复活跃后重置，下次再空闲仍会执行维护
                if not idle_maint_done and self.active == 0 and idle_s > 60.0:
                    idle_maint_done = True
                    _run_idle_maintenance()
                if self.idle_exit_s > 0 and self.active == 0 and idle_s > self.idle_exit_s:
                    print(f"[daemon] 空闲 {self.idle_exit_s:.0f}s，自杀退出", flush=True)
                    self.stop_evt.set()
        threading.Thread(target=_watchdog, daemon=True).start()
        def _prewarm() -> None:
            if not _EXEC_LOCK.acquire(timeout=0.05): return
            try:
                if self.stop_evt.is_set(): return
                import search  # noqa: F401
                import search_cli  # noqa: F401
                from route_domains import warm_compiled_domains
                warm_compiled_domains()
            except Exception:
                pass
            finally:
                _EXEC_LOCK.release()
        threading.Thread(target=_prewarm, name="argo-daemon-warm", daemon=True).start(); print(f"[daemon] pid={os.getpid()} socket={sp} 就绪", flush=True)
        try:
            listen_sock.settimeout(2.0)
            while not self.stop_evt.is_set():
                try:
                    conn, _ = listen_sock.accept()
                except socket.timeout:
                    continue
                threading.Thread(target=self.handle, args=(conn,), daemon=True).start()
            with contextlib.suppress(OSError): listen_sock.close()
            # 先放锁再摘 socket：_quiet_stop 以 socket 消失为「旧实例已停」判据，
            # 锁若留到 finally 才放，新实例会在 socket 消失后抢锁失败直接退出。
            if _lock_fd is not None:
                with contextlib.suppress(OSError): os.close(_lock_fd)
                _lock_fd = None
            for p in (_sock_path(), _pointer_path(), _marker_path()):
                with contextlib.suppress(OSError): os.unlink(p)
            deadline = time.monotonic() + _STOP_GRACE_S
            while time.monotonic() < deadline and self.in_run > 0: time.sleep(0.05)
        finally:
            try:
                import conn_pool
                conn_pool.clear()
            except (ImportError, OSError, RuntimeError):
                pass
            try:
                import fetch_browser
                if hasattr(fetch_browser, "close_warm_cdp"):
                    fetch_browser.close_warm_cdp()
            except (ImportError, OSError, RuntimeError):
                pass
            with contextlib.suppress(OSError): os.unlink(_pid_path())
            if _lock_fd is not None:
                with contextlib.suppress(OSError): os.close(_lock_fd)
            print("[daemon] 已退出", flush=True)
def _quiet_stop(sp: str) -> bool:
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(2.0); s.connect(sp)
        s.sendall(b'{"op":"stop"}\n')
        s.close()
    except OSError:
        return _alive() is None
    deadline = time.time() + 10
    while time.time() < deadline:
        if not os.path.exists(sp): return True
        time.sleep(0.1)
    return False
def _terminate_pid(pid: int) -> None:
    if os.name == "nt":
        import subprocess
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=5); return
    os.kill(pid, signal.SIGTERM)
def _redirect_stdio_to_log() -> None:
    log_dir = os.path.dirname(_log_path())
    if log_dir: os.makedirs(log_dir, exist_ok=True)
    _rotate_log_if_needed(); log = open(_log_path(), "ab", buffering=0)
    devnull = open(os.devnull, "rb")
    os.dup2(devnull.fileno(), 0); os.dup2(log.fileno(), 1); os.dup2(log.fileno(), 2)
    with contextlib.suppress(OSError): devnull.close()
    with contextlib.suppress(OSError): log.close()
def _wait_ready_and_report(args: argparse.Namespace) -> int:
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            info = ping(_sock_path(), 0.5)
            msg = {"ok": True, "pid": info.get("pid")}
            print(json.dumps(msg, ensure_ascii=False) if args.json else f"argo daemon 已启动 pid={info.get('pid')} socket={_sock_path()}"); return 0
        except Exception:
            time.sleep(0.05)
    print(json.dumps({"ok": False, "error": "启动超时", "log": _log_path()}, ensure_ascii=False) if args.json else f"argo daemon 启动超时，看日志：{_log_path()}", file=sys.stderr)
    return 1
def _start_detached_windows(args: argparse.Namespace) -> int:
    import subprocess
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    cmd = [sys.executable, os.path.abspath(__file__), "start", "--foreground", "--detached-log", "--idle-exit", str(args.idle_exit)]
    subprocess.Popen(cmd, creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); return _wait_ready_and_report(args)
def _start(args: argparse.Namespace) -> int:
    alive = _alive()
    if alive:
        cur_fp = _code_fingerprint(force=True); running_fp = alive.get("fp") or ""
        if running_fp and cur_fp and running_fp != cur_fp:
            if not args.json: print(f"argo daemon 检出旧代码实例（pid={alive.get('pid')}），重启", file=sys.stderr)
            if _quiet_stop(_sock_path()):
                alive = None  # 让流程继续到启动
            else:
                print(json.dumps({"ok": False, "error": "旧实例未能停止"}, ensure_ascii=False) if args.json else "旧代码 daemon 未能停止；先 `argo daemon stop`", file=sys.stderr)
                return 1
        else:
            print(json.dumps({"ok": True, "already_running": True, **alive}, ensure_ascii=False) if args.json else f"argo daemon 已在运行 pid={alive.get('pid')}")
            return 0
    stub = _pid_path() + ".starting"
    try:
        os.makedirs(os.path.dirname(stub), exist_ok=True)
    except OSError:
        pass
    acquired = False
    for _attempt in range(3):
        try:
            fd = os.open(stub, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600); os.close(fd); acquired = True; break
        except FileExistsError:
            try:
                if time.time() - os.stat(stub).st_mtime > 20: os.unlink(stub); continue
            except OSError:
                pass
            deadline = time.time() + 10
            while time.time() < deadline:
                info = _alive()
                if info:
                    print(json.dumps({"ok": True, "already_running": True, **info}, ensure_ascii=False) if args.json else f"argo daemon 已在运行 pid={info.get('pid')}")
                    return 0
                if not os.path.exists(stub):
                    break  # 对方放行：回到循环重抢 stub
                time.sleep(0.1)
        except OSError:
            break  # stub 建不了（只读状态目录等）：退回无互斥的老路，不阻断启动
    else:
        print(json.dumps({"ok": False, "error": "另一进程正在启动 daemon，等待超时"}, ensure_ascii=False) if args.json else "另一进程正在启动 argo daemon（等待超时）", file=sys.stderr)
        return 1
    is_child = False
    try:
        sp = _sock_path()
        if os.path.exists(sp):
            try:
                ping(sp, 2.0)
            except OSError as e:
                if e.errno not in (errno.ECONNREFUSED, errno.ENOENT):
                    print(json.dumps({"ok": False, "error": "daemon socket 存在但无响应"}, ensure_ascii=False) if args.json else "argo daemon socket 存在但无响应；先 `argo daemon stop`", file=sys.stderr)
                    return 1
                if e.errno == errno.ECONNREFUSED:
                    with contextlib.suppress(OSError): os.unlink(sp)
            except Exception:
                pass
        if args.foreground:
            if getattr(args, "detached_log", False): _redirect_stdio_to_log()
            _serve_child(args); return 0
        if os.name == "nt": return _start_detached_windows(args)
        pid = os.fork()
        if pid > 0: return _wait_ready_and_report(args)
        is_child = True; os.setsid(); _redirect_stdio_to_log(); _serve_child(args); return 0
    finally:
        if not is_child:
            with contextlib.suppress(OSError): os.unlink(stub)
def _serve_child(args: argparse.Namespace) -> None:
    sys.stdout = _TimestampedStdout(sys.stdout); sys.stderr = _TimestampedStdout(sys.stderr)
    try:
        from engine_env import sync_envfile_to_environ
        sync_envfile_to_environ()
    except Exception:
        pass  # env 文件读不到不拦 daemon：引擎侧按各自缺 key 的既有口径失败
    _Server(args.idle_exit).serve_forever()
def _stop(args: argparse.Namespace) -> int:
    sp = _sock_path()
    try:
        ping(sp, 1.0); s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.settimeout(2.0); s.connect(sp)
        s.sendall(b'{"op":"stop"}\n')
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk: break
            buf += chunk
        s.close(); deadline = time.time() + 5
        while time.time() < deadline and os.path.exists(sp): time.sleep(0.05)
        pid = None
        try:
            with open(_pid_path(), encoding="utf-8") as f: pid = int(f.read().strip())
        except (OSError, ValueError):
            pass
        if pid:
            grace = time.time() + _STOP_GRACE_S
            while time.time() < grace:
                if not _pid_alive(pid):
                    break  # 进程已退出：真停
                time.sleep(0.1)
        with contextlib.suppress(OSError): os.unlink(_marker_path())
        print(json.dumps({"ok": True, "stopped": True, "pid": pid}, ensure_ascii=False) if args.json else "argo daemon 已停止")
        return 0
    except Exception:
        killed = None
        try:
            with open(_pid_path(), encoding="utf-8") as f: pid = int(f.read().strip())
            if _pid_is_daemon(pid): _terminate_pid(pid); killed = pid
        except (OSError, ValueError):
            pass
        for p in (sp, _pointer_path(), _pid_path(), _marker_path()):
            with contextlib.suppress(OSError): os.unlink(p)
        print(json.dumps({"ok": True, "stopped": True, "killed": killed}, ensure_ascii=False) if args.json else "argo daemon 已清理")
        return 0
def _status(args: argparse.Namespace) -> int:
    # Windows 不自动拉起 daemon（bin/argo._daemon_autostart），状态必须说清
    # 走冷路径，避免误以为「未运行＝故障」。手动 start 的 detached 路径仍可用，
    # 此时 running 照常如实报告；state 仍用登记词表，不新增状态值。
    on_windows = os.name == "nt"
    alive = _alive(); state = (str(alive.get("state") or engine_states.DAEMON_RUNNING) if alive else engine_states.DAEMON_STOPPED)
    payload = {"ok": True, "running": bool(alive), "state": state, "socket": _sock_path(), "pid": (alive or {}).get("pid")}
    if on_windows and not alive:
        payload["autostart"] = "disabled_on_windows"; payload["note"] = "Windows 不自动拉起 daemon，本次调用走冷路径；可手动 `argo daemon start`"
    if args.json: print(json.dumps(payload, ensure_ascii=False))
    else:
        if alive: print(f"argo daemon 运行中 pid={alive.get('pid')} socket={_sock_path()}")
        elif on_windows: print(f"argo daemon 未运行（socket={_sock_path()}）；Windows 不自动拉起，调用走冷路径，可手动 `argo daemon start`")
        else: print(f"argo daemon 未运行（socket={_sock_path()}）")
    return 0
def _cli() -> int:
    ensure_utf8_stdio()  # 入口第一件事：钉住 stdout/stderr 编码（见 cli_io）
    ap = argparse.ArgumentParser(description="argo 常驻 daemon（消 CLI 每次调用的启动+import 固定成本）"); sub = ap.add_subparsers(dest="cmd", required=True); p_start = sub.add_parser("start", help="启动 daemon（默认后台化）")
    p_start.add_argument("--foreground", action="store_true", help="前台运行（调试用）"); p_start.add_argument("--detached-log", action="store_true", help=argparse.SUPPRESS)
    p_start.add_argument("--idle-exit", type=float, default=1800.0, help="空闲 N 秒后自杀退出；0=常驻不退（默认 1800）")
    for p in (p_start, sub.add_parser("status"), sub.add_parser("stop")): p.add_argument("--json", action="store_true", help="机器可读输出")
    args = ap.parse_args()
    if args.cmd == "start": return _start(args)
    if args.cmd == "stop": return _stop(args)
    return _status(args)
if __name__ == "__main__": raise SystemExit(_cli())
