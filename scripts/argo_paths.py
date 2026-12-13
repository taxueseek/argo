#!/usr/bin/env python3
"""argo_paths.py — argo 本地状态目录的唯一来源。"""
from __future__ import annotations
import contextlib, json, os, sys, time
from pathlib import Path
from typing import Any, Iterable, Mapping
from cli_io import dumps, dumps_pretty
ENV_STATE_DIR = "ARGO_STATE_DIR"
ENV_XDG_CACHE = "XDG_CACHE_HOME"
ENV_LOCALAPPDATA = "LOCALAPPDATA"
ENV_RESEARCH_DIR = "ARGO_RESEARCH_ROOT"
_LEGACY_ROOT = "~/.cache/unified-search"
_FALLBACK_ROOT = _LEGACY_ROOT
_APP_DIRNAME = "unified-search"
def _platform_cache_root(env: Mapping[str, str] | None = None, platform: str | None = None) -> Path | None:
    env = os.environ if env is None else env; platform = sys.platform if platform is None else platform
    if platform.startswith("win"): base = str(env.get(ENV_LOCALAPPDATA) or "").strip()
    else:
        base = str(env.get(ENV_XDG_CACHE) or "").strip()
    return Path(os.path.expanduser(base)) if base else None
def platform_cache_default() -> Path:
    """平台惯例的默认状态目录（不含覆盖与配置影响）。"""
    root = _platform_cache_root()
    if root is not None: return root / _APP_DIRNAME
    return Path(os.path.expanduser(_LEGACY_ROOT))
def state_root() -> Path:
    """返回 argo 本地状态根目录（已 expanduser，不保证存在）。"""
    override = os.environ.get(ENV_STATE_DIR, "").strip()
    if override: return Path(os.path.expanduser(override))
    db_path = _config_db_path()
    if db_path:
        expanded = os.path.expanduser(db_path); parent = os.path.dirname(expanded)
        if parent: return Path(parent)
    legacy = Path(os.path.expanduser(_LEGACY_ROOT))
    try:
        if legacy.is_dir(): return legacy
    except OSError:
        pass
    return platform_cache_default()
def research_root() -> Path:
    """研究结论归档的**独立**根目录，与缓存分开（缓存可清，结论不可丢）。"""
    override = os.environ.get(ENV_RESEARCH_DIR, "").strip()
    if override: return Path(os.path.expanduser(override))
    env = os.environ; platform = sys.platform
    if platform == "darwin": base = Path.home() / "Documents"
    elif platform.startswith("win"): base = Path(os.path.expanduser(str(env.get("USERPROFILE") or "~"))) / "Documents"
    else:
        xdg_docs = str(env.get("XDG_DOCUMENTS_DIR") or "").strip(); base = Path(os.path.expanduser(xdg_docs)) if xdg_docs else Path.home() / "Documents"
    return base / "argo-research"
def resolved_paths() -> dict[str, str]:
    """诊断用：把关键路径的**实际来源**摊开（`python3 scripts/argo_paths.py`）。"""
    out: dict[str, str] = {}
    override = os.environ.get(ENV_STATE_DIR, "").strip()
    if override: out["state_source"] = f"{ENV_STATE_DIR}={override}"
    elif _config_db_path(): out["state_source"] = "config.yaml cache.db_path"
    elif Path(os.path.expanduser(_LEGACY_ROOT)).is_dir(): out["state_source"] = "历史默认目录（已存在，未迁移）"
    else:
        out["state_source"] = "平台惯例默认"
    out["state_root"] = str(state_root()); out["research_root"] = str(research_root()); out["platform_cache_default"] = str(platform_cache_default()); out["legacy_root"] = str(Path(os.path.expanduser(_LEGACY_ROOT)))
    try:
        import engine_env
        env_paths = [str(p) for p in engine_env._envfile_paths()]; out["env_files"] = os.pathsep.join(env_paths); out["env_file_in_use"] = next((p for p in env_paths if Path(p).is_file()), "(均不存在)")
    except Exception as e:      # engine_env 不可用不该让诊断本身失败
        out["env_files"] = f"(不可用：{e})"
    return out
