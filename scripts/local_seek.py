#!/usr/bin/env python3
"""local_seek.py — 本地文件命中（--include-local 用；或用 local-seek 的 seek.py --path <目录>）。"""
from __future__ import annotations
import contextlib, contextvars, json, os, re, sys, threading, time
from pathlib import Path
from typing import Any, Iterator
_LOCAL_SEEK_TIMEOUT_S = 3.0
_TLS = threading.local()
_REQ_STATE: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("argo_local_seek_state", default=None)
_STATE_LOCK = threading.Lock()
_LAST_LOCAL_SEEK_MS = 0
_LAST_LOCAL_SEEK_COUNT = 0
_LAST_LOCAL_SEEK_SKIPPED = False
_LAST_LOCAL_SEEK_QUERY = ""
_LAST_WRITTEN_GLOBALS = (0, 0, False, "")
def _new_state() -> dict[str, Any]:
    return {"ms": 0, "count": 0, "skipped": False, "query": "", "warnings": [], "written": False}
def _tls_state() -> dict[str, Any]:
    st = getattr(_TLS, "state", None)
    if st is None:
        st = _new_state(); _TLS.state = st
    return st
def _active_state() -> dict[str, Any]:
    req = _REQ_STATE.get()
    return req if req is not None else _tls_state()
@contextlib.contextmanager
def local_seek_scope() -> Iterator[dict[str, Any]]:
    """按单次搜索请求隔离 local_seek 记账与告警，支持跨工作线程透传（配合 copy_context().run）。"""
    st = _new_state()
    tok = _REQ_STATE.set(st)
    try:
        yield st
    finally:
        _REQ_STATE.reset(tok)
def _record_globals(ms: int, count: int, skipped: bool, query: str) -> None:
    global _LAST_LOCAL_SEEK_MS, _LAST_LOCAL_SEEK_COUNT, _LAST_LOCAL_SEEK_SKIPPED, _LAST_LOCAL_SEEK_QUERY, _LAST_WRITTEN_GLOBALS
    with _STATE_LOCK:
        _LAST_LOCAL_SEEK_MS = ms; _LAST_LOCAL_SEEK_COUNT = count
        _LAST_LOCAL_SEEK_SKIPPED = skipped; _LAST_LOCAL_SEEK_QUERY = query
        _LAST_WRITTEN_GLOBALS = (ms, count, skipped, query)
def _read_accounting_state() -> dict[str, Any]:
    req = _REQ_STATE.get()
    if req is not None:
        with _STATE_LOCK:
            return {"ms": req["ms"], "count": req["count"], "skipped": req["skipped"], "query": req["query"]}
    with _STATE_LOCK:
        cur = (_LAST_LOCAL_SEEK_MS, _LAST_LOCAL_SEEK_COUNT, _LAST_LOCAL_SEEK_SKIPPED, _LAST_LOCAL_SEEK_QUERY)
        ext_override = cur != _LAST_WRITTEN_GLOBALS
    if not ext_override:
        st = getattr(_TLS, "state", None)
        if st is not None and st.get("written"):
            return st
    return {"ms": cur[0], "count": cur[1], "skipped": cur[2], "query": cur[3]}
def local_seek_last_skipped() -> bool:
    return bool(_read_accounting_state()["skipped"])
def local_seek_last_query() -> str:
    return str(_read_accounting_state()["query"])
def local_seek_accounting() -> dict[str, Any]:
    """最近一次本机检索的账（请求作用域优先，其次线程局部，兼顾直接写模块变量的单测钩子）。"""
    st = _read_accounting_state()
    if st["skipped"]: return {"local_seek_skipped": True}
    return {"local_seek_ms": st["ms"], "local_seek_count": st["count"]}
_LOCAL_SEEK_MAX_HITS = 3
_SEARCH_WARNINGS: list[str] = []
def _note_warning(msg: str, echo: bool = True) -> None:
    with _STATE_LOCK:
        _active_state()["warnings"].append(msg)
    if echo: sys.stderr.write(msg + "\n")
