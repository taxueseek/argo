#!/usr/bin/env python3
"""ego-search — argo 通用浏览器搜索与 AI 平台检索（双运行时 + 并发多端 + 任意网站）。"""
from __future__ import annotations
import argparse, concurrent.futures, json, os, subprocess, sys, time, urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any
_SCRIPT_DIR, _CORE_SCRIPTS = Path(__file__).resolve().parent, Path(__file__).resolve().parents[3] / "scripts"
for _p in (_SCRIPT_DIR, _CORE_SCRIPTS):
    if _p.exists() and str(_p) not in sys.path: sys.path.insert(0, str(_p))
import browse_adapter as ba, kaze_adapter as ka, merge as merge_mod, pacing, quality, runtime as rt, safety, site_profiles, webbridge_adapter as wb  # noqa: E402
from serp_spec import BLOCKED_ASSET_URLS, BODY_EXTRACT_TEMPLATE as BODY_EXTRACT_IIFE, DIRECT_API_SPECS, READY_SELECTORS, SEARCH_URLS, build_body_js as _body_iife, build_serp_js as _serp_iife, decode_redirect_url, direct_api_search, list_platforms, resolve_target  # noqa: E402
try:
    from query_enhance import normalize_query  # noqa: E402
except Exception:
    normalize_query = None
EGO_BIN, RESULT_MARKER, SOURCE, DEFAULT_TIMEOUT, API_DATA_LIMIT = rt.EGO_BIN, "EGO_RESULT|", "ego-browser", 120, 100_000
_STATE_HOME = os.environ.get("XDG_STATE_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".local", "state")
# 状态路径双读（阶段一更名）：ARGO_SEARCH_STATE（新）> EGO_SEARCH_STATE（旧回退）>
# ARGO_SEARCH_STATE_DIR/pro-mode.json > pacing.state_root()/pro-mode.json（目录新旧跟随，见 pacing）。
STATE_PATH = (os.environ.get("ARGO_SEARCH_STATE") or os.environ.get("EGO_SEARCH_STATE")
              or (os.path.join(os.environ["ARGO_SEARCH_STATE_DIR"], "pro-mode.json") if os.environ.get("ARGO_SEARCH_STATE_DIR") else "")
              or str(pacing.state_root() / "pro-mode.json"))
LOGIN_PROVENANCE = {"login_state_used": True, "auth_partition": "login", "cache_eligible": False}
def _normalized_query(q: str) -> str:
    if normalize_query is None or not isinstance(q, str): return q
    try: return normalize_query(q)
    except Exception: return q
def log(msg: str) -> None: sys.stderr.write(msg + "\n"); sys.stderr.flush()
def stamp_login_provenance(payload: dict[str, Any], *, runtime: str | None = None) -> dict[str, Any]:
    if not isinstance(payload, dict): return payload
    for k, v in LOGIN_PROVENANCE.items(): payload.setdefault(k, v)
    if runtime: payload.setdefault("runtime", runtime); payload.setdefault("source", "webbridge" if runtime == "webbridge" else ("browse" if runtime == "browse" else ("kaze" if runtime == "kaze" else SOURCE)))
    else: payload.setdefault("source", payload.get("source") or SOURCE)
    payload.setdefault("search_partition", "login"); payload.setdefault("merge_with_public_ok", True); return payload
def emit_json(payload: dict[str, Any], *, runtime: str | None = None, compact: bool = False) -> None:
    p = stamp_login_provenance(payload, runtime=runtime)
    if p.get("content") is not None or p.get("detail") is not None or p.get("api_url"): p = quality.assess_body(p)
    q_info = p.get("quality") if isinstance(p.get("quality"), dict) else {}
    auth_state = str(q_info.get("auth_state") or "")
    if auth_state in quality.EGO_AUTH_COOLDOWN_STATES and (site_key := p.get("url") or p.get("api_url") or p.get("page_url") or q_info.get("site")):
        try: pacing.record_cooldown(str(site_key), auth_state, seconds=7200 if auth_state == quality.EGO_AUTH_RESTRICTED else pacing.DEFAULT_COOLDOWN_SECONDS, login_url=str(p.get("login_url") or q_info.get("login_url") or ""))
        except (pacing.SlotBusyError, OSError) as exc: log(f"warning: record_cooldown failed ({exc}); result still emitted")
    if compact: p = {k: v for k, v in p.items() if v not in (None, "", [], {})}
    print(json.dumps(p, ensure_ascii=False, separators=(",", ":") if compact else None, indent=None if compact else 2))
def apply_site_space(args: argparse.Namespace) -> None:
    if (site := getattr(args, "site", None)) and (host := site.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0]):
        if getattr(args, "task_space", None) in (None, "ego-search"): args.task_space = f"site:{host}"
        args.keep_space = True
def _pick_runtime(args: argparse.Namespace) -> str:
    if (name := rt.resolve_runtime(getattr(args, "runtime", None) or "auto")) == "none":
        hints = "\n".join(f"  - {h}" for h in (rt.detect_runtimes(try_start_webbridge=True).get("install_hints") or []))
        sys.exit(f"错误: 无可用登录态运行时（ego lite 与 WebBridge 均不可用）。\n{hints}")
    return name
def build_js(template: str, **kwargs: Any) -> str:
    for k, v in kwargs.items(): template = template.replace("%%" + k + "%%", str(v))
    return template
def _keep_js(args: argparse.Namespace) -> str: return "true" if getattr(args, "keep_space", False) else "false"
def _origin_from_url(url: str) -> str: p = urllib.parse.urlparse(url); return f"{p.scheme}://{p.netloc}"
def _require_url(url: str, context: str) -> str:
    v = safety.validate_browser_url(url, context=context)
    if not v.get("ok"): sys.exit(f"错误: {v.get('error')}")
    return v["url"]
def _target_site_key(args: argparse.Namespace) -> str:
    for attr in ("site", "preset", "url", "api_url", "origin"):
        if val := getattr(args, attr, None): return pacing.normalize_site(str(val))
    if (ts := getattr(args, "task_space", None)) and str(ts).startswith("site:"): return pacing.normalize_site(str(ts))
    eng = getattr(args, "engine", None)
    return pacing.normalize_site(str(eng).split(",")[0]) if eng else "default"
