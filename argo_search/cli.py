"""Console entrypoint for the packaged Argo CLI."""
from __future__ import annotations
import runpy, sys
from pathlib import Path
def _data_root() -> Path: return Path(__file__).resolve().parent / "_data"
def _source_root() -> Path | None:
    root = Path(__file__).resolve().parent.parent
    if (root / "bin" / "argo").is_file() and (root / "scripts").is_dir(): return root
    return None
def _run(relative: str) -> None:
    script = _data_root() / relative
    if not script.is_file():
        root = _source_root()
        source_script = root / relative if root is not None else None
        if source_script is None or not source_script.is_file():
            raise SystemExit(f"argo package data missing: {script}。" "请用 scripts/build_release_assets.sh 构建 wheel，或改用源码安装。")
        script = source_script
    sys.path.insert(0, str(script.parent)); sys.argv[0] = str(script); runpy.run_path(str(script), run_name="__main__")
def main() -> None: _run("bin/argo")
if __name__ == "__main__": main()
