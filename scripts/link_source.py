#!/usr/bin/env python3
"""link_source.py — 把「消费者入口」指回本仓库来源（符号链接，不复制）。"""
from __future__ import annotations
import argparse, os, shutil, subprocess, sys
from pathlib import Path
SOURCE = Path(__file__).resolve().parent.parent
LOCAL_INSTALLS = SOURCE / "installs.local.yaml"
def _load_local_targets() -> list[Path]:
    if not LOCAL_INSTALLS.exists(): return []
    try:
        from yaml_load import load as _yaml_load
        data = _yaml_load(LOCAL_INSTALLS) or {}
    except ImportError:
        print("[warn] 需要 PyYAML 才能读 installs.local.yaml", file=sys.stderr); return []
    raw = data.get("link_targets") or data.get("targets") or []
    if not isinstance(raw, list): return []
    out: list[Path] = []
    for item in raw:
        if not item: continue
        p = Path(str(item)).expanduser(); out.append(_normalize_target(SOURCE / p if not p.is_absolute() else p))
    return out
def _load_local_sub_links() -> list[tuple[Path, Path]]:
    if not LOCAL_INSTALLS.exists(): return []
    try:
        from yaml_load import load as _yaml_load
        data = _yaml_load(LOCAL_INSTALLS) or {}
    except ImportError:
        return []
    raw = data.get("sub_links") or {}
    if not isinstance(raw, dict): return []
    root = SOURCE.resolve()
    out: list[tuple[Path, Path]] = []
    for dst, rel_src in raw.items():
        if not dst or not rel_src: continue
        rel_path = Path(str(rel_src))
        if rel_path.is_absolute():
            print(f"[warn] sub_links 源路径必须相对仓库根，已跳过: {rel_src}", file=sys.stderr)
            continue
        src = (root / rel_path).resolve()
        try:
            src.relative_to(root)
        except ValueError:
            print(f"[warn] sub_links 源路径越界出仓库根，已跳过: {rel_src}", file=sys.stderr)
            continue
        out.append((_normalize_target(Path(str(dst))), src))
    return out
def _normalize_target(p: Path) -> Path:
    p = Path(p).expanduser()
    if not p.is_absolute(): p = Path.cwd() / p
    return Path(os.path.normpath(str(p)))
def _hops_to_source(target: Path, source: Path | None = None) -> int:
    src = (source or SOURCE).resolve(); cur = target
    for hops in range(8):
        try:
            resolved = cur.resolve()
        except (OSError, RuntimeError):
            return -1
        if resolved != src: return -1
        if not cur.is_symlink(): return hops
        try:
            raw = os.readlink(cur)
        except OSError:
            return -1
        nxt = Path(raw)
        if not nxt.is_absolute(): nxt = cur.parent / nxt
        cur = Path(os.path.normpath(str(nxt)))
    return -1
def _env_targets() -> list[Path]:
    raw = os.environ.get("ARGO_LINK_TARGETS", "").strip()
    if not raw: return []
    return [_normalize_target(p) for p in raw.split(os.pathsep) if p.strip()]
def resolve_targets(cli: list[Path] | None) -> list[Path]:
    """无默认路径：没有 CLI / env / local 文件则空列表。"""
    seen: set[str] = set()
    ordered: list[Path] = []
    for group in (cli or [], _env_targets(), _load_local_targets()):
        for p in group:
            key = _normalize_target(p)
            if str(key) in seen: continue
            seen.add(str(key)); ordered.append(key)
    return ordered
_ARGO_MARKERS = ("scripts/search.py", "SKILL.md")
def _looks_like_argo_copy(path: Path) -> bool:
    if not path.is_dir(): return False
    return any((path / marker).exists() for marker in _ARGO_MARKERS)