def run_ego(js_script: str, timeout: int = DEFAULT_TIMEOUT) -> dict[str, Any]:
    try: proc = subprocess.run([EGO_BIN, "nodejs", "-e", js_script], capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    except FileNotFoundError: return {"ok": False, "error": "未找到 ego-browser 命令，请先安装浏览器运行时（见 references/install.md）"}
    except subprocess.TimeoutExpired: return {"ok": False, "error": f"ego-browser 执行超时（>{timeout}s）"}
    if proc.returncode != 0: return {"ok": False, "error": f"ego-browser 退出码 {proc.returncode}: {(proc.stderr or proc.stdout)[-800:]}"}
    for stream in (proc.stderr, proc.stdout):
        for line in reversed((stream or "").splitlines()):
            if (s := line.strip()).startswith(RESULT_MARKER):
                raw = s[len(RESULT_MARKER):]
                try: return {"ok": True, "payload": json.loads(raw)}
                except json.JSONDecodeError: return {"ok": True, "payload": {"raw": raw}}
    return {"ok": False, "error": f"未解析到结果标记，stderr={proc.stderr[-800:]}"}
JS_SEARCH = r"""const task=await taskSpace('%%TASK_SPACE%%'),p=task.page("p1");await p.goto('%%URL%%',{waitUntil:"domcontentloaded"});console.log("EGO_RESULT|"+JSON.stringify({url:location.href,results:JSON.parse(await p.evaluate(String.raw`%%SERP_IIFE%%`))}));"""
_JS_RUN = r"""const t0=Date.now(),cfg=%%CFG_JSON%%,task=await taskSpace(cfg.task_space),sleep=(ms)=>new Promise(r=>setTimeout(r,ms));
const block=async(pg)=>{await pg.cdp("Network.enable");await pg.cdp("Network.setBlockedURLs",{urls:cfg.blocked});};
const getCookies=(pg)=>pg.evaluate(()=>(document.cookie||'').split(';').map(s=>s.split('=')[0].trim()).filter(Boolean)).catch(()=>[]);
let out;
if(cfg.op==="fetch"){
  const pg=task.page("p1");await block(pg);await pg.goto(cfg.url,{waitUntil:"domcontentloaded",timeout:22000});
  const d=JSON.parse(await pg.evaluate(cfg.body_js)),cookies=await getCookies(pg);
  let body=(d.content||'').replace(/\n{3,}/g,'\n\n').trim();
  if(cfg.focus){const hit=body.split(/\n\n+/).filter(p=>p.toLowerCase().includes(cfg.focus.toLowerCase()));body=(hit.length&&hit.join('\n\n').length>=200)?hit.join('\n\n'):body.slice(0,8000);}
  out={url:d.url||cfg.url,title:d.title,content:body,word_count:body.split(/\s+/).length,cookie_names:cookies,fetch_method:"browser"};
}else if(cfg.op==="api"){
  const pg=task.page("p1"),cur=await pg.evaluate(()=>location.origin).catch(()=>"");
  if(cur!==new URL(cfg.origin).origin)await pg.goto(cfg.origin,{waitUntil:"domcontentloaded",timeout:20000});
  const r=await pg.evaluate(async(u,probe)=>{
    const get=async(x)=>{const resp=await fetch(x,{credentials:"include"}),t=await resp.text();try{return{data:JSON.parse(t),type:"json"};}catch{return{data:t,type:"text"};}};
    let data=null,dataType="unknown",healthProbe=null;
    try{const g=await get(u);data=g.data;dataType=g.type;}catch(e){dataType="error";data=String(e).slice(0,300);}
    if(probe&&(dataType==="error"||!data||(Array.isArray(data.items)&&!data.items.length))){try{healthProbe=(await get(probe)).data;}catch(e){healthProbe=String(e).slice(0,200);}}
    return{url:location.href,title:document.title,data,dataType,healthProbe};
  },cfg.api_url,cfg.health_probe_url);
  out={api_url:cfg.api_url,page_url:r.url,page_title:r.title,data:r.data,data_type:r.dataType,cookie_names:await getCookies(pg),health_probe:r.healthProbe,fetch_method:"browser_api"};
}else{
  const pages=[task.page("p1")];while(pages.length<cfg.targets.length)pages.push(await task.newPage());
  const runInteractive=async(pg,t)=>{
    await pg.goto(t.url,{waitUntil:"domcontentloaded",timeout:25000});
    if(!t.url_seeded){
      let sel=await pg.evaluate(()=>{const vis=(e)=>{if(!e)return false;const r=e.getBoundingClientRect();return r.width>20&&r.height>12;};for(const s of ['textarea','[contenteditable="true"]','[role="textbox"]','input[type="search"]','[role="searchbox"]','input[name*="q" i]','input[name*="search" i]','input[name*="keyword" i]','input[placeholder*="search" i]','input[placeholder*="搜索"]','input[placeholder*="问"]','input[type="text"]']){const el=[...document.querySelectorAll(s)].find(vis);if(el){el.setAttribute('data-argo-in','1');return '[data-argo-in="1"]';}}const trig=[...document.querySelectorAll('button[aria-label*="search" i],button[aria-label*="搜索"],[class*="search-btn" i]')].find(vis);if(trig){trig.click();return '__trig__';}return '';});
      if(sel==='__trig__'){await sleep(400);sel=await pg.evaluate(()=>{const el=[...document.querySelectorAll('textarea,input[type="search"],input[type="text"],[contenteditable="true"]')].find(e=>e.getBoundingClientRect().width>20);if(el){el.setAttribute('data-argo-in','1');return '[data-argo-in="1"]';}return '';});}
      if(sel){await pg.focus(sel).catch(()=>{});await pg.fill(sel,t.query).catch(()=>pg.keyboard.insertText(t.query));await pg.press(sel,"Enter").catch(()=>pg.keyboard.press("Enter"));}
    }
    if(t.mode==="ai"){
      const dl=Date.now()+Math.min(cfg.ai_wait_ms,25000);let prev=0,st=0;
      while(Date.now()<dl){await sleep(450);const cur=await pg.evaluate(()=>({len:((document.querySelector('main,[role="main"],article,.prose,.markdown')||document.body).innerText||'').trim().length,busy:!!document.querySelector('button[aria-label*="stop" i],button[aria-label*="停止"],[data-testid*="stop"]')}));if(cur.len>80&&!cur.busy&&cur.len===prev){if(++st>=3)break;}else{st=0;prev=cur.len;}}
      const ai=await pg.evaluate(()=>{const root=document.querySelector('[class*="answer"],[class*="markdown"],[class*="prose"],article,main,[role="main"]')||document.body,cl=root.cloneNode(true);cl.querySelectorAll('nav,header,footer,aside,script,style,textarea,form').forEach(n=>n.remove());const seen=new Set(),citations=[];root.querySelectorAll('a[href^="http"]').forEach(a=>{if(!seen.has(a.href)&&!a.href.includes(location.hostname)){seen.add(a.href);citations.push({title:(a.innerText||a.title||a.href).trim().slice(0,160),url:a.href,snippet:''});}});return{url:location.href,title:document.title,answer:(cl.innerText||'').replace(/\n{3,}/g,'\n\n').trim().slice(0,12000),citations:citations.slice(0,15)};});
      return{name:t.name,mode:"ai",...ai,results:ai.citations};
    }
    await sleep(1200); let results=JSON.parse(await pg.evaluate(t.serp_js));
    if(!results.length&&t.fallback_ready){const host=new URL(t.url).hostname;await block(pg);await pg.goto("https://www.bing.com/search?q="+encodeURIComponent(`site:${host} ${t.query}`),{waitUntil:"domcontentloaded",timeout:15000});await pg.waitForSelector(t.fallback_ready,{timeout:4000}).catch(()=>{});results=JSON.parse(await pg.evaluate(t.fallback_serp_js||t.serp_js));}
    return{name:t.name,mode:"interactive",...(await pg.evaluate(()=>({url:location.href,title:document.title}))),results};
  };
  const runs=await Promise.all(cfg.targets.map(async(t,i)=>{
    const pg=pages[i],s0=Date.now();
    try{
      if(t.mode!=="serp")return{...(await runInteractive(pg,t)),elapsed_ms:Date.now()-s0};
      if(t.block_assets)await block(pg);
      await pg.goto(t.url,{waitUntil:"domcontentloaded",timeout:20000});
      if(t.ready_selector)await pg.waitForSelector(t.ready_selector,{timeout:5000}).catch(()=>{});
      let results=JSON.parse(await pg.evaluate(t.serp_js));
      if(!results.length){await sleep(700);results=JSON.parse(await pg.evaluate(t.serp_js));}
      return{name:t.name,mode:"serp",...(await pg.evaluate(()=>({url:location.href,title:document.title}))),results,elapsed_ms:Date.now()-s0};
    }catch(e){return{name:t.name,mode:t.mode,url:t.url,error:String(e).slice(0,300),results:[],elapsed_ms:Date.now()-s0};}
  }));
  let details=[];
  if(cfg.read_n>0){
    const urls=runs.flatMap(r=>r.results||[]).map(x=>x.url).filter(Boolean).slice(0,cfg.read_n);
    while(pages.length<urls.length)pages.push(await task.newPage());
    details=await Promise.all(urls.map(async(u,i)=>{try{await block(pages[i]);await pages[i].goto(u,{waitUntil:"domcontentloaded",timeout:18000});const d=JSON.parse(await pages[i].evaluate(cfg.body_js));d.content=(d.content||'').replace(/\n{3,}/g,'\n\n').trim();return d;}catch(e){return{url:u,error:String(e).slice(0,200),content:''};}}));
  }
  out={runs,details};
}
console.log("EGO_RESULT|"+JSON.stringify({...out,elapsed_ms:Date.now()-t0,task_space:task.name,task_id:task.spaceId}));
await Promise.race([task.finish({keep:cfg.keep_space?"all":[]}),sleep(350)]).catch(()=>{});"""
def _exec_ego(cfg: dict[str, Any], timeout: int) -> dict[str, Any]:
    return run_ego(_JS_RUN.replace("%%CFG_JSON%%", json.dumps(cfg, ensure_ascii=False)), timeout)
def _search_kaze(args: argparse.Namespace, *, read_n: int = 0) -> dict[str, Any]:
    """Kaze 通道搜索：与 browse 通道同构（多引擎并发、直连 API 优先、RRF 合并），只换驱动层。"""
    q = _normalized_query(args.query)
    since, until, n = getattr(args, "since", None), getattr(args, "until", None), getattr(args, "n", 8) or 8
    engines = [s.strip() for s in (getattr(args, "engine", "bing") or "bing").split(",") if s.strip()] or ["bing"]
    direct_specs = [e for e in engines if e in DIRECT_API_SPECS] if not getattr(args, "no_direct", False) and not getattr(args, "site", None) and read_n == 0 else []
    def _one(eng: str) -> dict[str, Any]:
        if eng in direct_specs and (dr := direct_api_search(eng, q, n)) is not None:
            return {"run": dr, "details": []}
        r = ka.search(q, engine=eng, n=n, session=args.task_space, timeout=args.timeout, since=since, until=until, read=read_n)
        if not r.get("ok"):
            return {"error": r}
        p = r.get("payload") or {}
        run = {"name": eng, "mode": p.get("mode", "serp"), "url": p.get("url"), "title": p.get("page_title"),
               "results": p.get("results") or [], **({"answer": p["answer"], "citations": p.get("citations") or []} if p.get("answer") else {}),
               **({"wall": p["wall"]} if p.get("wall") else {})}
        return {"run": run, "details": list(p.get("details") or [])}
    if len(engines) == 1:
        parts = [_one(engines[0])]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(engines))) as ex:
            parts = list(ex.map(_one, engines))
    for part in parts:
        if part.get("error"):
            return part["error"]
    runs: list[dict[str, Any]] = [part["run"] for part in parts]
    details: list[Any] = [d for part in parts for d in part.get("details") or []]
    merged = _rrf_merge(runs, since, until); first = runs[0] if runs else {"name": engines[0], "mode": "serp"}
    out: dict[str, Any] = {"query": args.query, "engine": f"kaze_{first['name']}" if len(runs) == 1 else "kaze_multi",
                           "mode": first.get("mode", "serp") if len(runs) == 1 else "multi", "source": "kaze", "runtime": "kaze",
                           "url": first.get("url"), "page_title": first.get("title"), "results": merged, "count": len(merged),
                           "fetch_method": "direct_api" if len(runs) == 1 and first.get("mode") == "direct_api" else "browser",
                           "task_space": args.task_space, "space_kept": bool(getattr(args, "keep_space", False))}
    if first.get("answer"): out["answer"], out["citations"] = first["answer"], first.get("citations") or []
    walls = {r["name"]: r["wall"] for r in runs if r.get("wall")}
    if walls: out["walls"] = walls
    if len(runs) == 1 and walls: out["wall"] = next(iter(walls.values()))
    if len(runs) > 1: out["platforms"] = runs
    if details:
        if read_n == 1: out["detail"] = details[0]
        else: out["details"] = details
    return {"ok": True, "payload": out}
