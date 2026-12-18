#!/usr/bin/env python3
"""ego-search 浏览器通道并发槽位、同站节奏锁与站点级终态冷却期。"""
from __future__ import annotations
import hashlib, json, os, sys, threading, time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Iterator
SITE_SLOTS, BROWSER_SLOTS, DEFAULT_QUEUE_WAIT, DEFAULT_SITE_INTERVAL, DEFAULT_COOLDOWN_SECONDS, _POLL_SECONDS = 2, 4, 120.0, 8.0, 3600, 0.15
def state_root() -> Path:
    # 环境变量双读：ARGO_SEARCH_STATE_DIR（新）> EGO_SEARCH_STATE_DIR（旧回退）；目录名亦双跟随，
    # 新目录 argo-search 为准，旧目录 ego-search 仅在新目录不存在且旧目录有数据时才用（阶段三统一迁移）
    _new = os.environ.get("ARGO_SEARCH_STATE_DIR", "").strip() or os.environ.get("EGO_SEARCH_STATE_DIR", "").strip()
    if _new: return Path(_new).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "state"
    new_dir, old_dir = base / "argo-search", base / "ego-search"
    return new_dir if (new_dir.exists() or not old_dir.exists()) else old_dir
def default_site_interval() -> float:
    raw = os.environ.get("ARGO_SEARCH_SITE_INTERVAL", "").strip() or os.environ.get("EGO_SEARCH_SITE_INTERVAL", "").strip()
    try: return max(0.0, float(raw)) if raw else DEFAULT_SITE_INTERVAL
    except ValueError: return DEFAULT_SITE_INTERVAL
def normalize_site(site: str | None) -> str:
    if not site: return "default"
    s = site.strip().lower().removeprefix("site:").removeprefix("https://").removeprefix("http://")
    return s.split("/", 1)[0].split(":", 1)[0].strip(".").removeprefix("www.") or "default"
class SlotBusyError(RuntimeError): """槽位排队超时。"""
@contextmanager
def _try_file_lock(name: str, *, root: Path | None = None) -> Iterator[None]:
    lock_dir = (root or state_root()) / "locks"; lock_dir.mkdir(parents=True, exist_ok=True)
    with (lock_dir / f"{hashlib.sha256(name.encode()).hexdigest()[:24]}.lock").open("a+b") as h:
        if h.tell() == 0: h.write(b"0"); h.flush()
        h.seek(0)
        try:
            if sys.platform == "win32": import msvcrt; msvcrt.locking(h.fileno(), msvcrt.LK_NBLCK, 1)
            else: import fcntl; fcntl.flock(h.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc: raise SlotBusyError(f"slot busy: {name}") from exc
        try: yield
        finally:
            try:
                if sys.platform == "win32": import msvcrt; h.seek(0); msvcrt.locking(h.fileno(), msvcrt.LK_UNLCK, 1)
                else: import fcntl; fcntl.flock(h.fileno(), fcntl.LOCK_UN)
            except OSError: pass
def _acquire_any(names: list[str], *, wait: float, root: Path | None = None, poll: float = _POLL_SECONDS) -> ExitStack:
    deadline = time.monotonic() + max(0.0, wait)
    while True:
        for name in names:
            stack = ExitStack()
            try: stack.enter_context(_try_file_lock(name, root=root)); return stack
            except SlotBusyError: stack.close()
        if time.monotonic() >= deadline: raise SlotBusyError(f"waited >{wait:.1f}s for slots {names[0]}..")
        time.sleep(min(poll, max(0.01, deadline - time.monotonic())))
@contextmanager
def browser_slot(site: str, *, wait: float = DEFAULT_QUEUE_WAIT, site_slots: int = SITE_SLOTS, browser_slots: int = BROWSER_SLOTS, root: Path | None = None) -> Iterator[dict[str, Any]]:
    norm, started = normalize_site(site), time.monotonic()
    with ExitStack() as stack:
        stack.enter_context(_acquire_any([f"site:{norm}:{i}" for i in range(max(1, site_slots))], wait=wait, root=root))
        stack.enter_context(_acquire_any([f"browser:slot:{i}" for i in range(max(1, browser_slots))], wait=max(0.0, wait - (time.monotonic() - started)), root=root))
        yield {"site": norm, "wait_ms": int((time.monotonic() - started) * 1000)}
def _pacing_path(root: Path | None = None) -> Path: return (root or state_root()) / "pacing_state.json"
def _load_json(path: Path) -> dict[str, Any]:
    try: return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError): return {}
