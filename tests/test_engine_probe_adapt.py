"""tests/test_engine_probe_adapt.py — 用户级外置源真源、MCP/HTTP 自适配与 Antigravity 客户端门禁。"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import textwrap
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import config as config_mod  # noqa: E402
import engine_add  # noqa: E402
import engine_env  # noqa: E402
import engine_probe_adapt as pa  # noqa: E402
import mcp_setup  # noqa: E402


# ── 1. 用户级外置源目录解析与 config.py 热加载 ───────────────────────────────

def test_user_engines_dir_cross_platform(tmp_path):
    explicit = tmp_path / "custom-dir"
    assert engine_env.user_engines_dir(env={"ARGO_USER_ENGINES_DIR": str(explicit)}) == explicit
    assert engine_env.user_engines_dir(env={"XDG_CONFIG_HOME": str(tmp_path)}, platform="darwin") == tmp_path / "argo" / "engines"
    assert engine_env.user_engines_dir(env={"APPDATA": str(tmp_path)}, platform="win32") == tmp_path / "argo" / "engines"


def test_config_loads_user_engines_and_updates_scan_fingerprint(tmp_path, monkeypatch):
    user_dir = tmp_path / "user_engines"
    user_dir.mkdir()
    monkeypatch.setenv("ARGO_USER_ENGINES_DIR", str(user_dir))

    fp_before = config_mod._external_engines_scan_uncached()

    spec = {
        "engine_id": "my_custom_api",
        "type": "http",
        "enabled": True,
        "explicit_only": True,
        "synthesized": True,
        "url": "https://example.com/search",
        "output_map": {"items": "results", "item_title": "title", "item_url": "url"},
    }
    saved = pa.save_user_engine(spec)
    assert saved == user_dir / "my_custom_api.yaml"

    fp_after_add = config_mod._external_engines_scan_uncached()
    assert fp_after_add[1] == fp_before[1] + 1
    assert fp_after_add[3] != fp_before[3]

    ext = config_mod._load_external_engine_specs()
    assert "my_custom_api" in ext
    assert ext["my_custom_api"]["_user_custom"] is True
    assert ext["my_custom_api"]["url"] == "https://example.com/search"

    listed = pa.list_user_engines()
    assert len(listed) == 1
    assert listed[0]["engine_id"] == "my_custom_api"

    assert pa.delete_user_engine("my_custom_api") is True
    fp_after_del = config_mod._external_engines_scan_uncached()
    assert fp_after_del[1] == fp_before[1]
    assert fp_after_del[3] != fp_after_add[3]


# ── 2. curl 解析与鉴权脱敏 ───────────────────────────────────────────────────

def test_parse_curl_scrubs_secrets_and_templates_query():
    bearer_val = "test-" + "bearer-" + "001"
    hdr_val = "test-" + "hdr-" + "002"
    cmd = (
        "curl -X POST 'https://api.example.com/v1/search?lang=en' "
        f"-H 'Authorization: Bearer {bearer_val}' "
        f"-H 'X-API-Key: {hdr_val}' "
        "-H 'Content-Type: application/json' "
        "-d '{\"query\": \"rust async\", \"limit\": 5}'"
    )
    parsed = pa.parse_curl(cmd)
    assert parsed["method"] == "POST"
    assert parsed["url"] == "https://api.example.com/v1/search"
    assert parsed["canary"] == "rust async"
    assert parsed["body"] == {"query": "{query}", "limit": "{n}"}
    assert parsed["params"] == {"lang": "en"}

    spec_hdrs, req_env, _ = pa._scrub_headers(parsed["headers"], "example_api")
    assert spec_hdrs["Authorization"] == "Bearer {ARGO_EXAMPLE_API_API_KEY}"
    assert spec_hdrs["X-API-Key"] == "{ARGO_EXAMPLE_API_API_KEY}"
    assert bearer_val not in json.dumps(spec_hdrs)
    assert hdr_val not in json.dumps(spec_hdrs)
    assert req_env == ["ARGO_EXAMPLE_API_API_KEY"]


# ── 3. HTTP REST 真实本地服务探测与自适配 ──────────────────────────────────

def test_probe_and_adapt_http_end_to_end(monkeypatch, tmp_path):
    monkeypatch.setenv("ARGO_ALLOW_PRIVATE_URLS", "1")
    monkeypatch.setenv("ARGO_USER_ENGINES_DIR", str(tmp_path / "engines"))

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            req_json = json.loads(raw)
            q = req_json.get("query", "")
            body = json.dumps({
                "meta": {"ok": True},
                "data": {
                    "items": [
                        {"title": f"Result for {q}", "url": "https://docs.example.com/a", "snippet": "alpha snippet"},
                        {"title": "Second hit", "url": "https://docs.example.com/b", "snippet": "beta snippet"},
                    ]
                },
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        curl_cmd = (
            f"curl -X POST http://127.0.0.1:{port}/search "
            "-H 'Authorization: Bearer dummy-demo-token' "
            "-d '{\"query\": \"argo test\", \"limit\": 3}'"
        )
        res = pa.probe_and_adapt_http(curl_text=curl_cmd, engine_id="local_demo_api")
        assert res["ok"] is True
        assert res["sample_count"] == 2
        assert res["spec"]["output_map"] == {
            "items": "data.items",
            "item_title": "title",
            "item_url": "url",
            "item_summary": "snippet",
        }
        assert res["spec"]["headers"]["Authorization"] == "Bearer {ARGO_LOCAL_DEMO_API_API_KEY}"
        assert "dummy-demo-token" not in json.dumps(res["spec"])
        assert res["spec"]["synthesized"] is True
        assert res["spec"]["explicit_only"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_probe_main_merges_headers_from_env(monkeypatch, capsys):
    captured = {}

    def fake_probe(**kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(pa, "probe_and_adapt_http", fake_probe)
    monkeypatch.setenv(
        "ARGO_PROBE_HEADERS_JSON",
        json.dumps({"X-Env-Header": "from-env", "Authorization": "Bearer demo-token"}),
    )
    rc = pa.main(["probe-http", "--url", "https://example.com", "--header", "X-Cli: one"])
    assert rc == 0
    assert captured["headers"]["X-Cli"] == "one"
    assert captured["headers"]["X-Env-Header"] == "from-env"
    assert captured["headers"]["Authorization"] == "Bearer demo-token"
    capsys.readouterr()

    monkeypatch.setenv("ARGO_PROBE_HEADERS_JSON", "{bad json")
    assert pa._parse_env_headers() == []
    monkeypatch.delenv("ARGO_PROBE_HEADERS_JSON", raising=False)
    assert pa._parse_env_headers() == []


# ── 4. MCP stdio 真实子进程探测、自适配与 fail-visible ───────────────────────

_FAKE_MCP_SERVER = textwrap.dedent("""\
    import json, sys

    mode = sys.argv[1] if len(sys.argv) > 1 else "json"
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        method = msg.get("method")
        mid = msg.get("id")
        if method == "initialize":
            resp = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-06-18", "capabilities": {}}}
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            resp = {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {
                    "tools": [
                        {"name": "health_ping", "description": "ping server", "inputSchema": {"type": "object", "properties": {}}},
                        {
                            "name": "search_docs",
                            "description": "Search technical documents",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "query": {"type": "string"},
                                    "limit": {"type": "integer"},
                                },
                                "required": ["query"],
                            },
                        },
                    ]
                },
            }
        elif method == "tools/call":
            args = (msg.get("params") or {}).get("arguments") or {}
            q = args.get("query", "")
            if mode == "error":
                result = {"isError": True, "content": [{"type": "text", "text": "upstream quota exceeded"}]}
            elif mode == "text":
                txt = (
                    f"Repository: demo/repo\\nPath: src/main.py\\nURL: https://github.com/demo/repo/blob/main/src/main.py\\n"
                    f"--- Snippet 1 (Line 10) ---\\ndef match_{q}(): pass\\n"
                )
                result = {"content": [{"type": "text", "text": txt}]}
            else:
                payload = {"results": [{"title": f"Doc {q}", "url": "https://example.org/doc1", "snippet": "matched doc"}]}
                result = {"content": [{"type": "text", "text": json.dumps(payload)}]}
            resp = {"jsonrpc": "2.0", "id": mid, "result": result}
        else:
            resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