def run_with_fallback(args: argparse.Namespace, *, ego_fn, wb_fn, label: str, browse_fn=None, kaze_fn=None) -> tuple[dict[str, Any], str]:
    site_key = _target_site_key(args)
    if cd := pacing.check_cooldown(site_key):
        handoff = quality.build_handoff({"site": cd["site"], "auth_state": cd["reason"], "login_url": cd.get("login_url") or ""}, url=cd.get("login_url") or cd["site"])
        print(json.dumps(stamp_login_provenance({"ok": False, "cooldown_active": True, "handoff_required": True, "handoff": handoff, "site": cd["site"], "reason": cd["reason"], "retry_after_seconds": cd["retry_after_seconds"], "login_url": cd.get("login_url") or "", "hint": f"站点 {cd['site']} 处于冷却期（{cd['reason']}，剩余 {cd['retry_after_seconds']}s）。人工处理后运行 `{handoff['clear_cooldown_cmd']}`，或按 handoff.public_fallback 退回 L0 公开检索。"}), ensure_ascii=False, indent=2))
        sys.exit(2)
    runtime = _pick_runtime(args)
    auto = (getattr(args, "runtime", "auto") or "auto") == "auto"
    def _is_empty(res: dict[str, Any]) -> bool:
        """搜索类空结果不算成功：ok=True 但 results 为空且无 answer 时继续降级（实测知乎在 Helium 掉登录后静默 0 条）。

        只对 search/act 标签生效，且仅当 payload 是搜索信封（有 results 字段）时判；fetch/api 的空内容
        由 quality 门处理，不在此误降级。
        """
        if label not in ("search", "act") or not isinstance(res, dict) or not res.get("ok"):
            return False
        p = res.get("payload") if isinstance(res.get("payload"), dict) else {}
        if "results" not in p:
            return False
        return not p.get("results") and not p.get("answer")
    try:
        with pacing.browser_slot(site_key) as slot_meta:
            if label in ("search", "act", "api"): pacing.pace_site(site_key)
            if runtime == "webbridge": res, used = wb_fn(), "webbridge"
            elif runtime == "kaze" and kaze_fn is not None:
                res, used = kaze_fn(), "kaze"
                if (not res.get("ok") or _is_empty(res)) and auto:
                    if browse_fn is not None and rt.browse_available().get("available"):
                        log(f"kaze 失败/空结果，降级 Browse ({label}): {res.get('error') or 'empty_results'}")
                        res2 = browse_fn()
                        if res2.get("ok") and not _is_empty(res2):
                            res, used = res2, "browse"
                    if (not res.get("ok") or _is_empty(res)) and rt.ego_available().get("available"):
                        log(f"kaze/browse 失败，降级 Ego ({label}): {res.get('error') or 'empty_results'}")
                        res2 = ego_fn()
                        if res2.get("ok") and not _is_empty(res2):
                            res, used = res2, "ego"
                    if (not res.get("ok") or _is_empty(res)) and rt.webbridge_available(try_start=True).get("available"):
                        log(f"降级 WebBridge ({label}): {res.get('error') or 'empty_results'}")
                        res2 = wb_fn()
                        if res2.get("ok") and not _is_empty(res2):
                            res, used = res2, "webbridge"
            elif runtime == "browse" and browse_fn is not None:
                res, used = browse_fn(), "browse"
                if (not res.get("ok") or _is_empty(res)) and auto:
                    if rt.ego_available().get("available"):
                        log(f"browse 失败/空结果，降级 Ego ({label}): {res.get('error') or 'empty_results'}")
                        res2 = ego_fn()
                        if res2.get("ok") and not _is_empty(res2):
                            res, used = res2, "ego"
                    if (not res.get("ok") or _is_empty(res)) and kaze_fn is not None and rt.kaze_available().get("available"):
                        log(f"browse/ego 失败，降级 Kaze ({label}): {res.get('error') or 'empty_results'}")
                        res2 = kaze_fn()
                        if res2.get("ok") and not _is_empty(res2):
                            res, used = res2, "kaze"
                    if (not res.get("ok") or _is_empty(res)) and rt.webbridge_available(try_start=True).get("available"):
                        log(f"browse/ego/kaze 失败，降级 WebBridge ({label}): {res.get('error') or 'empty_results'}")
                        res2 = wb_fn()
                        if res2.get("ok") and not _is_empty(res2):
                            res, used = res2, "webbridge"
            else:
                res, used = ego_fn(), "ego"
                if (not res.get("ok") or _is_empty(res)) and auto and browse_fn is not None and rt.browse_available().get("available"):
                    log(f"ego 失败/空结果，降级 Browse ({label}): {res.get('error') or 'empty_results'}")
                    res2 = browse_fn()
                    if res2.get("ok") and not _is_empty(res2):
                        res, used = res2, "browse"
                if (not res.get("ok") or _is_empty(res)) and auto and kaze_fn is not None and rt.kaze_available().get("available"):
                    log(f"ego/browse 失败，降级 Kaze ({label}): {res.get('error') or 'empty_results'}")
                    res2 = kaze_fn()
                    if res2.get("ok") and not _is_empty(res2):
                        res, used = res2, "kaze"
                if (not res.get("ok") or _is_empty(res)) and auto and rt.webbridge_available(try_start=True).get("available"):
                    log(f"{used} 失败，降级 WebBridge ({label}): {res.get('error') or 'empty_results'}")
                    res2 = wb_fn()
                    if res2.get("ok") and not _is_empty(res2):
                        res, used = res2, "webbridge"
            if isinstance(res, dict) and isinstance(res.get("payload"), dict): res["payload"].setdefault("slot_wait_ms", slot_meta["wait_ms"])
            return res, used
    except pacing.SlotBusyError as exc:
        return {"ok": False, "error": f"浏览器并发槽位已满: {exc}"}, runtime