def drain_search_warnings() -> list[str]:
    """取出并清空当前请求/线程搜索期告警（search.py 在响应组装完后合并进 warnings[]）。"""
    with _STATE_LOCK:
        st = _active_state()
        out = st["warnings"][:]
        st["warnings"].clear()
        if _SEARCH_WARNINGS:
            out.extend(_SEARCH_WARNINGS); _SEARCH_WARNINGS.clear()
    return out
_BROAD_LOCAL_ROOTS = ("/", "/tmp", "/private/tmp", "/var", "/usr", "/System", "/Library", "/Applications", "/Volumes", "/Network", "/mnt", "/cygdrive")
_WIN_DRIVE_ROOT_RE = re.compile(r"^[A-Za-z]:[\\/]?$")
_OWN_INSTALL_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
_LOCAL_SEEK_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_LOCAL_SEEK_TTL_S = 3600.0
_LOCAL_SEEK_CACHE_MAX = 64
_SEEK_MODULE_CACHE: dict[str, Any] = {}
_LOCAL_SEEK_EXECUTOR = None
def get_local_seek_executor():
    global _LOCAL_SEEK_EXECUTOR
    if _LOCAL_SEEK_EXECUTOR is None:
        import concurrent.futures
        _LOCAL_SEEK_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-seek")
    return _LOCAL_SEEK_EXECUTOR
_SEEK_DISK_CACHE_MAX = 64
_SEEK_DISK_SCHEMA = 1
def _seek_disk_cache_path() -> Path:
    try:
        import argo_paths
        return Path(argo_paths.state_path("local_seek_cache.json"))
    except Exception:
        return Path(os.path.expanduser("~/.cache/unified-search/local_seek_cache.json"))
def _seek_disk_cache_get(key: str) -> list[dict[str, Any]] | None:
    try:
        p = _seek_disk_cache_path()
        if not p.is_file(): return None
        with p.open("r", encoding="utf-8") as f: data = json.load(f)
        rec = data.get(key) if isinstance(data, dict) else None
        if not isinstance(rec, dict): return None
        if rec.get("v") != _SEEK_DISK_SCHEMA: return None
        if time.time() - rec.get("ts", 0) >= _LOCAL_SEEK_TTL_S: return None
        results = rec.get("results")
        if not isinstance(results, list): return None
        return [dict(r) if isinstance(r, dict) else r for r in results]
    except Exception:
        return None
