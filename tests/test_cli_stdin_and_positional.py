#!/usr/bin/env python3
"""test_cli_stdin_and_positional.py — CLI 契约检查（2026-09-15）。

## 守的两类问题

**一、「stdin 有没有数据」的判据。** 直觉写法 `not sys.stdin.isatty()` 是错的：
`/dev/null`、已关闭的 fd、以及非交互环境下的空 stdin 都不是 tty。而脚本 / CI /
cron / agent 调用**正是 argo 的主战场**，全都在这一类里。实测后果：
`argo evidence "query"`（usage 里就写着的用法）走进「读管道」分支、拿到空串后
崩在 `json.load`（退出码 1 + Traceback）。判据统一处理到 `cli_io.stdin_is_piped()`
（按 fd 类型判），并立检查禁止 `isatty` 在别处复活。

**二、usage 写的位置参数必须真的能用。** `bin/argo` 的 usage 写着
`argo extract "url"`，而 `extract.py` 的 argparse 只认 `--url` ——照文档敲直接
报 `--url required`（同类：此前 fetch 的 `--focus` 也是「文档承诺、入口没有」）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import cli_io  # noqa: E402


@pytest.fixture(autouse=True)
def _cli_env(monkeypatch, tmp_path):
    for key in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("ARGO_ENV_FILE", str(tmp_path / "no-env"))
    monkeypatch.setenv("ARGO_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("ARGO_PYTHON", sys.executable)
    monkeypatch.setenv("ARGO_NO_DAEMON", "1")
    monkeypatch.setenv("PYTHONUTF8", "1")


def _evidence(*args, entry=ROOT / "bin" / "argo", **kwargs):
    return subprocess.run([sys.executable, str(entry), "evidence", *args],
                          capture_output=True, encoding="utf-8", timeout=30, **kwargs)


def _quota(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "quota.py"), *args],
        env={**os.environ, "PYTHONIOENCODING": "gbk"},
        capture_output=True, timeout=30,
    )


@pytest.mark.parametrize("marked", [True, False])
def test_quota_reset_piped_output_matches_state(tmp_path, marked):
    state = tmp_path / "state" / "quota.json"
    state.parent.mkdir(exist_ok=True)
    record = {"used": 7}
    if marked:
        record["remote_exhausted"] = {"until": 4102444800}
    state.write_text(json.dumps({"deepseek_search": record}), encoding="utf-8")
    result = _quota("reset", "deepseek_search")
    assert result.returncode == 0, result.stderr
    output = result.stdout.decode("utf-8")
    assert ("已清除" if marked else "无标记") in output
    assert "deepseek_search" in output
    assert json.loads(state.read_bytes())["deepseek_search"] == {"used": 7}


def test_quota_reset_help_does_not_reset_an_engine(tmp_path):
    result = _quota("reset", "--help")
    assert result.returncode == 0, result.stderr
    assert "engine" in result.stdout.decode("utf-8")
    assert not (tmp_path / "state" / "quota.json").exists()


def _script_ascii(script, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script), *args],
        env={**os.environ, "PYTHONIOENCODING": "ascii"},
        capture_output=True, timeout=30,
    )


@pytest.mark.parametrize("script,args", [
    ("budget_cli.py", ["--help"]),
    ("budget_cli.py", ["list"]),
    ("zhihu_quota.py", ["--help"]),
    ("stats_cli.py", ["--help"]),
    ("adaptive.py", ["--help"]),
    ("adaptive.py", ["stats"]),
    ("grok_auth.py", ["--help"]),
])
def test_direct_script_entries_survive_ascii_pipe(script, args):
    """直接以脚本方式调用的入口，在 ASCII 管道下不得因中文说明崩溃。"""
    result = _script_ascii(script, *args)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert b"UnicodeEncodeError" not in result.stderr


def test_grok_help_exits_zero_without_touching_auth():
    result = _script_ascii("grok_auth.py", "--help")
    assert result.returncode == 0
    assert b"login" in result.stdout


class TestStdinPredicate:
    def test_false_for_devnull(self):
        """/dev/null 不是 tty，但也没有数据——旧判据在这里判错。"""
        with open(os.devnull) as f:
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(sys, "stdin", f)
                assert cli_io.stdin_is_piped() is False
                assert cli_io.read_stdin_if_piped() == ""

    def test_true_for_regular_file_redirect(self, tmp_path):
        p = tmp_path / "data.json"
        p.write_text('{"ok": 1}', encoding="utf-8")
        with open(p, encoding="utf-8") as f:
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(sys, "stdin", f)
                assert cli_io.stdin_is_piped() is True
                assert cli_io.read_stdin_if_piped() == '{"ok": 1}'

    def test_false_for_closed_fd(self):
        """已关闭/非法 fd 要 fail-safe 成「没有数据」，不能抛。"""
        class _Broken:
            def fileno(self):
                raise ValueError("closed")

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sys, "stdin", _Broken())
            assert cli_io.stdin_is_piped() is False
            assert cli_io.read_stdin_if_piped() == ""

    def test_pipe_detected_in_subprocess(self):
        """真管道端到端：echo 的内容必须被判为有数据。"""
        code = ("import sys;sys.path.insert(0,%r);import cli_io as c;"
                "print('YES' if c.stdin_is_piped() else 'NO', end='')" % str(SCRIPTS))
        out = subprocess.run([sys.executable, "-c", code], input="hello",
                             capture_output=True, text=True, timeout=30)
        assert out.stdout == "YES", f"管道未被识别：{out.stdout!r} {out.stderr[:200]}"

    def test_no_pipe_in_subprocess(self):
        code = ("import sys;sys.path.insert(0,%r);import cli_io as c;"
                "print('YES' if c.stdin_is_piped() else 'NO', end='')" % str(SCRIPTS))
        with open(os.devnull) as f:
            out = subprocess.run([sys.executable, "-c", code], stdin=f,
                                 capture_output=True, text=True, timeout=30)
        assert out.stdout == "NO", f"/dev/null 被误判为有数据：{out.stdout!r}"


class TestIsattyIsNotAStdinPredicate:
    """类级别封堵：`isatty` 只允许出现在 cli_io.py 里。"""

    def _offenders(self, targets):
        offenders = {}
        for path in targets:
            if path.name == "cli_io.py":
                continue
            try:
                src = path.read_text(encoding="utf-8")
            except OSError:
                continue
            stripped = re.sub(r'""".*?"""', "", src, flags=re.S)
            stripped = re.sub(r"^\s*#.*$", "", stripped, flags=re.M)
            if "isatty" in stripped:
                offenders[path.name] = [
                    f"L{i}" for i, line in enumerate(stripped.splitlines(), 1)
                    if "isatty" in line]
        return offenders

    def test_only_cli_io_may_use_isatty(self):
        offenders = self._offenders([*SCRIPTS.glob("*.py"), ROOT / "bin" / "argo"])
        assert not offenders, (
            "isatty 不是「stdin 有没有数据」的判据（/dev/null 与非交互空 stdin "
            f"也不是 tty）。请改用 cli_io.stdin_is_piped()：{offenders}")

    def test_gate_has_teeth(self, tmp_path):
        """故意造错验证：在别处塞一处 isatty，检查扫描必须报红。"""
        target = tmp_path / "wx.py"
        target.write_text("import sys\nprint(sys.stdin.isatty())\n", encoding="utf-8")
        assert self._offenders([target]) == {"wx.py": ["L2"]}


class TestArgoUsagePositionalsWork:
    """usage 里写的位置参数形式必须真能被入口接受。"""

    def test_extract_accepts_positional_url(self):
        """`argo extract <url>`（usage 写法）不得再报 --url required。"""
        r = subprocess.run([sys.executable, str(SCRIPTS / "extract.py"), "--help"],
                           capture_output=True, encoding="utf-8", timeout=60)
        assert r.returncode == 0
        assert "[URL]" in r.stdout, f"位置参数未注册：{r.stdout[:200]}"

    def test_extract_without_any_url_gives_friendly_error(self):
        r = subprocess.run([sys.executable, str(SCRIPTS / "extract.py")],
                           capture_output=True, encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL)
        assert r.returncode == 2
        assert "需要 URL" in (r.stderr or ""), f"缺参提示不友好：{r.stderr[:200]}"

    def test_usage_and_entry_points_agree_on_extract(self):
        """bin/argo 的 usage 文案与 extract.py 的入参形式必须一致。"""
        usage = (ROOT / "bin" / "argo").read_text(encoding="utf-8")
        assert 'argo extract   "url"' in usage, "usage 文案变了，请同步本门禁与入口"
        src = (SCRIPTS / "extract.py").read_text(encoding="utf-8")
        assert "nargs='?'" in src, "extract 位置参数被移除，usage 又会变成空头承诺"


class TestEvidenceFlowDoesNotCrash:
    """`argo evidence` 在非交互环境（无管道）下不得崩。"""

    def test_no_args_no_pipe_prints_hint_not_traceback(self):
        r = _evidence(stdin=subprocess.DEVNULL)
        out = (r.stdout or "") + (r.stderr or "")
        assert "Traceback" not in out, f"仍然崩溃：{out[-300:]}"
        assert r.returncode == 1
        assert "evidence 需要查询词" in out

    def test_piped_input_still_works(self):
        payload = '{"results":[{"title":"t","url":"https://e.com","snippet":"s"}]}'
        r = _evidence(input=payload)
        out = (r.stdout or "") + (r.stderr or "")
        assert "Traceback" not in out, f"管道模式回归：{out[-300:]}"
        assert r.returncode == 0, out[-300:]
        row = json.loads(r.stdout)["results"][0]
        assert row["title"] == "t" and "credibility" in row


class TestEmptyOpenPipeDoesNotHang:
    """**空且不关闭**的管道必须立刻放行（2026-09-27）。

    上一节守的是「fd 类型判对」，那解决「要不要读」；这一节守的是
    「读到什么时候」，两者才是完整判据。FIFO 的 `read()` 要等写端关闭才返回，
    而 agent / CI / cron 起的子进程 stdin 正是「空、且全程不关闭」的管道：
    实测 `bin/argo evidence "query" --json` 在那种 stdin 下 90 秒不返回，
    `< /dev/null` 才 1 秒退出——于是所有调用方只能等自己的超时。

    回归检查刻意放在**子进程 + 超时**里：判据要是退回阻塞读，这里会超时失败，
    而不是把整个测试会话挂死。
    """

    def _probe(self, timeout=30):
        """在「写端打开、不写」的管道上读 stdin，返回子进程的 stdout。

        耗时由子进程自己报（`ELAPSED=`），父进程不再计时：父进程那次计时
        包含解释器启动，与「读 stdin 花了多久」不是同一件事。
        """
        code = (
            "import sys, time;"
            "sys.path.insert(0, " + repr(str(SCRIPTS)) + ");"
            "import cli_io as c;"
            "t0 = time.monotonic();"
            "data = c.read_stdin_if_piped();"
            "print('ELAPSED=%.2f LEN=%d' % (time.monotonic() - t0, len(data)), end='')"
        )
        r, w = os.pipe()
        try:
            with os.fdopen(r, "rb") as read_end:
                out = subprocess.run([sys.executable, "-c", code], stdin=read_end,
                                     capture_output=True, text=True, timeout=timeout)
        finally:
            os.close(w)
        return out.stdout

    def test_empty_open_pipe_returns_promptly(self):
        stdout = self._probe()
        m = re.search(r"ELAPSED=([\d.]+)", stdout)
        assert m, f"探针没跑起来：{stdout!r}"
        assert "LEN=0" in stdout, f"空管道不应读出内容：{stdout!r}"
        elapsed = float(m.group(1))
        # 首字节期限 0.25s；读 stdin 本身不该超过它太多
        assert elapsed < 1.0, f"空管道仍被阻塞：{elapsed:.2f}s"

    def test_argo_evidence_survives_open_pipe(self, tmp_path, monkeypatch):
        """端到端：`argo evidence <query>` 在空管道 stdin 下必须走自动搜索。"""
        # 入口按自身路径定位脚本。仅替换活网搜索，保留真实入口、管道和评分器。
        entry = tmp_path / "bin" / "argo"
        entry.parent.mkdir()
        scripts = tmp_path / "scripts"
        scripts.mkdir()
        shutil.copyfile(ROOT / "bin" / "argo", entry)
        shutil.copyfile(SCRIPTS / "evidence.py", scripts / "evidence.py")
        monkeypatch.setenv("PYTHONPATH", str(SCRIPTS))
        (scripts / "search.py").write_text(
            'import json, sys\n'
            'print(json.dumps({"results": [{"title": sys.argv[1], "url": "https://example.org/"}]}))\n',
            encoding="utf-8")
        r, w = os.pipe()
        try:
            with os.fdopen(r, "rb") as read_end:
                res = _evidence("python dataclass", "--json", entry=entry, stdin=read_end)
        finally:
            os.close(w)
        err = res.stderr or ""
        assert "Python error" not in err and "Traceback" not in err, err[-300:]
        assert res.returncode == 0, f"rc={res.returncode} {err[-300:]}"
        row = json.loads(res.stdout)["results"][0]
        assert row["title"] == "python dataclass" and "credibility" in row

    def test_no_daemon_reader_thread(self):
        """静态门：不许用「后台线程阻塞读」实现期限。

    实测坑：daemon 线程阻塞在 BufferedReader 的 C 读上时，解释器退出会撞
    `_enter_buffered_busy: could not acquire lock for <_io.BufferedReader
    name='<stdin>'> at interpreter shutdown`，进程直接 SIGABRT（rc=-6）——
    比原来的挂起更难查。期限逻辑必须留在主线程（非阻塞轮询）。
    """
        src = (SCRIPTS / "cli_io.py").read_text(encoding="utf-8")
        stripped = re.sub(r'""".*?"""', "", src, flags=re.S)
        stripped = re.sub(r"^\s*#.*$", "", stripped, flags=re.M)
        assert "threading" not in stripped, (
            "cli_io 里出现了 threading：期限逻辑一旦挪进后台线程，"
            "退出期会因 stdin 缓冲锁 SIGABRT（见本测试 docstring）")
        assert "read1" not in stripped, (
            "不要用缓冲区 read1 阻塞读；非阻塞 os.read + 轮询才是这里的实现")

    def test_stream_stdin_is_detected_and_read(self):
        """POSIX 用 libuv 的 socketpair；Windows 的 Winsock 句柄不是可传给 stdin 的 CRT 文件描述符。"""
        payload = '{"results":[{"title":"sock","url":"https://example.org/1"}]}'
        cmd = [sys.executable, "-c",
               f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import cli_io; "
               "print(cli_io.stdin_is_piped(), cli_io.read_stdin_if_piped())"]
        if os.name == "nt":
            # input= 让 subprocess 创建真正的匿名管道并在写完后关闭写端。
            r = subprocess.run(cmd, input=payload, capture_output=True, encoding="utf-8", timeout=10)
        else:
            s_read, s_write = socket.socketpair()
            with s_read:
                with s_write:
                    s_write.sendall(payload.encode("utf-8"))
                r = subprocess.run(cmd, stdin=s_read, capture_output=True, encoding="utf-8", timeout=10)
        assert r.returncode == 0, r.stderr
        assert r.stdout == f"True {payload}\n"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