def _run_and_emit(args: argparse.Namespace, *, ego_fn, wb_fn, label: str, post=None, browse_fn=None, kaze_fn=None) -> None:
    r, runtime = run_with_fallback(args, ego_fn=ego_fn, wb_fn=wb_fn, label=label, browse_fn=browse_fn, kaze_fn=kaze_fn)
    if not r.get("ok"): sys.exit(f"错误: {r.get('error')}")
    emit_json(post(r["payload"]) if post else r["payload"], runtime=runtime, compact=bool(getattr(args, "compact", False)))
def _rrf_merge(runs: list[dict[str, Any]], since: str | None, until: str | None) -> list[dict[str, Any]]:
    by_url: dict[str, dict[str, Any]] = {}; scores: dict[str, float] = {}
    for run in runs:
        items = [{**it, "url": decode_redirect_url(it["url"])} if isinstance(it, dict) and it.get("url") else it for it in (run.get("results") or [])]
        if since or until: items = wb.filter_window(items, since, until)
        run["results"] = items; pname = run.get("name")
        for rank, it in enumerate(items, 1):
            if not isinstance(it, dict) or not (u := it.get("url")): continue
            scores[u] = scores.get(u, 0.0) + 1.0 / (60.0 + rank)
            if u not in by_url: by_url[u] = {**it, **({"platform": pname, "platforms": [pname]} if len(runs) > 1 else {})}
            elif len(runs) > 1 and pname not in by_url[u]["platforms"]: by_url[u]["platforms"].append(pname)
    if len(runs) <= 1: return list(by_url.values())
    ranked = sorted(by_url.items(), key=lambda kv: (-scores[kv[0]], kv[0]))
    return [{**v, **({"consensus_count": len(v["platforms"])} if len(v.get("platforms", [])) > 1 else {})} for _, v in ranked]
