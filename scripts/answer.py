#!/usr/bin/env python3
"""answer.py — 直答端点（Answer 形态）：带引用的合成答案。"""
from __future__ import annotations
import argparse, json, os, sys, time
from urllib.parse import urlparse
from cli_io import dumps
from engine_env import get_env
_SELTZ_ANSWER_URL = "https://api.seltz.ai/v1/answer"
_SELTZ_SCOPES = ("news", "wikipedia", "people", "companies")
_SELTZ_MODELS = ("seltz-base", "seltz-pro")
def _unique_domains(citations: list) -> int:
    hosts = set()
    for c in citations or []:
        if isinstance(c, dict): u = str(c.get("url") or "")
        else:
            u = str(c or "")
        if u: hosts.add(urlparse(u).hostname or "")
    return len(hosts - {""})
def seltz_answer(query: str, timeout: float = 40.0, *, scope: str | None = None, model: str | None = None) -> tuple[dict | None, str]:
    """调 Seltz Answer；返回 (响应 dict, 错误串)。响应含 answer/citations。"""
    scope = (scope or "").strip().lower(); model = (model or "").strip().lower()
    if scope and scope not in _SELTZ_SCOPES: return None, f"未知 scope {scope!r}（可选：{'/'.join(_SELTZ_SCOPES)}）"
    if model and model not in _SELTZ_MODELS: return None, f"未知 model {model!r}（可选：{'/'.join(_SELTZ_MODELS)}）"
    key = get_env(["ARGO_SELTZ_API_KEY", "SELTZ_API_KEY"])
    if not key: return None, "SELTZ_API_KEY 未设置（写入 ~/.config/argo/env 后重试）"
    body: dict = {"query": query}
    if scope: body["scope"] = scope
    if model: body["model"] = model
    try:
        from http_client import HttpClient
        client = HttpClient(timeout=timeout, max_retries=0, jitter=False)
        resp = client.post(_SELTZ_ANSWER_URL, body=body, extra_headers={"x-api-key": key, "Content-Type": "application/json"})
    except Exception as e:
        return None, f"seltz answer 请求失败: {e}"
    if resp.get("status", 0) != 200 or not resp.get("text"): return None, f"seltz answer HTTP {resp.get('status')}"
    try:
        data = json.loads(resp["text"])
    except (ValueError, TypeError):
        return None, "seltz answer 响应非 JSON"
    if not isinstance(data, dict) or "answer" not in data: return None, f"seltz answer 响应缺 answer 字段: {str(data)[:200]}"
    return data, ""
def main() -> None:
    ap = argparse.ArgumentParser(description="直答：带引用的合成答案（Seltz）"); ap.add_argument("query", help="要回答的问题"); ap.add_argument("--json", action="store_true", help="JSON 输出（bin/argo 默认注入）")
    ap.add_argument("--scope", choices=list(_SELTZ_SCOPES), default=None, help="语料：companies 查公司概况最好；news 覆盖窄；" "people 实测不可用。不传由上游取默认 news")
    ap.add_argument("--model", choices=list(_SELTZ_MODELS), default=None, help="seltz-base（默认，一次检索）或 seltz-pro（模型自己发起检索）"); ap.add_argument("--timeout", type=float, default=40.0)
    args = ap.parse_args(); t0 = time.monotonic(); data, err = seltz_answer(args.query, timeout=args.timeout, scope=args.scope, model=args.model); elapsed_ms = int((time.monotonic() - t0) * 1000)
    if err:
        envelope = {"status": "error", "query": args.query, "error": err, "elapsed_ms": elapsed_ms}
        print(dumps(envelope)); sys.exit(1)
    citations = data.get("citations") or []
    confidence = {"citations": len(citations), "unique_domains": _unique_domains(citations)}
    if isinstance(data.get("confidence"), (int, float)): confidence["upstream"] = data["confidence"]
    envelope = {"status": "completed", "query": args.query, "scope": args.scope or "news", "model": args.model or "seltz-base", "answer": str(data.get("answer") or ""), "citations": citations, "confidence": confidence, "engine": "seltz", "elapsed_ms": elapsed_ms}
    if args.json: print(dumps(envelope)); return
    print(envelope["answer"])
    if citations:
        print("\n引用:")
        for i, c in enumerate(citations, 1):
            if isinstance(c, dict): print(f"  [{i}] {str(c.get('url') or '')}")
            else:
                print(f"  [{i}] {c}")
    print(f"\n语料: {envelope['scope']} · 模型: {envelope['model']}")
    print(f"置信口径: {dumps(envelope['confidence'])}")
if __name__ == "__main__": main()