def _seek_disk_cache_put(key: str, results: list[dict[str, Any]]) -> None:
    try:
        p = _seek_disk_cache_path(); now = time.time()
        try:
            with p.open("r", encoding="utf-8") as f: data = json.load(f)
            data = data if isinstance(data, dict) else {}
        except Exception:
            data = {}  # 损坏文件：整表重建（缓存可牺牲，搜索不可牺牲）
        data = {k: v for k, v in data.items() if isinstance(v, dict) and now - v.get("ts", 0) < _LOCAL_SEEK_TTL_S}
        data[key] = {"v": _SEEK_DISK_SCHEMA, "ts": now, "results": results}
        if len(data) > _SEEK_DISK_CACHE_MAX:
            for k in sorted(data, key=lambda k: data[k].get("ts", 0))[:len(data) - _SEEK_DISK_CACHE_MAX]: data.pop(k, None)
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            import argo_paths
            argo_paths.atomic_write_json(p, data, indent=None)  # mkstemp 唯一 tmp，失败自清理
        except (ImportError, AttributeError):
            tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
            with tmp.open("w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, p)  # 原子替换：ImportError 分支不依赖未绑定的 argo_paths
    except Exception:
        pass
def resolve_include_local(include_local: bool | None, mode: str, query: str = "", domain: str | None = None) -> bool:
    """include-local 三态解析：True/False 显式，None=信号驱动。"""
    if include_local is not None: return bool(include_local)
    try:
        from local_intent import should_run_local_by_signal, should_skip_local
        if should_skip_local(domain, query): return False
        if should_run_local_by_signal(query, domain): return True
    except Exception:
        pass  # 判据失败 fail-open：宁可多搜一次本地，也不误杀
    return False
def _max_local_hits() -> int:
    try:
        raw = os.environ.get("ARGO_LOCAL_SEEK_MAX_HITS")
        if raw is not None and raw.strip() != "": return max(0, int(raw))
    except (TypeError, ValueError):
        pass
    return _LOCAL_SEEK_MAX_HITS
def _is_broad_local_root(path: str) -> bool:
    try:
        real = os.path.realpath(path)
    except OSError:
        return True
    home = os.path.realpath(os.path.expanduser("~"))
    if real == home: return True
    if _WIN_DRIVE_ROOT_RE.match(path) or _WIN_DRIVE_ROOT_RE.match(real): return True
    for root in _BROAD_LOCAL_ROOTS:
        if real == root or real == os.path.realpath(root): return True
    return False
def _is_own_install_root(path: str) -> bool:
    try:
        real = os.path.realpath(path)
    except OSError:
        return False
    return real == _OWN_INSTALL_ROOT or real.startswith(_OWN_INSTALL_ROOT + os.sep)
def _detect_project_root(start_dir: str | None = None) -> str | None:
    try:
        cur = Path(start_dir or os.getcwd()).resolve(); markers = {".git", "pyproject.toml", "package.json", "Cargo.toml", "go.mod"}
        for parent in [cur] + list(cur.parents):
            if any((parent / m).exists() for m in markers):
                p_str = str(parent)
                if not _is_broad_local_root(p_str) and not _is_own_install_root(p_str): return p_str
    except Exception:
        pass
    return None
def _local_seek_dir() -> str | None:
    cwd = os.getcwd()
    if _is_broad_local_root(cwd) or _is_own_install_root(cwd): return None
    return _detect_project_root(cwd) or cwd
_CACHED_TARGETED_ROOTS: tuple[tuple[str, ...], float, list[str]] | None = None
_TARGETED_ROOTS_CACHE_TTL_S = 60.0
def _candidate_targeted_roots() -> list[str]:
    global _CACHED_TARGETED_ROOTS
    env_key = (os.environ.get("ARGO_LOCAL_SEEK_ROOTS", ""), os.environ.get("WORKSPACE", ""), os.environ.get("PROJECT_DIR", ""), os.environ.get("CI_PROJECT_DIR", ""))
    if (_CACHED_TARGETED_ROOTS is not None and _CACHED_TARGETED_ROOTS[0] == env_key and time.time() - _CACHED_TARGETED_ROOTS[1] < _TARGETED_ROOTS_CACHE_TTL_S): return list(_CACHED_TARGETED_ROOTS[2])
    raw = env_key[0].strip()
    if raw:
        cands = [p for p in raw.split(os.pathsep) if p.strip()]
        valid_roots = [c for c in cands if os.path.isdir(c) and not _is_own_install_root(c) and not _is_broad_local_root(c)]; _CACHED_TARGETED_ROOTS = (env_key, time.time(), list(valid_roots)); return valid_roots
    cands: list[str] = []
    for env_var in ("WORKSPACE", "PROJECT_DIR", "CI_PROJECT_DIR"):
        v = os.environ.get(env_var, "").strip()
        if v and os.path.isdir(v): cands.append(v)
    for container_root in ("/workspace", "/app", "/project"):
        if os.path.isdir(container_root): cands.append(container_root)
    home = os.path.realpath(os.path.expanduser("~"))
    standard_roots = [
        os.path.join(home, ".agents", "skills"),  # Agent Skills 行业规范目录
        os.path.join(home, ".claude", "skills"),  # Claude 客户端规范目录
        os.path.join(home, ".codex", "skills"),   # Codex 客户端规范目录
        os.path.join(home, "workspace"),          # 通用工作区目录
        os.path.join(home, "projects"),           # 通用工程目录
        os.path.join(home, "notes"),              # 通用笔记目录
    ]
    cands.extend(standard_roots); seen = set(); valid_roots = []
    for c in cands:
        try:
            real_c = os.path.realpath(os.path.expanduser(c))
        except OSError:
            continue
        if real_c in seen: continue
        seen.add(real_c)
        if os.path.isdir(real_c) and not _is_broad_local_root(real_c) and not _is_own_install_root(real_c): valid_roots.append(real_c)
    _CACHED_TARGETED_ROOTS = (env_key, time.time(), list(valid_roots)); return valid_roots
def _run_local_seek(query: str, max_n: int = 5, search_dir: str | None = None, warn: bool = True, echo: bool = True) -> list[dict[str, Any]]:
    _t0 = time.time()
    try:
        from local_intent import extract_local_search_query
    except ImportError:
        effective_query = query
    else:
        effective_query = extract_local_search_query(query)
    _ls_query = effective_query if effective_query != query else ""
    _st = _active_state()
    with _STATE_LOCK:
        _st.update(query=_ls_query, skipped=False, ms=0, count=0, written=True)
    target = search_dir or _local_seek_dir(); is_targeted_fallback = not target; targets = [target] if target else _candidate_targeted_roots()
    if not targets:
        if warn: _note_warning("  [include-local] 当前目录处于宽泛根且未发现预设私域资产目录，已跳过本地检索；" "要搜特定目录请指定 --path 或切换到目标目录重试", echo)
        _ms = int((time.time() - _t0) * 1000)
        with _STATE_LOCK:
            _st.update(skipped=True, ms=_ms, count=0, written=True)
        _record_globals(_ms, 0, True, _ls_query)
        return []
    from seek_locator import resolve_seek_py
    seek_py = resolve_seek_py(); _seek_py_ok = bool(seek_py) and os.path.isfile(seek_py)
    _doc_idx_ok = _doc_index_enabled()
    combined_hits: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    _cap = min(max_n, _max_local_hits()); _targeted_deadline = (_t0 + 0.35) if is_targeted_fallback else None
    from cache_guard import no_cache_enabled
    bypass_cache = no_cache_enabled()
    for tgt in targets:
        if _targeted_deadline and time.time() >= _targeted_deadline: break
        # 缓存值内嵌目录与 git 索引 mtime 戳：保持原有 key 形态兼容既有单测，同时文件变动立即失效。
        _dir_m = 0
        try: _dir_m = os.stat(tgt).st_mtime_ns
        except OSError: pass
        for _rel in (".git/index", ".git/HEAD"):
            try: _dir_m = max(_dir_m, os.stat(os.path.join(tgt, _rel)).st_mtime_ns)
            except OSError: pass
        cache_key = f"{effective_query}|{max_n}|{tgt}"; cached = None if bypass_cache else _LOCAL_SEEK_CACHE.get(cache_key)
        _mem_ok = (cached is not None and time.time() - cached[0] < _LOCAL_SEEK_TTL_S and (len(cached) < 3 or cached[2] == _dir_m))
        if _mem_ok: hits = cached[1]
        else:
            disk_key = f"{cache_key}|{_dir_m}"
            disk_hit = None if bypass_cache else _seek_disk_cache_get(disk_key)
            if disk_hit is not None:
                if len(_LOCAL_SEEK_CACHE) >= _LOCAL_SEEK_CACHE_MAX: _LOCAL_SEEK_CACHE.clear()
                _LOCAL_SEEK_CACHE[cache_key] = (time.time(), disk_hit, _dir_m); hits = disk_hit
            else:
                if not _seek_py_ok and not _doc_idx_ok: continue
                payload = None; _budget = (min(_LOCAL_SEEK_TIMEOUT_S, max(0.1, _targeted_deadline - time.time())) if _targeted_deadline else _LOCAL_SEEK_TIMEOUT_S)
                try:
                    payload = seek_query_payload(effective_query, tgt, max_n, time_budget=_budget, warn=warn, echo=echo)
                except Exception:
                    payload = None
                # 定向回退模式有 0.35s 紧预算：进程内超时后不得反向回退 3.0s 子进程击穿延迟预算。
                if payload is None and not is_targeted_fallback and _seek_py_ok:
                    payload = _seek_query_subprocess(seek_py, effective_query, tgt, max_n)
                if payload is None or payload.get("_error"): hits = []
                else:
                    hits = _payload_to_hits(payload, max_n, cache_key)
                    if cache_key in _LOCAL_SEEK_CACHE:
                        _LOCAL_SEEK_CACHE[cache_key] = (_LOCAL_SEEK_CACHE[cache_key][0], hits, _dir_m)
                    if not bypass_cache: _seek_disk_cache_put(disk_key, hits)
        for h in hits:
            u = h.get("url")
            if u not in seen_urls:
                seen_urls.add(u); combined_hits.append(h)
                if len(combined_hits) >= _cap: break
        if len(combined_hits) >= _cap: break
    _skipped = False
    if not _seek_py_ok and not combined_hits:
        _skipped = True
        if warn:
            if _doc_idx_ok:
                _note_warning("  [include-local] 未找到 local-seek 的 seek.py，仅执行了文档索引检索且无命中", echo)
            else:
                _note_warning("  [include-local] 未找到 local-seek 的 seek.py 且无缓存命中，" "本机文件检索未执行", echo)
    _ms = int((time.time() - _t0) * 1000); _cnt = len(combined_hits)
    with _STATE_LOCK:
        _st.update(ms=_ms, count=_cnt, skipped=_skipped, written=True)
    _record_globals(_ms, _cnt, _skipped, _ls_query)
    return combined_hits[:_cap]
def _load_seek_module(seek_py: str):
    mod = _SEEK_MODULE_CACHE.get(seek_py)
    if mod is not None: return mod
    import importlib.util
    seek_dir = os.path.dirname(os.path.abspath(seek_py))
    if seek_dir and seek_dir not in sys.path: sys.path.insert(0, seek_dir)
    spec = importlib.util.spec_from_file_location("argo_seek_impl", seek_py)
    if spec is None or spec.loader is None: return None
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); _SEEK_MODULE_CACHE[seek_py] = mod; return mod
def _doc_index_enabled() -> bool:
    return os.environ.get("ARGO_LOCAL_DOC_INDEX", "1").strip().lower() not in ("0", "false", "off")