def _search_ego(args: argparse.Namespace, *, read_n: int = 0) -> dict[str, Any]:
    t0 = time.perf_counter(); queries = [_normalized_query(q) for q in ([args.query] + list(getattr(args, "extra_queries", None) or []))]
    since, until, n = getattr(args, "since", None), getattr(args, "until", None), getattr(args, "n", 8) or 8
    specs = []
    for q_norm in queries:
        for part in [s.strip() for s in (getattr(args, "engine", "bing") or "bing").split(",") if s.strip()]:
            spec = resolve_target(part, q_norm); url = _require_url(spec["url"], "search")
            if tp := wb.time_url_params(spec["name"], since, until): url += ("&" if "?" in url else "?") + urllib.parse.urlencode(tp)
            specs.append({**spec, "query": q_norm, "url": url, "serp_js": _serp_iife(spec["name"], n), **({"fallback_serp_js": _serp_iife("bing", n), "fallback_ready": READY_SELECTORS.get("bing", "")} if spec["mode"] == "interactive" else {})})
    use_direct = not getattr(args, "no_direct", False) and not getattr(args, "site", None) and read_n == 0 and run_ego.__module__ == __name__
    direct_specs = [s for s in specs if use_direct and s["name"] in DIRECT_API_SPECS]
    browser_specs = [s for s in specs if s not in direct_specs]
    runs_by_idx: dict[int, dict[str, Any]] = {}; fallback_specs: list[tuple[int, dict[str, Any]]] = []; details: list[Any] = []; p: dict[str, Any] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(direct_specs) + 1)) as ex:
        dfuts = {ex.submit(direct_api_search, s["name"], s["query"], n): (specs.index(s), s) for s in direct_specs}
        bfut = ex.submit(_exec_ego, {"op": "search", "task_space": args.task_space, "query": queries[0], "targets": browser_specs, "read_n": read_n, "body_js": _body_iife(30_000), "blocked": BLOCKED_ASSET_URLS, "keep_space": bool(getattr(args, "keep_space", False)), "ai_wait_ms": int(getattr(args, "ai_wait", 18) * 1000)}, args.timeout) if browser_specs else None
        for f, (idx, s) in dfuts.items():
            if (dr := f.result()) is not None: runs_by_idx[idx] = {**dr, "elapsed_ms": int((time.perf_counter() - t0) * 1000)}
            else: fallback_specs.append((idx, s))
        if bfut is not None:
            r = bfut.result()
            if not r.get("ok"): return r
            p = r["payload"]; bruns = p.get("runs") or [{"name": browser_specs[0]["name"], "mode": browser_specs[0]["mode"], "url": p.get("url"), "title": p.get("title"), "results": p.get("results") or []}]
            for s, br in zip(browser_specs, bruns): runs_by_idx[specs.index(s)] = br
            details = p.get("details") or []
    if fallback_specs:
        r2 = _exec_ego({"op": "search", "task_space": args.task_space, "query": queries[0], "targets": [s for _, s in fallback_specs], "read_n": 0, "body_js": _body_iife(30_000), "blocked": BLOCKED_ASSET_URLS, "keep_space": bool(getattr(args, "keep_space", False)), "ai_wait_ms": int(getattr(args, "ai_wait", 18) * 1000)}, args.timeout)
        if not r2.get("ok") and not runs_by_idx: return r2
        for (idx, _), br in zip(fallback_specs, (r2.get("payload") or {}).get("runs") or []): runs_by_idx[idx] = br
    runs = [runs_by_idx[i] for i in sorted(runs_by_idx)]; merged = _rrf_merge(runs, since, until); first = runs[0]
    out: dict[str, Any] = {"query": args.query, "engine": f"ego_browser_{first['name']}" if len(runs) == 1 else "ego_browser_multi", "mode": first.get("mode", "serp") if len(runs) == 1 else "multi", "source": SOURCE, "runtime": "ego", "url": first.get("url"), "page_title": first.get("title"), "results": merged, "count": len(merged), "fetch_method": "direct_api" if len(runs) == 1 and first.get("mode") == "direct_api" else "browser", "elapsed_ms": p.get("elapsed_ms") or int((time.perf_counter() - t0) * 1000), "task_space": p.get("task_space") or args.task_space, "task_id": p.get("task_id"), "space_kept": bool(getattr(args, "keep_space", False))}
    if first.get("answer"): out["answer"], out["citations"] = first["answer"], first.get("citations") or []
    if len(runs) > 1: out["platforms"] = runs
    if details:
        if read_n == 1: out["detail"] = details[0]  # 与 browse 通道一致：单条详情只输出 detail
        else: out["details"] = details
    elif "detail" in p: out["detail"] = p["detail"]
    return {"ok": True, "payload": out}
def _search_browse(args: argparse.Namespace, *, read_n: int = 0) -> dict[str, Any]:
    q = _normalized_query(args.query)
    since, until, n = getattr(args, "since", None), getattr(args, "until", None), getattr(args, "n", 8) or 8
    engines = [s.strip() for s in (getattr(args, "engine", "bing") or "bing").split(",") if s.strip()] or ["bing"]
    direct_specs = [e for e in engines if e in DIRECT_API_SPECS] if not getattr(args, "no_direct", False) and not getattr(args, "site", None) and read_n == 0 else []
    def _one(eng: str) -> dict[str, Any]:
        if eng in direct_specs and (dr := direct_api_search(eng, q, n)) is not None:
            return {"run": dr, "details": []}
        r = ba.search(q, engine=eng, n=n, session=args.task_space, timeout=args.timeout, since=since, until=until, read=read_n)
        if not r.get("ok"):
            return {"error": r}
        p = r.get("payload") or {}
        run = {"name": eng, "mode": p.get("mode", "serp"), "url": p.get("url"), "title": p.get("page_title"),
               "results": p.get("results") or [], **({"answer": p["answer"], "citations": p.get("citations") or []} if p.get("answer") else {}),
               **({"wall": p["wall"]} if p.get("wall") else {})}  # 撞墙信号须透传到上层，勿在这一层丢失
        return {"run": run, "details": list(p.get("details") or [])}
    # 并发：各引擎独立开页（同 group），墙钟取最大值而非求和，与 ego 通道对齐；
    # 结果按 engines 顺序回收，保证 platforms 顺序与串行版一致。
    if len(engines) == 1:
        parts = [_one(engines[0])]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(engines))) as ex:
            parts = list(ex.map(_one, engines))
    for part in parts:
        if part.get("error"):
            return part["error"]
    runs: list[dict[str, Any]] = [part["run"] for part in parts]
    details: list[Any] = [d for part in parts for d in part.get("details") or []]
    merged = _rrf_merge(runs, since, until); first = runs[0] if runs else {"name": engines[0], "mode": "serp"}
    out: dict[str, Any] = {"query": args.query, "engine": f"browse_{first['name']}" if len(runs) == 1 else "browse_multi",
                           "mode": first.get("mode", "serp") if len(runs) == 1 else "multi", "source": "browse", "runtime": "browse",
                           "url": first.get("url"), "page_title": first.get("title"), "results": merged, "count": len(merged),
                           "fetch_method": "direct_api" if len(runs) == 1 and first.get("mode") == "direct_api" else "browser",
                           "task_space": args.task_space, "space_kept": bool(getattr(args, "keep_space", False))}
    if first.get("answer"): out["answer"], out["citations"] = first["answer"], first.get("citations") or []
    walls = {r["name"]: r["wall"] for r in runs if r.get("wall")}
    if walls: out["walls"] = walls  # 多引擎时逐引擎标注撞墙；单引擎同报 wall 便于上层判读
    if len(runs) == 1 and walls: out["wall"] = next(iter(walls.values()))
    if len(runs) > 1: out["platforms"] = runs
    if details:
        if read_n == 1: out["detail"] = details[0]  # 与 ego 通道一致：单条详情只输出 detail，不重复 details
        else: out["details"] = details
    return {"ok": True, "payload": out}