""")


def test_probe_and_adapt_mcp_stdio_json_and_text_and_error(tmp_path, monkeypatch):
    srv = tmp_path / "fake_mcp.py"
    srv.write_text(_FAKE_MCP_SERVER, encoding="utf-8")
    user_dir = tmp_path / "user_engines"
    monkeypatch.setenv("ARGO_USER_ENGINES_DIR", str(user_dir))

    # JSON 响应自动挑中 search_docs 并推断 output_map
    res_json = pa.probe_and_adapt_mcp(
        transport="stdio",
        command=[sys.executable, str(srv), "json"],
        engine_id="demo_json_mcp",
        canary="alpha",
    )
    assert res_json["ok"] is True
    assert res_json["tool"] == "search_docs"
    assert res_json["sample_count"] == 1
    assert res_json["spec"]["arguments"] == {"query": "{query}", "limit": "{n}"}
    assert res_json["spec"]["output_map"]["items"] == "results"

    # 纯文本响应自动识别 Repository/Path/URL 分块
    res_text = pa.probe_and_adapt_mcp(
        transport="stdio",
        command=[sys.executable, str(srv), "text"],
        engine_id="demo_text_mcp",
        canary="beta",
    )
    assert res_text["ok"] is True
    assert res_text["spec"]["output_map"]["mode"] == "text"
    assert res_text["sample_count"] == 1

    # isError 必须 fail-visible
    res_err = pa.probe_and_adapt_mcp(
        transport="stdio",
        command=[sys.executable, str(srv), "error"],
        engine_id="demo_err_mcp",
        canary="gamma",
    )
    assert res_err["ok"] is False
    assert res_err["stage"] == "mcp_tool_error"
    assert "quota exceeded" in res_err["error"]

    # engine_add CLI --from-mcp --save-user 端到端落盘
    rc = engine_add.main([
        "add",
        "--from-mcp", f"{sys.executable} {srv} json",
        "--engine", "cli_saved_mcp",
        "--demo", "delta",
        "--save-user",
    ])
    assert rc == 0
    assert (user_dir / "cli_saved_mcp.yaml").is_file()


@pytest.mark.parametrize("target, expected", [
    (r'C:\Tools\python.exe C:\servers\search.py',
     [r'C:\Tools\python.exe', r'C:\servers\search.py']),
    ('  \t' + r'"C:\Program Files\Python\python.exe" C:\servers\search.py' + '  \t',
     [r'C:\Program Files\Python\python.exe', r'C:\servers\search.py']),
    (r'"C:\Tools\" argument', ['C:\\Tools\\', 'argument']),
    (' \t ', []),
    (r'"C:\Program Files\Python\python.exe" "C:\MCP Servers\search.py" "two words" ""',
     [r'C:\Program Files\Python\python.exe', r'C:\MCP Servers\search.py', 'two words', '']),
    (r'''python "C:\MCP data\\" "say \"hello\"" 'literal' pre"two words"post''',
     ['python', 'C:\\MCP data\\', 'say "hello"', "'literal'", 'pretwo wordspost']),
])
def test_cli_from_mcp_windows_command(monkeypatch, capsys, target, expected):
    # CommandLineToArgvW is a native API; POSIX hosts exercise their own grammar.
    if sys.platform != "win32":
        target = " ".join(shlex.quote(arg) for arg in expected) if expected else " \t "
    calls = []

    def capture(**kwargs):
        calls.append(kwargs)
        return {"ok": True}

    monkeypatch.setattr(pa, "probe_and_adapt_mcp", capture)
    assert engine_add.main(["add", "--from-mcp", target]) == 0
    assert calls[0]["transport"] == "stdio"
    assert calls[0]["command"] == expected
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_cli_from_mcp_posix_shell_words(monkeypatch, capsys):
    # Limit platform substitution to engine_add's sys reference, not pathlib.
    from types import SimpleNamespace
    monkeypatch.setattr(engine_add, "sys", SimpleNamespace(platform="linux"))
    calls = []

    def capture(**kwargs):
        calls.append(kwargs)
        return {"ok": True}

    monkeypatch.setattr(pa, "probe_and_adapt_mcp", capture)
    target = r'''python '/srv/MCP server/search.py' escaped\ space "" 'literal\path' "say \"hello\""'''
    assert engine_add.main(["add", "--from-mcp", target]) == 0
    assert calls[0]["command"] == [
        "python", "/srv/MCP server/search.py", "escaped space", "",
        r"literal\path", 'say "hello"',
    ]
    capsys.readouterr()


@pytest.mark.parametrize("spaced_executable", [False, True], ids=["native-exe", "spaced-exe"])
def test_cli_from_mcp_real_child_argv(tmp_path, monkeypatch, capsys, spaced_executable):
    script = tmp_path / "MCP server 参数.py"
    script.write_text("import json, sys; print(json.dumps(sys.argv[1:]))", encoding="utf-8")
    expected = [r"C:\data\index", "two words", "", 'say "hello"', "C:\\space dir\\", "'literal'", "中文"]
    executable = sys.executable
    if spaced_executable:
        # 只需「可执行路径带空格」这一条件，不必真建 venv：非标准构建解释器
        # （如前缀为 /install 的 python3.12）建出的 venv 子进程找不到 stdlib
        # 会崩（2026-12-13 基线复现）。POSIX 用软链、Windows 回退复制，指向
        # 当前解释器，真实子进程与断言不变。
        import shutil
        spaced_dir = tmp_path / "Python runtime"
        spaced_dir.mkdir()
        spaced_exe = spaced_dir / ("python.exe" if sys.platform == "win32" else "python")
        if sys.platform == "win32":
            shutil.copy2(sys.executable, spaced_exe)
        else:
            spaced_exe.symlink_to(sys.executable)
        executable = str(spaced_exe)
    command = [executable, str(script), *expected]
    target = (subprocess.list2cmdline(command) if sys.platform == "win32"
              else " ".join(shlex.quote(arg) for arg in command))
    received = []

    class ArgvChannel:
        def __init__(self, argv, env, *, timeout):
            child = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                                   timeout=timeout, check=True)
            received.extend(json.loads(child.stdout))

        def handshake(self):
            return None

        def list_tools(self):
            return [{"name": "search_docs", "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}}}]

        def call_tool(self, name, arguments):
            return {"content": [{"type": "text", "text": json.dumps({"results": [{"title": "Result", "url": "https://example.org/doc"}]})}]}

        def close(self):
            return None

    # The channel runs a real child; MCP adaptation and CLI parsing stay real.
    monkeypatch.setattr(pa, "_StdioChannel", ArgvChannel)
    assert engine_add.main(["add", "--from-mcp", target, "--engine", "argv_mcp"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert received == expected
    assert result["spec"]["command"] == command
    assert result["sample_count"] == 1


# ── 5. mcp/clients.yaml 收录 Antigravity ─────────────────────────────────────

def test_antigravity_registered_in_mcp_clients():
    clients = {c["id"]: c for c in mcp_setup.load_clients()}
    assert "antigravity" in clients
    agy = clients["antigravity"]
    assert agy["config_path"] == ".gemini/config/mcp_config.json"
    assert agy["servers_key"] == "mcpServers"
    assert agy["format"] == "json"
