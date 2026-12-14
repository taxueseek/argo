#!/usr/bin/env python3
"""seek.py → argo CLI 桥接适配器（跨平台兼容与来源隔离）。"""
from __future__ import annotations
import json, os, subprocess, sys
from pathlib import Path
_FALLBACK_SEEK = Path(__file__).resolve().parent.parent / "sub-skills" / "local-seek" / "scripts" / "seek.py"
def _resolve_seek() -> Path:
    try:
        from seek_locator import resolve_seek_py
        found = resolve_seek_py()
        if found: return Path(found)
    except ImportError:
        pass
    return _FALLBACK_SEEK
def _run_seek_inprocess(seek_py: Path | str, argv: list[str], budget_s: float = 8.0) -> dict | None:
    try:
        from local_seek import _load_seek_module
        mod = _load_seek_module(str(seek_py))
        if mod is None: return None
        text, rc = mod.run_query([*argv, "--json"], time_budget=budget_s)
        if rc == 0 and text: return json.loads(text)
    except Exception:
        return None
    return None
def _run_seek_subprocess(seek_py: Path, argv: list[str], timeout_s: float = 15.0) -> dict | None:
    try:
        proc = subprocess.run([sys.executable, str(seek_py), *argv, "--json"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout_s, encoding="utf-8", errors="replace")
        if proc.returncode == 0 and proc.stdout: return json.loads(proc.stdout)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None
    return None
def _run_seek(argv: list[str]) -> dict:
    seek_py = _resolve_seek(); prefer_subproc = os.environ.get("ARGO_SEEK_SUBPROCESS", "").strip().lower() in ("1", "true", "yes", "on")
    order = ((_run_seek_subprocess, _run_seek_inprocess) if prefer_subproc else (_run_seek_inprocess, _run_seek_subprocess))
    for runner in order:
        data = runner(seek_py, argv)
        if isinstance(data, dict): return data
    return {}
def main() -> int:
    argv = [a for a in sys.argv[1:] if a != "--json"]
    data = _run_seek(argv); base = data.get("path") or "."
    out: list[dict] = []
    base_path = Path(base).resolve()
    for r in data.get("results", []):
        if not isinstance(r, dict): continue
        p = str(r.get("path") or ""); line = r.get("line")
        snippet = str(r.get("snippet") or "")[:300]
        title_loc = f"{p}:{line}" if line else p
        row: dict = {"title": f"[本机] {title_loc}", "snippet": f"[本机文件] {snippet}" if not snippet.startswith("[本机") else snippet, "source_type": "local", "channel": "local_filesystem", "is_local": True, "engine": "local_seek"}
        if p:
            try:
                abs_p = (base_path / p).resolve(); row["url"] = abs_p.as_uri()
            except (ValueError, OSError):
                norm_p = p.replace("\\", "/")
                row["url"] = f"file:///{norm_p.lstrip('/')}"
        if r.get("mtime"): row["published_at"] = str(r["mtime"])
        out.append(row)
    print(json.dumps({"results": out}, ensure_ascii=False))
    return 0
if __name__ == "__main__": raise SystemExit(main())