def cmd_search(args: argparse.Namespace) -> None:
    apply_site_space(args)
    _run_and_emit(args, ego_fn=lambda: _search_ego(args, read_n=int(getattr(args, "read", 0) or 0)), wb_fn=lambda: wb.search(_normalized_query(args.query), engine=args.engine.split(",")[0], n=args.n, session=args.task_space, timeout=args.timeout, since=getattr(args, "since", None), until=getattr(args, "until", None)), browse_fn=lambda: _search_browse(args, read_n=int(getattr(args, "read", 0) or 0)), kaze_fn=lambda: _search_kaze(args, read_n=int(getattr(args, "read", 0) or 0)), label="search")
def cmd_fetch(args: argparse.Namespace) -> None:
    apply_site_space(args); args.url = _require_url(args.url, "fetch"); keep = bool(getattr(args, "keep_space", False))
    def ego_fn():
        r = _exec_ego({"op": "fetch", "task_space": args.task_space, "url": args.url, "body_js": _body_iife(60_000), "focus": args.focus or "", "blocked": BLOCKED_ASSET_URLS, "keep_space": keep}, args.timeout)
        if r.get("ok"): r["payload"].setdefault("runtime", "ego"); r["payload"]["space_kept"] = keep
        return r
    def browse_fn():
        r = ba.fetch(args.url, focus=args.focus, session=args.task_space, timeout=args.timeout)
        if r.get("ok"): r["payload"]["space_kept"] = keep
        return r
    def kaze_fn():
        r = ka.fetch(args.url, focus=args.focus, session=args.task_space, timeout=args.timeout)
        if r.get("ok"): r["payload"]["space_kept"] = keep
        return r
    _run_and_emit(args, ego_fn=ego_fn, wb_fn=lambda: wb.fetch(args.url, focus=args.focus, session=args.task_space, timeout=args.timeout), browse_fn=browse_fn, kaze_fn=kaze_fn, label="fetch")
def cmd_act(args: argparse.Namespace) -> None:
    apply_site_space(args)
    # 渠道动作形态（方案甲）：act <渠道> <动作> [query|url] —— 统一信封输出，后端有序回退。
    # 判别：首 positional 命中渠道名 且 第二 positional 是该渠道已有动作名（透传给 dispatch）。
    if getattr(args, "channel_action", None):
        import channels as ch_mod  # noqa: PLC0415
        import dispatch as dp  # noqa: PLC0415
        ch = ch_mod.get_channel(str(args.query or ""))
        act_name = str(args.channel_action or "")
        if ch is not None and ch_mod.get_action(ch, act_name) is not None:
            act_def = ch_mod.get_action(ch, act_name)
            params: dict[str, Any] = {}
            if "query" in act_def.params:
                params["query"] = str(getattr(args, "target", "") or "")
            if "url" in act_def.params:
                params["url"] = str(getattr(args, "target", "") or getattr(args, "url", "") or "")
            if getattr(args, "n", None): params["n"] = int(args.n)
            env = dp.run_action(ch, act_name, params, timeout=int(getattr(args, "timeout", 120) or 120))
            print(json.dumps(env, ensure_ascii=False, indent=2))
            return
    # 深度链模式（方案甲）：多步操作链 + 遇墙自动 handoff；仅 browse 通道有 CUA 原语面
    if getattr(args, "deep", False):
        if not getattr(args, "url", None):
            sys.exit("错误: act --deep 需要 --url 指定起始页（仅 browse 通道）")
        start_url = _require_url(args.url, "act_deep")
        try:
            steps = json.loads(getattr(args, "steps", "") or "[]")
        except json.JSONDecodeError as exc:
            sys.exit(f"错误: --steps 不是合法 JSON: {exc}")
        if not isinstance(steps, list) or not steps:
            sys.exit("错误: --steps 需要非空 JSON 数组，如 '[{\"op\":\"snapshot\"}]'")
        keep = bool(getattr(args, "keep_space", False))
        r = ba.run_chain(start_url, steps, session=args.task_space, timeout=args.timeout, keep_tab=keep,
                         screenshot_path=getattr(args, "screenshot", None),
                         handoff_timeout=int(getattr(args, "handoff_timeout", 600) or 600))
        _run_and_emit(args, ego_fn=lambda: r, wb_fn=lambda: r, browse_fn=lambda: r, label="act-deep")
        return
    if not getattr(args, "n", None): args.n = 5 if (getattr(args, "since", None) or getattr(args, "until", None)) else 1
    def wb_fn():
        sr = wb.search(_normalized_query(args.query), engine=args.engine.split(",")[0], n=1, session=args.task_space, timeout=args.timeout, since=getattr(args, "since", None), until=getattr(args, "until", None))
        if not sr.get("ok"): return sr
        results, detail = (sr.get("payload") or {}).get("results") or [], None
        if results and (first := results[0].get("url")):
            v = safety.validate_browser_url(first, context="act_result")
            detail = wb.fetch(v["url"], session=args.task_space, timeout=args.timeout).get("payload") if v.get("ok") else {"error": v.get("error"), "url": first}
        return {"ok": True, "payload": {"query": args.query, "engine": f"webbridge_{args.engine}", "results": results, "detail": detail, "runtime": "webbridge", "source": "webbridge"}}
    _run_and_emit(args, ego_fn=lambda: _search_ego(args, read_n=1), wb_fn=wb_fn, browse_fn=lambda: _search_browse(args, read_n=1), kaze_fn=lambda: _search_kaze(args, read_n=1), label="act")