def _merge_fts_and_seek(fts_payload: dict[str, Any], seek_payload: dict[str, Any], max_n: int) -> dict[str, Any]:
    """FTS5 文档命中在前、seek.py 代码命中在后，按真实路径去重并截断到 max_n。"""
    fts_hits = [h for h in (fts_payload.get("results") or []) if isinstance(h, dict)]
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for h in fts_hits + [h for h in (seek_payload.get("results") or []) if isinstance(h, dict)]:
        p = h.get("path") or h.get("file") or ""
        key = os.path.realpath(p) if p else ""
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        merged.append(h)
        if len(merged) >= max_n:
            break
    out = dict(fts_payload)
    out["results"] = merged
    out["total"] = len(merged)
    out["count"] = len(merged)
    out["mode"] = "fts5"
    out["engine"] = "fts5" if len(merged) <= len(fts_hits) else "fts5+seek"
    return out


def seek_query_payload(query: str, target: str, max_n: int, exact: bool = False, time_budget: float | None = None, warn: bool = False, echo: bool = True, mode: str = "text") -> dict[str, Any] | None:
    """H2 公共入口：text 非 exact 先查 SQLite FTS5 文档索引，再合并 seek.run_query 的代码命中。

    FTS5 无结果或关闭时原样返回 seek.run_query 的 payload（保持 mode/count 契约）；
    FTS5 有结果但 seek.py 不可用或报错时保留 FTS5 结果，不因代码检索失败丢弃文档命中。
    """
    fts_payload: dict[str, Any] | None = None
    fts_attempted = False
    if mode == "text" and not exact and _doc_index_enabled():
        fts_attempted = True
        try:
            from local_doc_index import search_docs
            fts_payload = search_docs(query, target, max_results=max(max_n, 1))
        except Exception as e:
            if warn:
                _note_warning(f"  [include-local] FTS5 文档索引不可用（{type(e).__name__}: {e}），回退 seek.py", echo)
    fts_ok = bool(fts_payload and fts_payload.get("results"))
    from seek_locator import resolve_seek_py
    seek_py = resolve_seek_py()
    if not seek_py or not os.path.isfile(seek_py):
        return fts_payload if fts_ok else None
    try:
        mod = _load_seek_module(seek_py)
    except Exception:
        mod = None
    if mod is None:
        return fts_payload if fts_ok else None
    argv = [query, "--json", "--max", str(max(max_n, 1)), "--path", target]
    if exact or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", query.strip()):
        argv.append("--exact")
    if mode == "structural": argv.append("--structural")
    elif mode == "multihop": argv.append("--multihop")
    # 本入口已完成 FTS5 文档索引查询，通知 seek.run_query 跳过二次 FTS5 扫描，
    # 避免对同一目录跑两遍 os.walk + SQLite 查询并把 max_n 留给代码命中。
    run_kwargs: dict[str, Any] = {"time_budget": time_budget}
    if fts_attempted:
        import inspect
        try:
            if "include_doc_index" in inspect.signature(mod.run_query).parameters:
                run_kwargs["include_doc_index"] = False
        except (TypeError, ValueError):
            pass
    try:
        text, rc = mod.run_query(argv, **run_kwargs)
    except Exception:
        return fts_payload if fts_ok else None
    seek_payload: dict[str, Any] | None
    if rc != 0:
        stripped = text.strip()
        if rc == 1 and (not stripped or "未找到匹配" in stripped):
            seek_payload = {"results": [], "total": 0}
        elif rc == 1 and stripped.startswith("local-seek:"):
            if warn: _note_warning(f"  [include-local] {stripped}", echo)
            seek_payload = {"results": [], "total": 0, "_error": stripped}
        else:
            seek_payload = None
    elif not text.strip():
        seek_payload = None
    else:
        seek_payload = json.loads(text)
    if not fts_ok:
        return seek_payload
    if not seek_payload or seek_payload.get("_error"):
        return fts_payload
    return _merge_fts_and_seek(fts_payload, seek_payload, max(max_n, 1))
