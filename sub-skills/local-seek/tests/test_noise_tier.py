#!/usr/bin/env python3
"""噪声档降权的回归测试（2026-09-27 新增，方案 C3）。"""
from __future__ import annotations
import os, subprocess, sys
from pathlib import Path
SEEK = Path(__file__).resolve().parent.parent / "scripts" / "seek.py"
def _have(*tools) -> bool:
    import shutil
    return all(shutil.which(t) for t in tools)
def _run(args, cwd): return subprocess.run([sys.executable, str(SEEK)] + args, cwd=cwd, capture_output=True, text=True, timeout=120)
def _make_tree(root: Path):
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("import os\nimport sys\n", encoding="utf-8")
    (root / "repos" / "thirdparty").mkdir(parents=True)
    (root / "repos" / "thirdparty" / "lib.py").write_text("import zzzarker_clonelib\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_x.py").write_text("import zzzarker_fixture\n", encoding="utf-8")
def test_noise_tier_is_deprioritized_and_reachable(tmp_path):
    if not _have("rg"):
        import pytest
        pytest.skip("rg 未安装")
    _make_tree(tmp_path); proj = str(tmp_path); r = _run(["zzzarker_fixture", "--path", proj], tmp_path)
    assert "test_x.py" in r.stdout, r.stdout
    assert "噪声档" not in r.stdout, "没被排除就不该多跑一趟回落"
    r2 = _run(["import", "--path", proj], tmp_path)
    assert "app.py" in r2.stdout, r2.stdout
def test_deprioritized_means_source_wins(tmp_path):
    """同一查询同时命中真源与噪声档时，真源必须排在前面。"""
    if not _have("rg"):
        import pytest
        pytest.skip("rg 未安装")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "real.py").write_text("import shared_token\n", encoding="utf-8")
    (tmp_path / "repos").mkdir()
    (tmp_path / "repos" / "copy.py").write_text("import shared_token\n", encoding="utf-8")
    proj = str(tmp_path); r = _run(["shared_token", "--path", proj, "--max", "1"], tmp_path)
    assert "real.py" in r.stdout, r.stdout
    assert "copy.py" not in r.stdout, r.stdout
def test_include_noise_flag_is_explicit(tmp_path):
    if not _have("rg"):
        import pytest
        pytest.skip("rg 未安装")
    _make_tree(tmp_path); proj = str(tmp_path); r = _run(["zzzarker_fixture", "--path", proj, "--include-noise"], tmp_path)
    assert "test_x.py" in r.stdout, r.stdout
    assert "噪声档" not in r.stdout, r.stdout
