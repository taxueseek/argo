#!/usr/bin/env python3
"""seek_locator.py — local-seek 子技能的「安装感知」定位（唯一来源，不写死主机路径）。"""
from __future__ import annotations
import os
from typing import Iterator
ARGO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_BUNDLED = os.path.join(ARGO_ROOT, "sub-skills", "local-seek", "scripts", "seek.py")
def _candidates() -> Iterator[str]:
    override = (os.environ.get("ARGO_LOCAL_SEEK_PATH") or "").strip()
    if override: yield os.path.realpath(os.path.expanduser(override))
    roots = (os.environ.get("ARGO_LOCAL_SEEK_ROOTS") or "").strip()
    if roots:
        for root in roots.split(os.pathsep):
            root = root.strip()
            if not root: continue
            base = os.path.realpath(os.path.expanduser(root)); candidate = os.path.join(base, "local-seek", "scripts", "seek.py")
            if os.path.isfile(candidate): yield candidate
    yield _BUNDLED
def resolve_seek_py() -> str:
    """返回 local-seek/scripts/seek.py 的绝对路径（命中即返回，未命中返回打包位置）。"""
    for cand in _candidates():
        if cand and os.path.isfile(cand): return cand
    return _BUNDLED
if __name__ == "__main__":  # pragma: no cover
    import sys
    print(resolve_seek_py())