def migrate_legacy_state(*, yes: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """把历史目录里的状态搬到**平台惯例目录**（可选命令，默认只报告不执行）。"""
    legacy = Path(os.path.expanduser(_LEGACY_ROOT)); target = platform_cache_default()
    result: dict[str, Any] = {"legacy_root": str(legacy), "target": str(target), "moved": [], "errors": [], "status": "", "dry_run": bool(dry_run)}
    if os.environ.get(ENV_STATE_DIR, "").strip(): result["status"] = f"跳过：{ENV_STATE_DIR} 已显式指定状态目录（那是权威，不改）"; return result
    if _config_db_path(): result["status"] = "跳过：config.yaml 的 cache.db_path 已指定位置（那是权威，不改）"; return result
    if legacy == target: result["status"] = "无需迁移：历史目录就是平台惯例目录（POSIX 默认情形）"; return result
    if not legacy.is_dir(): result["status"] = "无需迁移：历史目录不存在（新安装直接走平台惯例）"; return result
    entries = sorted(p for p in legacy.iterdir() if p.name != "MIGRATED_TO.txt")
    if not entries: result["status"] = "无需迁移：历史目录是空的"; return result
    target_occupied = target.is_dir() and any(target.iterdir())
    if target_occupied: result["status"] = f"拒绝：目标目录已有内容 {target}（不覆盖现有状态）"; return result
    if dry_run: result["status"] = "预演：以下内容将被移动（未执行）"; result["moved"] = [p.name for p in entries]; return result
    if not yes: result["status"] = "拒绝：需显式加 --yes（该命令会移动用户数据；--dry-run 可先看内容）"; return result
    import shutil as _shutil
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        result["status"] = f"失败：无法创建目标目录 {target}（{e}）"; return result
    for p in entries:
        try:
            _shutil.move(str(p), str(target / p.name))   # 跨设备时自动退化复制+删除
            result["moved"].append(p.name)
        except (OSError, _shutil.Error) as e:
            result["errors"].append(f"{p.name}: {e}")
    try:
        legacy.rmdir()          # 仅在空了之后成功——留着会让惯例不生效
        result["legacy_removed"] = True
    except OSError:
        result["legacy_removed"] = False
        try:
            (legacy / "MIGRATED_TO.txt").write_text(f"argos 状态已迁移到：{target}\n本目录剩余内容不属于 argo 或无法移动；" f"可自行清理，或用 {ENV_STATE_DIR} 显式指定状态目录。\n", encoding="utf-8")
        except OSError:
            pass
    if result["errors"]: result["status"] = f"部分完成：{len(result['moved'])} 项已移动，{len(result['errors'])} 项失败"
    else:
        result["status"] = (f"完成：{len(result['moved'])} 项已移动到 {target}" + ("" if result.get("legacy_removed") else "（历史目录未清空，见其中的 MIGRATED_TO.txt）"))
    return result
def _lock_impl_name() -> str:
    try:
        import fcntl
        if hasattr(fcntl, "flock"): return "flock（POSIX）"
    except ImportError:
        pass
    try:
        import msvcrt
        if hasattr(msvcrt, "locking"): return "msvcrt（Windows）"
    except ImportError:
        pass
    return "无（fail-open：不阻断主路径，但多进程状态下会有丢更新）"
def _check_lock_roundtrip(hold_s: float) -> tuple[str, str]:
    import subprocess
    import tempfile as _tempfile
    lock_path = state_path(".lock-check")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True); lock_path.touch()
    except OSError as e:
        return "warn", (f"锁文件无法创建（{lock_path.parent} 不可写：{e}）——" f"按设计 fail-open，先解决状态目录可写性再看这项")
    child = _tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8")
    child.write("import sys, time\n" f"sys.path.insert(0, {str(Path(__file__).parent)!r})\n" "from pathlib import Path\n" "import argo_paths\n" f"with argo_paths.file_lock(Path({str(lock_path)!r}), timeout=5.0):\n" "    print('LOCKED', flush=True)\n" f"    time.sleep({hold_s!r})\n")
    child.close(); proc = None
    try:
        proc = subprocess.Popen([sys.executable, child.name], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace"); line = proc.stdout.readline().strip() if proc.stdout else ""
        if line != "LOCKED":
            err = (proc.stderr.read() if proc.stderr else "").strip()[:200]
            return "fail", f"子进程没能持锁（stdout={line!r} stderr={err!r}）"
        t0 = time.monotonic()
        with file_lock(lock_path, timeout=3.0): waited = (time.monotonic() - t0) * 1000
        if waited < 100: return "fail", f"第二个持有者没被挡住（{waited:.0f} ms 就拿到锁）"
        return "pass", f"互斥生效：第二个持有者等待 {waited:.0f} ms"
    finally:
        if proc is not None:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        for p in (child.name, str(lock_path), str(lock_path.parent / f".{lock_path.name}.lock")):
            try:
                os.unlink(p)
            except OSError:
                pass
def run_checks(lock_hold_s: float = 0.15) -> list[dict[str, Any]]:
    """在**当前机器**上实测一遍路径解析与关键能力（`argo paths --check`）。"""
    checks: list[dict[str, Any]] = []
    def add(name: str, status: str, detail: str) -> None: checks.append({"check": name, "status": status, "detail": detail})
    info = resolved_paths(); add("平台", "info", f"{sys.platform} | 状态目录来源：{info['state_source']} | 锁实现：{_lock_impl_name()}"); root = state_root(); add("状态目录解析", "pass", f"{root}（来源：{info['state_source']}）")
    if (str(root) == info["legacy_root"] and str(root) != info["platform_cache_default"]): add("惯例提示", "warn", f"当前用历史目录，平台惯例目录是 {info['platform_cache_default']}；" f"想切换先 `argo paths --migrate --dry-run` 看内容")
    probe = root / ".write-check"
    try:
        root.mkdir(parents=True, exist_ok=True); probe.write_text("ok", encoding="utf-8"); probe.unlink(); add("状态目录可写", "pass", str(root))
    except OSError as e:
        add("状态目录可写", "fail", f"{root} 不可写：{e}（可设 ARGO_STATE_DIR 指向可写目录）")
    env_files = [p for p in info["env_files"].split(os.pathsep) if p]
    if any(Path(p).is_file() for p in env_files):
        try:
            import engine_env
            keys = engine_env._envfile_load(); add("密钥文件", "pass", f"在读 {info['env_file_in_use']}（{len(keys)} 个键；值不回显）")
        except Exception as e:
            add("密钥文件", "fail", f"{info['env_file_in_use']} 解析失败：{e}")
    else:
        add("密钥文件", "warn", f"候选均不存在：{'、'.join(env_files)}（未配置密钥时属正常）")
    try:
        from config import load_config
        cfg = load_config(); n = len([k for k, v in (cfg.get("engines") or {}).items() if isinstance(v, dict)]); add("配置加载", "pass", f"engines={n}")
    except Exception as e:
        add("配置加载", "fail", f"load_config 失败：{e}")
    try:
        from importlib.machinery import SourceFileLoader
        import importlib.util as _ilu
        bin_path = Path(__file__).parent.parent / "bin" / "argo"; spec = _ilu.spec_from_file_location("argo_bin_check", bin_path, loader=SourceFileLoader("argo_bin_check", str(bin_path))); mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if mod._self_capable(): add("解释器", "pass", f"当前解释器就地执行（{sys.executable}）")
        else:
            picked = mod._pick_python(); add("解释器", "pass" if picked else "fail", f"探测结果：{picked or '未找到可用解释器'}")
    except Exception as e:
        add("解释器", "warn", f"未能检查（{e}）")
    try:
        status, detail = _check_lock_roundtrip(lock_hold_s); add("跨进程锁", status, detail)
    except Exception as e:
        add("跨进程锁", "fail", f"自检异常：{e}")
    return checks
def _cli() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="argo 路径诊断：状态目录与密钥文件到底解析到了哪里"); parser.add_argument("--json", action="store_true", help="机器可读输出")
    parser.add_argument("--check", action="store_true", help="实测本机解析与能力（目录可写性 / 跨进程锁 / 配置 / 解释器）"); parser.add_argument("--migrate", action="store_true", help="把历史状态目录搬到平台惯例目录（默认只报告）")
    parser.add_argument("--yes", action="store_true", help="配合 --migrate：确认执行（该命令会移动数据）"); parser.add_argument("--dry-run", action="store_true", help="配合 --migrate：只列出将移动的内容"); args = parser.parse_args()
    if args.check:
        checks = run_checks()
        if args.json: print(dumps(checks))
        else:
            marks = {"pass": "通过", "fail": "失败", "warn": "注意", "info": "信息"}
            print(f"argo 路径自检（{sys.platform}）")
            for c in checks: print(f"  [{marks.get(c['status'], c['status'])}] {c['check']}：{c['detail']}")
        return 0 if all(c["status"] != "fail" for c in checks) else 1
    if args.migrate:
        result = migrate_legacy_state(yes=args.yes, dry_run=args.dry_run)
        if args.json: print(dumps(result))
        else:
            print(f"状态：{result['status']}")
            for name in result["moved"]: print(f"  移动 {name} → {result['target']}")
            for err in result["errors"]: print(f"  失败 {err}")
            if not args.dry_run and result["moved"]: print(f"此后 state_root 解析为：{state_root()}")
        return 0 if not result["errors"] else 1
    info = resolved_paths()
    if args.json: print(dumps(info))
    else:
        for k, v in info.items(): print(f"{k:22} {v}")
    return 0