def cmd_api(args: argparse.Namespace) -> None:
    if preset := getattr(args, "preset", None):
        if not getattr(args, "query", None): sys.exit("错误: 使用 --preset 时必须提供 --query")
        try: spec = site_profiles.resolve_preset_api(preset, args.query, n=getattr(args, "n", 10) or 10)
        except ValueError as exc: sys.exit(f"错误: {exc}")
        args.api_url, args.origin, args.site = spec["api_url"], args.origin or spec["origin"], getattr(args, "site", None) or spec["site"]
    elif not getattr(args, "api_url", None): sys.exit("错误: 请提供 api_url 或 --preset <site> --query <q>")
    apply_site_space(args); args.api_url = _require_url(args.api_url, "api"); origin = _require_url(args.origin or _origin_from_url(args.api_url), "api_origin"); keep = bool(getattr(args, "keep_space", False))
    def ego_fn():
        prof = site_profiles.match_site(args.api_url) or site_profiles.match_site(origin)
        r = _exec_ego({"op": "api", "task_space": args.task_space, "origin": origin, "api_url": args.api_url, "health_probe_url": prof.health_probe_url if prof else "", "keep_space": keep}, args.timeout)
        if r.get("ok"): r["payload"].setdefault("runtime", "ego"); r["payload"]["space_kept"] = keep
        return r
    def post(p):
        if (data := p.get("data")) is not None and len(s := json.dumps(data, ensure_ascii=False, separators=(",", ":"))) > API_DATA_LIMIT:
            p["data"], p["data_type"], p["truncated"] = s[:API_DATA_LIMIT] + "…[truncated]", p.get("data_type", "json") + "_truncated", True
        return p
    _run_and_emit(args, ego_fn=ego_fn, wb_fn=lambda: wb.api(args.api_url, origin=origin, session=args.task_space, timeout=args.timeout), browse_fn=lambda: ba.api(args.api_url, origin=origin, session=args.task_space, timeout=args.timeout, health_probe_url=(site_profiles.match_site(args.api_url) or site_profiles.match_site(origin)).health_probe_url if ((site_profiles.match_site(args.api_url) or site_profiles.match_site(origin)) and getattr((site_profiles.match_site(args.api_url) or site_profiles.match_site(origin)), "health_probe_url", "")) else ""), kaze_fn=lambda: ka.api(args.api_url, origin=origin, session=args.task_space, timeout=args.timeout, health_probe_url=(site_profiles.match_site(args.api_url) or site_profiles.match_site(origin)).health_probe_url if ((site_profiles.match_site(args.api_url) or site_profiles.match_site(origin)) and getattr((site_profiles.match_site(args.api_url) or site_profiles.match_site(origin)), "health_probe_url", "")) else ""), label="api", post=post)
def _load_state() -> dict[str, Any]:
    try: return d if isinstance(d := json.loads(Path(STATE_PATH).read_text(encoding="utf-8")), dict) else {}
    except (OSError, json.JSONDecodeError): return {}
def _save_state(enabled: bool) -> None: pacing._atomic_write_json(Path(STATE_PATH), {"enabled": enabled, **({"enabled_at": datetime.now().isoformat(timespec="seconds")} if enabled else {})})
def mode_enabled() -> bool: return bool(_load_state().get("enabled", False))
def mode_gate_blocked(mode: str) -> str | None: return "专业搜索模式未开启（默认关闭，保障登录态安全）。请先运行: python3 sub-skills/ego-search/scripts/ego_search.py enable" if mode in ("search", "fetch", "act", "api") and not mode_enabled() else None
def cmd_enable(_: argparse.Namespace) -> None:
    if mode_enabled(): print("专业搜索模式已开启。"); return
    _save_state(True); print("专业搜索模式已开启：登录态专业搜索可用（ego lite 与/或 WebBridge，auto 择优），状态已持久化。"); log("提示：仅用于用户已授权的查询目标；登录态结果不进公共缓存。")
def cmd_disable(_: argparse.Namespace) -> None:
    if not mode_enabled(): print("专业搜索模式当前未开启。"); return
    _save_state(False); print("专业搜索模式已关闭：登录态专业搜索已禁用。")
def cmd_status(args: argparse.Namespace) -> None:
    if check_site := getattr(args, "check_health", None):
        prof = site_profiles.get_profile(check_site) or site_profiles.match_site(check_site)
        if prof is None or not prof.health_probe_url: res = {"ok": False, "site": check_site, "error": "该站点暂未声明 health_probe_url"}
        elif not mode_enabled(): res = {"ok": False, "site": prof.name, "error": "专业搜索模式未开启，请先运行 argo ego-search enable"}
        else:
            r = _exec_ego({"op": "api", "task_space": f"site:{prof.domains[0]}", "origin": prof.api_origin or _origin_from_url(prof.health_probe_url), "api_url": prof.health_probe_url, "health_probe_url": "", "keep_space": True}, DEFAULT_TIMEOUT)
            res = {"ok": False, "site": prof.name, "error": r.get("error")} if not r.get("ok") else (lambda v: {"ok": v.get("auth_state") == "healthy", "site": prof.name, "probe_url": prof.health_probe_url, **v, **({"handoff": quality.build_handoff(v, url=prof.login_url)} if v.get("handoff_required") else {})})(quality.assess_health_probe(r["payload"].get("data"), site=prof.name))
        print(json.dumps(stamp_login_provenance(res), ensure_ascii=False, indent=2))
        if not res.get("ok"): sys.exit(1)
        return
    clear_target = getattr(args, "clear_cooldown", None)
    cleared = pacing.clear_cooldown(None if clear_target == "__ALL__" else clear_target) if clear_target is not None else []
    print(json.dumps({"pro_mode": mode_enabled(), "state_file": STATE_PATH, "architecture": "quad_runtime_complete", "version": "2.2.0", "runtimes": rt.detect_runtimes(try_start_webbridge=bool(getattr(args, "fix", False))), "active_cooldowns": pacing.active_cooldowns(), **({"cleared_cooldowns": cleared} if clear_target is not None else {}), "api_presets": site_profiles.list_api_presets(), "platforms": list_platforms(), "isolation": {"public_search_cache": "~/.cache/unified-search/cache.db", "login_partition": "cache_eligible=false / SearchCache 硬拒绝", "merge_at_analysis": True, "merge_cli": "merge --public a.json --login b.json"}, "login_stability": {"default_close_space": True, "keep_space_flag": "--keep-space", "site_sticky": "--site example.com → task-space site:example.com + keep", "site_slots": pacing.SITE_SLOTS, "browser_slots": pacing.BROWSER_SLOTS}}, ensure_ascii=False, indent=2))
def cmd_merge(args: argparse.Namespace) -> None: print(json.dumps(merge_mod.merge_payloads(merge_mod.load_json_file(args.public), merge_mod.load_json_file(args.login), query=args.query), ensure_ascii=False, indent=2))
def cmd_platforms(_: argparse.Namespace) -> None: print(json.dumps({**list_platforms(), "direct_api": sorted(DIRECT_API_SPECS), "arbitrary_url_template": "https://any-site.com/search?q={q}", "arbitrary_site_interactive": "docs.python.org / https://any-site.com", "multi_platform_parallel": "--engine bing,github,perplexity"}, ensure_ascii=False, indent=2))
# ── 渠道面三件套（方案甲）：能力表 / 离线状态 / 在线实测；与 platforms/status 并存，互不替代 ──
def cmd_channels(_: argparse.Namespace) -> None:
    import channels as ch_mod  # noqa: PLC0415
    print(json.dumps({"channels": ch_mod.list_channels(), "count": len(ch_mod.list_channels()),
                      "usage": "ego_search.py act <渠道> <动作> ...（统一信封输出）；或 ego_search.py read <url> 按链接路由",
                      "levels": {"default": "装好即带", "login_only": "需登录态（撞墙标注 need_login）", "experimental": "可用但易失效"}}, ensure_ascii=False, indent=2))