def _seek_query_subprocess(seek_py: str, query: str, target: str, max_n: int) -> dict[str, Any] | None:
    import subprocess as _sp
    cmd = [sys.executable, seek_py, query, "--json", "--max", str(max(max_n, 1)), "--path", target]
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", query.strip()):
        cmd.append("--exact")
    try:
        r = _sp.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=_LOCAL_SEEK_TIMEOUT_S,
            env={**os.environ, "PYTHONUTF8": "1"},  # 子进程是自家 seek.py，双向显式 UTF-8
        )
    except _sp.TimeoutExpired:
        return None  # 本地命中是增强项：超时即弃，不冒泡（docstring 第 2、3 条）
    except OSError:
        return None  # 解释器/脚本不可执行等环境问题：同样不该拖垮主搜索
    if r.returncode != 0 or not r.stdout.strip(): return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None
def _payload_to_hits(payload: dict[str, Any], max_n: int, cache_key: str) -> list[dict[str, Any]]:
    hits = payload.get("results") or payload.get("files") or []; seek_mode = payload.get("mode", "fast"); hit_score = 0.9 if seek_mode in ("fast", "fts5") else 0.7; out = []
    for h in hits[:max_n]:
        if not isinstance(h, dict): continue
        path = h.get("path") or h.get("file") or ""; line = h.get("line") or h.get("lineno") or 1
        line_str = f":{line}" if str(line).isdigit() and int(line) > 0 else ""
        url = f"file://{path}" + (f"#{line}" if str(line).isdigit() and int(line) > 0 else "")
        title = f"[本机] {path}{line_str}"
        snippet = (h.get("snippet") or h.get("text") or h.get("line_text") or "")[:200]
        out.append({"title": title, "url": url, "snippet": f"[本机文件] {snippet}" if not snippet.startswith("[本机") else snippet, "source": "local_files", "source_type": "local", "channel": "local_filesystem", "is_local": True, "score": hit_score, "kind": "local"})
    if len(_LOCAL_SEEK_CACHE) >= _LOCAL_SEEK_CACHE_MAX: _LOCAL_SEEK_CACHE.clear()
    _LOCAL_SEEK_CACHE[cache_key] = (time.time(), out); return out