def _config_db_path() -> str | None:
    try:
        from config import peek_cache_db_path
        return peek_cache_db_path()
    except Exception:
        return None
def state_path(*parts: str) -> Path:
    """返回状态根目录下的路径（不自动创建目录）。"""
    return state_root().joinpath(*parts)
def ensure_state_dir(*parts: str) -> Path:
    """返回状态根目录下的子目录，并确保其存在。"""
    d = state_path(*parts)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d
def legacy_root() -> Path:
    """历史默认目录（仅用于迁移/兼容判断，新代码请用 state_root）。"""
    return Path(os.path.expanduser(_LEGACY_ROOT))
@contextlib.contextmanager
def file_lock(path: Path, *, timeout: float = 10.0):
    """跨进程排他锁（阻塞获取；超时按 fail-open 放行，见下方「fail-open」段）。"""
    lock_path = path.parent / f".{path.name}.lock"
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        yield
        return
    fd = None
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield
        return
    try:
        import fcntl  # POSIX
    except ImportError:
        fcntl = None
    lock_impl = _make_lock_impl(fcntl)
    if lock_impl is None:
        try:
            yield
        finally:
            os.close(fd)
        return
    acquire, release = lock_impl; deadline = time.monotonic() + timeout; acquired = False
    while True:
        try:
            acquire(fd); acquired = True; break
        except OSError:
            if time.monotonic() >= deadline:
                import logging
                logging.getLogger("argo.file_lock").warning("file_lock(%s) timed out after %.1fs; proceeding without lock " "(fail-open by design; read-modify-write races possible)", path, timeout); break
            time.sleep(0.002)
    try:
        yield
    finally:
        if acquired:
            try:
                release(fd)
            except OSError:
                pass
        os.close(fd)
