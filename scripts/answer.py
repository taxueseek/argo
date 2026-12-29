#!/usr/bin/env python3
"""answer.py — 直答端点（Answer 形态）：带引用的合成答案。"""
from __future__ import annotations
import argparse, json, os, re, sys, time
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


# 「无信息」式答非所问：答案引擎没覆盖查询，却仍返回一串无关引用。
# Verovo 实测：news/companies/wikipedia 三档语料都答「没有关于 Verovo 的信息」，
# 却附上日本电影 / 领英公司引用——这类答案必须回退检索，不能当结论。
_NO_INFO_RE = re.compile(
    r"没有(?:关于|提到|找到|检索到|相关)|无法(?:确认|判断|确定|回答|核实)|未(?:找到|提及|检索到)"
    r"|no\s+(?:relevant\s+|available\s+)?information|not\s+mentioned|could\s+not\s+find|cannot\s+(?:confirm|find)"
    r"|unable\s+to\s+find|no\s+results|do(?:es)?\s+not\s+have\s+(?:any\s+)?information|don't\s+have\s+(?:any\s+)?information"
    r"|not\s+enough\s+information", re.I)


def _grounding(answer: str, citations: list) -> dict:
    """答案是否真的覆盖了查询：识别整段「无信息」拒答，但不误杀已完整作答、仅末尾保留局部细节的回答。"""
    a = (answer or "").strip()
    m = _NO_INFO_RE.search(a)
    no_info = False
    if m:
        sents = [s.strip() for s in re.split(r"[。！？!?\n]+|(?<=[.])\s+", a) if s.strip()]
        no_info_sents = sum(1 for s in sents if _NO_INFO_RE.search(s))
        lead_refusal = bool(sents and _NO_INFO_RE.search(sents[0]))
        no_info = len(a) < 180 or lead_refusal or (no_info_sents * 2 > len(sents))
    return {"grounded": bool(a) and not no_info,
            "no_info_marker": m.group(0) if no_info else None,
            "answer_len": len(a), "citations": len(citations or [])}


def _search_fallback(query: str, n: int = 5) -> tuple[list[dict], str]:
    """答案引擎无覆盖时回退到统一检索；返回 (结果, 错误串)。"""
    try:
        from search import super_search
        res = super_search(query, n=n, mode="fast", depth="fast")
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"[:200]
    return [r for r in (res.get("results") or []) if isinstance(r, dict)], ""


def _fallback_citations(results: list[dict]) -> list[dict]:
    """从回退检索结果构造真实引用，避免把被拒答案的无关引用透传给下游。"""
    cits: list[dict] = []
    for r in (results or [])[:5]:
        u = str(r.get("url") or "").strip()
        if u:
            cits.append({"title": str(r.get("title") or "").strip(), "url": u})
    return cits


def _fallback_answer(results: list[dict], *, head: str = "答案引擎未覆盖该查询（疑似答非所问），已回退检索：") -> str:
    if not results:
        return head + "检索也无结果。"
    lines = [head]
    for i, r in enumerate(results[:5], 1):
        lines.append(f"{i}. {str(r.get('title') or '').strip()} — {str(r.get('url') or '').strip()}")
    return "\n".join(lines)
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
        # 答案引擎不可用同样回退检索：答非所问与引擎不可用都不该让 answer 终止。
        results, fb_err = _search_fallback(args.query)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        if not results:
            envelope = {"status": "error", "query": args.query, "error": err, "elapsed_ms": elapsed_ms}
            if fb_err: envelope["fallback_error"] = fb_err
            print(dumps(envelope)); sys.exit(1)
        fb_cits = _fallback_citations(results)
        fb_conf = {"citations": len(fb_cits), "unique_domains": _unique_domains(fb_cits)}
        envelope = {"status": "completed", "query": args.query, "scope": args.scope or "news",
                    "model": args.model or "seltz-base", "answer": _fallback_answer(results, head="答案引擎不可用，已回退检索："),
                    "citations": fb_cits, "confidence": fb_conf,
                    "engine": "seltz", "outcome": "search_fallback",
                    "grounding": {"grounded": False, "reason": "seltz_error"},
                    "fallback_reason": err, "results": results, "elapsed_ms": elapsed_ms}
        if fb_err: envelope["fallback_error"] = fb_err
        if args.json: print(dumps(envelope)); return
        print(envelope["answer"])
        print(f"\n语料: {envelope['scope']} · 模型: {envelope['model']} · 答案引擎不可用，已回退检索")
        return
    citations = data.get("citations") or []
    answer_text = str(data.get("answer") or "")
    confidence = {"citations": len(citations), "unique_domains": _unique_domains(citations)}
    if isinstance(data.get("confidence"), (int, float)): confidence["upstream"] = data["confidence"]
    scope = args.scope or "news"; model = args.model or "seltz-base"
    grounding = _grounding(answer_text, citations)
    if not grounding["grounded"]:
        results, fb_err = _search_fallback(args.query)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        fb_cits = _fallback_citations(results)
        fb_conf = {"citations": len(fb_cits), "unique_domains": _unique_domains(fb_cits)}
        envelope = {"status": "completed", "query": args.query, "scope": scope, "model": model,
                    "answer": _fallback_answer(results), "citations": fb_cits,
                    "confidence": fb_conf, "rejected_citations": citations,
                    "engine": "seltz", "outcome": "search_fallback",
                    "grounding": grounding, "results": results, "elapsed_ms": elapsed_ms}
        if fb_err: envelope["fallback_error"] = fb_err
        if args.json: print(dumps(envelope)); return
        print(envelope["answer"])
        print(f"\n语料: {scope} · 模型: {model} · 答案引擎未覆盖，已回退检索")
        return
    envelope = {"status": "completed", "query": args.query, "scope": scope, "model": model, "answer": answer_text, "citations": citations, "confidence": confidence, "engine": "seltz", "outcome": "answered", "grounding": grounding, "elapsed_ms": elapsed_ms}
    if args.json: print(dumps(envelope)); return
    print(envelope["answer"])
    if citations:
        print("\n引用:")
        for i, c in enumerate(citations, 1):
            if isinstance(c, dict): print(f"  [{i}] {str(c.get('url') or '')}")
            else:
                print(f"  [{i}] {c}")
    print(f"\n语料: {scope} · 模型: {model}")
    print(f"置信口径: {dumps(confidence)}")
if __name__ == "__main__": main()