def _scripts_path() -> Path | None:
    return next((p / "scripts" for p in Path(__file__).resolve().parents if (p / "scripts" / "argo_paths.py").is_file()), None)
def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    if (sd := _scripts_path()) and (str(sd) not in sys.path and sys.path.insert(0, str(sd)) or True):
        try: from argo_paths import atomic_write_json; atomic_write_json(path, data); return
        except ImportError: pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(3):
        try: os.replace(tmp, path); return
        except PermissionError:
            if attempt == 2: raise
            time.sleep(0.05 * (attempt + 1))
def pace_site(site: str, *, min_interval: float | None = None, root: Path | None = None) -> float:
    interval = default_site_interval() if min_interval is None else max(0.0, float(min_interval))
    if interval <= 0: return 0.0
    norm, path = normalize_site(site), _pacing_path(root)
    with _acquire_any(["pacing:state"], wait=DEFAULT_QUEUE_WAIT, root=root):
        data = _load_json(path); starts = data.setdefault("request_starts", {}); last = starts.get(norm); waited = 0.0
        if isinstance(last, (int, float)) and (gap := interval - max(0.0, time.time() - float(last))) > 0: time.sleep(gap); waited = gap
        starts[norm] = time.time(); _atomic_write_json(path, data); return waited
def check_cooldown(site: str, *, root: Path | None = None) -> dict[str, Any] | None:
    norm = normalize_site(site)
    with _acquire_any(["pacing:state"], wait=15.0, root=root): entry = (_load_json(_pacing_path(root)).get("cooldowns") or {}).get(norm)
    if not isinstance(entry, dict) or (remain := int(float(entry.get("until") or 0) - time.time())) <= 0: return None
    return {"site": norm, "reason": str(entry.get("reason") or "cooldown"), "retry_after_seconds": max(1, remain), "login_url": entry.get("login_url") or ""}
def record_cooldown(site: str, reason: str, *, seconds: int = DEFAULT_COOLDOWN_SECONDS, login_url: str = "", root: Path | None = None) -> dict[str, Any]:
    norm, path, now = normalize_site(site), _pacing_path(root), time.time()
    entry = {"reason": reason, "at": now, "until": now + max(1, int(seconds)), "login_url": login_url}
    with _acquire_any(["pacing:state"], wait=15.0, root=root):
        data = _load_json(path); data.setdefault("cooldowns", {})[norm] = entry; _atomic_write_json(path, data)
    return {"site": norm, **entry}
def clear_cooldown(site: str | None = None, *, root: Path | None = None) -> list[str]:
    path = _pacing_path(root)
    with _acquire_any(["pacing:state"], wait=15.0, root=root):
        data = _load_json(path); cds = data.get("cooldowns") or {}
        if site is None: cleared, data["cooldowns"] = sorted(cds), {}
        else: norm = normalize_site(site); cleared = [norm] if cds.pop(norm, None) is not None else []; data["cooldowns"] = cds
        _atomic_write_json(path, data)
    return cleared
def active_cooldowns(*, root: Path | None = None) -> dict[str, dict[str, Any]]:
    with _acquire_any(["pacing:state"], wait=15.0, root=root): cds = _load_json(_pacing_path(root)).get("cooldowns") or {}
    now = time.time()
    return {s: {"reason": e.get("reason") or "cooldown", "retry_after_seconds": r} for s, e in cds.items() if isinstance(e, dict) and (r := int(float(e.get("until") or 0) - now)) > 0}