def _make_lock_impl(fcntl: Any):
    if fcntl is not None and hasattr(fcntl, "flock"):
        def _acq(fd: int) -> None: fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        def _rel(fd: int) -> None: fcntl.flock(fd, fcntl.LOCK_UN)
        return _acq, _rel
    try:
        import msvcrt  # Windows
    except ImportError:
        return None
    def _acq_win(fd: int) -> None:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")      # 让锁区间非空
        os.lseek(fd, 0, os.SEEK_SET); msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    def _rel_win(fd: int) -> None: os.lseek(fd, 0, os.SEEK_SET); msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    return _acq_win, _rel_win
def _replace_with_retry(src: str | Path, dst: str | Path, *, retries: int = 3, delay_s: float = 0.05) -> None:
    """跨平台原子替换：Windows 上目标被读者句柄占用时 os.replace 会抛
    PermissionError（WinError 5，见 #64/#67），短暂重试等句柄释放；
    耗尽后原样抛出，不吞错。POSIX 首次必成，无额外成本。"""
    for attempt in range(retries):
        try:
            os.replace(src, dst); return
        except PermissionError:
            if attempt == retries - 1: raise
            time.sleep(delay_s * (attempt + 1))
def atomic_write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    """原子写文本文件的唯一来源（任意内容，非仅 JSON）。"""
    import tempfile  # 延迟导入：tempfile→shutil→random 子树实测 ~6ms，
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True); fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(text)
        if mode is not None: os.chmod(tmp_name, mode)
        _replace_with_retry(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
def atomic_write_json(path: Path, payload: Any, *, indent: int | None = 2) -> None:
    """原子写 JSON 状态的唯一来源。"""
    content = dumps_pretty(payload) if indent else dumps(payload); atomic_write_text(path, content)
WAL_SIZE_LIMIT_BYTES = 1024 * 1024
WAL_AUTOCHECKPOINT_PAGES = 256
def apply_state_pragmas(conn: Any) -> None:
    """argo 状态库连接的统一设置：WAL + 回缩上限 + 检查点阈值。"""
    conn.execute("PRAGMA journal_mode=WAL"); conn.execute(f"PRAGMA journal_size_limit={WAL_SIZE_LIMIT_BYTES}"); conn.execute(f"PRAGMA wal_autocheckpoint={WAL_AUTOCHECKPOINT_PAGES}")
def isolate_state_dir(tag: str = "argo-dev") -> Path:
    """把状态目录重定向到独立临时目录，并返回该目录。"""
    import tempfile  # 延迟导入（同 atomic_write_text）：隔离状态目录才需要
    d = Path(tempfile.mkdtemp(prefix=f"{tag}-state-")); os.environ[ENV_STATE_DIR] = str(d); return d
def db_path() -> Path:
    """主缓存库路径。"""
    if os.environ.get(ENV_STATE_DIR, "").strip(): return state_path("cache.db")
    raw = _config_db_path()
    if raw: return Path(os.path.expanduser(raw))
    return state_path("cache.db")
if __name__ == "__main__": raise SystemExit(_cli())