def cmd_doctor(_: argparse.Namespace) -> None:
    """离线状态：运行时可用性、登录探针画像、冷却状态（不发真实请求）。"""
    import channels as ch_mod  # noqa: PLC0415
    runtimes = rt.detect_runtimes(try_start_webbridge=False)
    channels_info = []
    for ci in ch_mod.list_channels():
        prof = site_profiles.get_profile(ci["name"]) if ci.get("profile") else None
        channels_info.append({**ci, "cookie_probe": {"expected": list(prof.cookie_names), "login_url": prof.login_url} if prof else None})
    print(json.dumps({"runtimes": runtimes, "preferred": runtimes.get("preferred"),
                      "active_cooldowns": pacing.active_cooldowns(), "channels": channels_info,
                      "login_search_ready": bool(runtimes.get("login_search_ready")),
                      "hint": "通道就绪后对任一渠道跑一次 check 做在线实测"}, ensure_ascii=False, indent=2))
def cmd_check(args: argparse.Namespace) -> None:
    """在线实测：对指定渠道（缺省全部 default 渠道）跑搜索动作，返回每渠道健康状态。"""
    import channels as ch_mod  # noqa: PLC0415
    import dispatch as dp  # noqa: PLC0415
    targets = [args.channel] if getattr(args, "channel", None) else [c.name for c in ch_mod.CHANNELS if get_channel_obj(c.name) and c.level == "default"]
    results = {}
    for name in targets:
        ch = get_channel_obj(name)
        if ch is None:
            results[name] = {"ok": False, "error": {"code": "bad_input", "message": f"未知渠道 {name}"}}
            continue
        if not ch_mod.get_action(ch, "search"):
            results[name] = {"ok": None, "skipped": True, "channel": name,
                             "note": f"渠道 {name} 无 search 动作（仅保底读），跳过在线实测"}
            continue
        act = "search"
        env = dp.run_action(ch, act, {"query": "test", "n": 1}, timeout=int(getattr(args, "timeout", 60) or 60))
        results[name] = {"ok": env.get("ok"), "channel": name, "action": act,
                         "backend": env.get("backend"), "count": env.get("count"),
                         "error": env.get("error")}
    print(json.dumps({"schema_version": 1, "checked": results}, ensure_ascii=False, indent=2))
def get_channel_obj(name: str):
    import channels as ch_mod  # noqa: PLC0415
    return ch_mod.get_channel(name)
def cmd_read(args: argparse.Namespace) -> None:
    """按链接自动选渠道读：ego_search.py read <url>（路由不到具体渠道时落 web 保底）。"""
    import dispatch as dp  # noqa: PLC0415
    env = dp.run_read(str(args.url), timeout=int(getattr(args, "timeout", 120) or 120))
    print(json.dumps(env, ensure_ascii=False, indent=2))
def main() -> None:
    ap = argparse.ArgumentParser(prog="ego_search.py", description="argo 通用浏览器与 AI 平台专业搜索（v2.0）")
    sub = ap.add_subparsers(dest="mode", required=True)
    sub.add_parser("enable").set_defaults(fn=cmd_enable); sub.add_parser("disable").set_defaults(fn=cmd_disable); sub.add_parser("platforms").set_defaults(fn=cmd_platforms)
    sub.add_parser("channels").set_defaults(fn=cmd_channels); sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    p_ck = sub.add_parser("check"); p_ck.add_argument("channel", nargs="?"); p_ck.add_argument("--timeout", type=int, default=60); p_ck.set_defaults(fn=cmd_check)
    p_rd = sub.add_parser("read"); p_rd.add_argument("url"); p_rd.add_argument("--timeout", type=int, default=120); p_rd.set_defaults(fn=cmd_read)
    p_st = sub.add_parser("status"); p_st.add_argument("--fix", action="store_true"); p_st.add_argument("--clear-cooldown", nargs="?", const="__ALL__", default=None); p_st.add_argument("--check-health", default=None); p_st.set_defaults(fn=cmd_status)
    p_mg = sub.add_parser("merge"); p_mg.add_argument("--public", required=True); p_mg.add_argument("--login", required=True); p_mg.add_argument("--query", default=None); p_mg.set_defaults(fn=cmd_merge)
    p_s = sub.add_parser("search"); p_s.add_argument("query"); p_s.add_argument("--engine", default="bing"); p_s.add_argument("--extra-queries", nargs="*", default=None); p_s.add_argument("--n", type=int, default=8); p_s.add_argument("--read", type=int, default=0); p_s.add_argument("--ai-wait", type=int, default=18); p_s.add_argument("--no-direct", action="store_true"); p_s.add_argument("--since", default=None); p_s.add_argument("--until", default=None); p_s.set_defaults(fn=cmd_search)
    p_f = sub.add_parser("fetch"); p_f.add_argument("url"); p_f.add_argument("--focus", default=None); p_f.set_defaults(fn=cmd_fetch)
    p_a = sub.add_parser("act"); p_a.add_argument("query", nargs="?"); p_a.add_argument("channel_action", nargs="?"); p_a.add_argument("target", nargs="?"); p_a.add_argument("--engine", default="bing"); p_a.add_argument("--since", default=None); p_a.add_argument("--until", default=None)
    p_a.add_argument("--deep", action="store_true", help="深度链模式：多步操作链（snapshot/click/fill/scroll_until_stop/eval/extract/screenshot/handoff），遇墙自动交还用户后继续")
    p_a.add_argument("--url", default=None, help="深度链起始页 URL（--deep 必填）")
    p_a.add_argument("--steps", default=None, help="深度链步骤 JSON 数组，如 '[{\"op\":\"snapshot\"},{\"op\":\"scroll_until_stop\"},{\"op\":\"extract\"}]'")
    p_a.add_argument("--screenshot", default=None, help="截图落盘路径（链尾自动截图自证的缺省路径）")
    p_a.add_argument("--handoff-timeout", type=int, default=600, help="遇墙 handoff 等待秒数（默认600）")
    p_a.add_argument("--n", type=int, default=None); p_a.set_defaults(fn=cmd_act)
    p_api = sub.add_parser("api"); p_api.add_argument("api_url", nargs="?", default=None); p_api.add_argument("--origin", default=None); p_api.add_argument("--preset", choices=site_profiles.list_api_presets(), default=None); p_api.add_argument("--query", default=None); p_api.add_argument("--n", type=int, default=10); p_api.set_defaults(fn=cmd_api)
    for p in (p_s, p_f, p_a, p_api):
        p.add_argument("--task-space", default="ego-search"); p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT); p.add_argument("--runtime", choices=["auto", "browse", "ego", "webbridge", "kaze"], default="auto"); p.add_argument("--keep-space", action="store_true"); p.add_argument("--site", default=None); p.add_argument("--compact", action="store_true")
    args = ap.parse_args()
    if args.mode not in ("merge", "platforms", "channels", "doctor", "check", "read") and (blocked := mode_gate_blocked(args.mode)): sys.exit(blocked)
    args.fn(args)
if __name__ == "__main__": main()