def link_one(target: Path, *, dry_run: bool, force: bool, source: Path | None = None) -> int:
    """将 target 设为指向 source（默认 SOURCE）的 symlink（间接链接会被重建为直连）。"""
    src = (source or SOURCE).resolve()
    if not src.is_dir():
        print(f"[fail] 来源目录不存在: {src}", file=sys.stderr)
        return 1
    depth = _hops_to_source(target, src)
    if depth == 0:
        print(f"[skip] 目标就是真源本体: {target}")
        return 0
    if depth == 1:
        print(f"[ok]   已指向真源: {target} -> {src}")
        return 0
    if depth > 1:
        if dry_run:
            print(f"[dry]  将把 {depth} 跳间接链接重建为直连: {target}")
            return 0
        tmp = target.with_name(target.name + ".relink-tmp")
        try:
            if tmp.is_symlink() or tmp.exists(): tmp.unlink()
            os.symlink(src, tmp, target_is_directory=True); os.replace(tmp, target)
        except OSError as e:
            try:
                if tmp.is_symlink() or tmp.exists(): tmp.unlink()
            except OSError:
                pass
            print(f"[fail] 重建直连失败: {target} ({e})", file=sys.stderr)
            return 1
        print(f"[relink] {target} -> {src}（原为 {depth} 跳间接链接，已重建为直连）"); return 0
    if target.exists() or target.is_symlink():
        if not force:
            print(f"[fail] 目标已存在且不是指向真源的链接: {target}\n" f"       若确认可替换，加 --force（会先移走/删除该路径）", file=sys.stderr)
            return 1
        if target.is_dir() and not _looks_like_argo_copy(target):
            print(f"[fail] 目录不像 argo 真源/旧副本，拒绝 --force 迁走: {target}\n" f"       若确要替换，先手动备份该目录，或删掉后再执行。", file=sys.stderr)
            return 1
        if dry_run: print(f"[dry]  将替换已有路径: {target}")
        else:
            if target.is_symlink() or target.is_file(): target.unlink()
            elif target.is_dir():
                bak = target.with_name(target.name + ".bak-before-link")
                if bak.exists(): shutil.rmtree(bak) if bak.is_dir() and not bak.is_symlink() else bak.unlink(missing_ok=True)
                target.rename(bak); print(f"[bak]  旧副本已移至 {bak}")
            else:
                target.unlink(missing_ok=True)
    parent = target.parent
    if dry_run: print(f"[dry]  ln -sfn {src} {target}"); return 0
    parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(src, target, target_is_directory=True)
    except OSError:
        if os.name == "nt":
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(target), str(src)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            try:
                linked = target.resolve() == src
            except OSError:
                linked = False
            if r.returncode == 0 and linked: print(f"[link] {target} -> {src} (junction)"); return 0
        print(f"[fail] 创建链接失败: {target} -> {src}", file=sys.stderr)
        return 1
    print(f"[link] {target} -> {src}"); return 0
def check_targets(targets: list[Path], sub_links: list[tuple[Path, Path]] | None = None) -> int:
    bad = 0
    print(f"真源: {SOURCE.resolve()}")
    if not targets and not sub_links: print("[fail] 无校验目标（请 --to / ARGO_LINK_TARGETS / installs.local.yaml）"); return 1
    pairs = [(t, SOURCE.resolve()) for t in targets] + list(sub_links or [])
    for t, src in pairs:
        depth = _hops_to_source(t, src)
        if depth == 0: print(f"[ok]   {t} 即真源本体")
        elif depth == 1: print(f"[ok]   {t} -> {src}")
        elif depth > 1: print(f"[warn] {t} 经 {depth} 跳间接指向真源（非直连）；" f"去掉 --check 重跑即可重建为直连"); bad += 1
        else:
            print(f"[miss] {t} 未指向真源（exists={t.exists()} symlink={t.is_symlink()}）"); bad += 1
    return 1 if bad else 0
def maybe_sync_backends() -> int:
    script = SOURCE / "scripts" / "sync_backends.py"
    if not script.exists(): return 0
    r = subprocess.run([sys.executable, str(script)], cwd=str(SOURCE), timeout=60)
    if r.returncode != 0: return r.returncode
    return subprocess.run([sys.executable, str(script), "--check"], cwd=str(SOURCE), timeout=60).returncode
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="将消费者入口 symlink 到 argo 真源（无内置默认路径）"); p.add_argument("--to", action="append", type=Path, default=None, help="链接目标路径（可重复）。无内置默认值。")
    p.add_argument("--check", action="store_true", help="只校验目标是否指向真源"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--force", action="store_true", help="目标已存在时替换：symlink/file 删除；目录改名为 *.bak-before-link")
    p.add_argument("--with-backends", action="store_true", help="链接前先跑 sync_backends.py 派生 backends"); args = p.parse_args(argv); targets = resolve_targets(args.to); sub_links = _load_local_sub_links() if args.to is None else []
    if not targets and not sub_links:
        print("未指定任何链接目标。\n" "  方式 1: python3 scripts/link_source.py --to <path> [--to <path2>]\n" "  方式 2: export ARGO_LINK_TARGETS='path1:path2'\n" f"  方式 3: 在真源写 {LOCAL_INSTALLS.name}（见 installs.local.yaml.example）\n" "代码内不固化任何主机 skill/MCP 路径。", file=sys.stderr)
        return 1
    if args.check: return check_targets(targets, sub_links)
    if args.with_backends:
        print(f"== sync_backends @ {SOURCE} =="); rc = maybe_sync_backends()
        if rc != 0: return rc
    code = 0
    for t in targets: code = link_one(t, dry_run=args.dry_run, force=args.force) or code
    for t, src in sub_links: code = link_one(t, dry_run=args.dry_run, force=args.force, source=src) or code
    if args.dry_run: return code
    return check_targets(targets, sub_links) if code == 0 else code
if __name__ == "__main__": raise SystemExit(main())
