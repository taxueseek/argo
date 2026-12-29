#!/usr/bin/env python3
"""engines.py — Unified Search v2 引擎适配层（门面）"""
from __future__ import annotations
import contextlib, inspect, json, re, sys, time
from pathlib import Path
from typing import Any
try:
    from config import load_config, get_engines
except ImportError:
    sys.path.insert(0, str(Path(__file__).parent))
    from config import load_config, get_engines
try:
    from single_flight import engine_coalescer
except ImportError:  # pragma: no cover
    def engine_coalescer():  # type: ignore
        class _Noop:
            def run(self, key, fn, **kw): return fn()
        return _Noop()
from engines_base import (safe_search, _build_cli_engine, _build_http_engine, _build_html_engine, _parse_generic, _parse_text_output, _parse_xml, _parse_uapi, _parse_semantic_scholar, _ensure_engine_source, _CUSTOM_JSON_PARSERS)
import importlib as _importlib
from recovery import strip_structured
from cli_io import dumps
__all__ = ["search", "available_engines", "get_registry", "safe_search", "_parse_uapi", "_parse_semantic_scholar", "_ensure_engine_source"]
from engines_http import lazy_logger
logger = lazy_logger()
_UNKNOWN_ENGINE_WARNED_MAX = 256
_unknown_engine_warned: set[str] = set()
def _warn_unknown_engine(engine: str) -> None:
    if engine in _unknown_engine_warned: return
    if len(_unknown_engine_warned) >= _UNKNOWN_ENGINE_WARNED_MAX: _unknown_engine_warned.clear()
    _unknown_engine_warned.add(engine)
    logger.warning("未知引擎: %s（registry 查无此名：拼写错误，或该源未随本版发布）", engine)
def is_registered(engine: str) -> bool:
    """该名字在本版 registry 里是否存在。"""
    return engine in get_registry()
def unknown_requested_engines(engine_override: str) -> list[str]:
    """显式点名的引擎里，本版 registry 查无的那些（按输入顺序，去重）。"""
    if not engine_override or engine_override == "auto": return []
    unknown: list[str] = []
    for raw in str(engine_override).split(","):
        name = raw.strip()
        if name and name not in unknown and not is_registered(name): unknown.append(name)
    return unknown
@contextlib.contextmanager
def _sys_path_tmp(path: str):
    added = path not in sys.path
    if added: sys.path.append(path)
    try:
        yield
    finally:
        if added: sys.path.remove(path)
def _build_local_search_engine(spec: dict[str, Any]) -> Any:
    import subprocess as _subprocess
    cmd_template = spec.get("cmd", []); search_args = spec.get("search_args", [])
    @safe_search
    def _engine(query: str, n: int = 5, timeout: float = 8, mode: str = "fast", **kwargs) -> list[dict[str, Any]]:
        from engines_base import _resolve as _resolve_tpl
        from engine_env import allowed_placeholders_for, build_child_env
        try:
            sub_dir = Path(__file__).resolve().parent.parent / "sub-skills" / "local-search"
            with _sys_path_tmp(str(sub_dir)): import search_v3
            res = search_v3.search_engines(query, engines=None, n=n, timeout=float(timeout), max_parallel=None, total_budget=float(timeout), skip_cache=bool(kwargs.get("skip_cache", False)), mode=mode, since=kwargs.get("since"), until=kwargs.get("until"), sort=kwargs.get("sort"))
            results = res.get("results") or []
            for r in results:
                if isinstance(r, dict) and "error" not in r: r.setdefault("_engine", r.get("source") or "local_search")
            if results: return results
        except Exception:
            pass  # 进程内失败回退 subprocess
        _allowed = allowed_placeholders_for("local_search", spec); cmd = _resolve_tpl(cmd_template, query, n, allowed_env=_allowed, mode=mode); args = _resolve_tpl(search_args, query, n, allowed_env=_allowed, mode=mode)
        if not cmd: return []
        env = build_child_env("local_search", spec)
        try:
            from engine_budget import clamp_timeout as _clamp_budget
            timeout = _clamp_budget(timeout, "local_search")
        except ImportError:  # pragma: no cover - 模块缺失时不阻断引擎调用
            pass
        proc = _subprocess.run(cmd + args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
        if proc.returncode != 0: return []
        try:
            data = json.loads(proc.stdout)
        except (json.JSONDecodeError, ValueError):
            return []
        results = data.get("results") or []
        for r in results:
            if isinstance(r, dict) and "error" not in r: r.setdefault("_engine", r.get("source") or "local_search")
        return results
    return _engine
_BUILDER_SPECS: dict[str, tuple[str, str]] = {
    'cli': ('engines_base', '_build_cli_engine'),
    'http': ('engines_base', '_build_http_engine'),
    'html': ('engines_base', '_build_html_engine'),
    'mcp': ('engines_mcp', '_build_mcp_engine'),
    'local_search': ('__self__', '_build_local_search_engine'),
    'exa': ('engines_builders_tech', '_build_exa_engine'),
    'keenable_free': ('engines_builders_keyless', '_build_keenable_free_engine'),
    'anysearch': ('engines_builders_tech', '_build_anysearch_engine'),
    'em_miaoxiang': ('engines_builders_cn', '_build_em_miaoxiang_engine'),
    'cninfo': ('engines_builders_cn', '_build_cninfo_engine'),
    'sina_quote': ('engines_builders_cn', '_build_sina_quote_engine'),
    'tencent_quote': ('engines_builders_cn', '_build_tencent_quote_engine'),
    'em_flow': ('engines_builders_cn', '_build_em_flow_engine'),
    'wechat_sogou': ('engines_builders_tech', '_build_wechat_sogou_engine'),
    'wechat_mp': ('engines_builders_tech', '_build_wechat_mp_engine'),
    'stackoverflow': ('engines_builders_tech', '_build_stackoverflow_engine'),
    'std_samr': ('engines_builders_cn', '_build_std_samr_engine'),
    'openstd': ('engines_builders_cn', '_build_openstd_engine'),
    'bangumi': ('engines_builders_cn', '_build_bangumi_engine'),
    'douban_movie': ('engines_builders_cn', '_build_douban_movie_engine'),
    'zdic': ('engines_builders_cn', '_build_zdic_engine'),
    'iplant': ('engines_builders_cn', '_build_iplant_engine'),
    'people_daily': ('engines_builders_cn', '_build_people_daily_engine'),
    'flk_law': ('engines_builders_cn', '_build_flk_law_engine'),
    'wikisource': ('engines_builders_cn', '_build_wikisource_engine'),
    'csdn': ('engines_builders_cn', '_build_csdn_engine'),
    'wallstreetcn': ('engines_builders_cn', '_build_wallstreetcn_engine'),
    'weather_cn': ('engines_builders_cn', '_build_weather_cn_engine'),
    'google_news': ('engines_builders_intl', '_build_google_news_engine'),
    'met_museum': ('engines_builders_intl', '_build_met_museum_engine'),
    'github': ('engines_builders_tech', '_build_github_engine'),
    'dshopen': ('engines_builders_dsh', '_build_dshopen_engine'),
    'explainx': ('engines_builders_skill', '_build_explainx_engine'),
    'skills_sh': ('engines_builders_skill', '_build_skills_sh_engine'),
    'skillsmp': ('engines_builders_skill', '_build_skillsmp_engine'),
    'clawhub': ('engines_builders_skill', '_build_clawhub_engine'),
    'google_scholar': ('engines_builders_tech', '_build_google_scholar_engine'),
    'v2ex': ('engines_builders_tech', '_build_v2ex_engine'),
    'saucenao': ('engines_builders_reverse_image', '_build_saucenao_engine'),
    'animetrace': ('engines_builders_reverse_image', '_build_animetrace_engine'),
    'google_lens': ('engines_builders_reverse_image', '_build_google_lens_engine'),
    'tracemoe': ('engines_builders_reverse_image', '_build_tracemoe_engine'),
    'pixiv': ('engines_builders_pixiv', '_build_pixiv_engine'),
    'bing_rss': ('engines_builders_tech', '_build_bing_rss_engine'),
    'repology': ('engines_builders_batch12', '_build_repology_engine'),
    'grep_app': ('engines_builders_batch12', '_build_grep_app_engine'),
    'ths_hot': ('engines_builders_cn', '_build_ths_hot_engine'),
    'cls_telegraph': ('engines_builders_cn', '_build_cls_telegraph_engine'),
    'twitter_syndication': ('engines_builders_intl', '_build_twitter_syndication_engine'),
    'twitter_cli': ('engines_twitter_cli', '_build_twitter_cli_engine'),
    'grok_web': ('engines_builders_grok', 'build_grok_engine'),
    'grok_x': ('engines_builders_grok', 'build_grok_engine'),
    'byted_global_image': ('engines_builders_byted_global', '_build_byted_global_image_engine'),
    'byted_global_visual': ('engines_builders_byted_global', '_build_byted_global_visual_engine'),
    'deepseek_search': ('engines_builders_deepseek', '_build_deepseek_search_engine'),
    'deepseek_image': ('engines_builders_deepseek', '_build_deepseek_image_engine'),
    'deepseek_visual': ('engines_builders_deepseek', '_build_deepseek_visual_engine'),
    'deps_dev': ('engines_builders_tech', '_build_deps_dev_engine'),
    'biorxiv': ('engines_builders_science', '_build_biorxiv_engine'),
    'un_comtrade': ('engines_builders_finance', '_build_un_comtrade_engine'),
    'em_global_news': ('engines_builders_cn', '_build_em_global_news_engine'),
    'eastmoney': ('engines_builders_cn', '_build_eastmoney_engine'),
    'baidu_hot': ('engines_builders_cn', '_build_baidu_hot_engine'),
    'open_library': ('engines_builders_data', '_build_open_library_engine'),
    'weread': ('engines_builders_data', '_build_weread_engine'),
    'douban_book': ('engines_builders_data', '_build_douban_book_engine'),
    'zhihu': ('engines_builders_batch10', '_build_zhihu_engine'),
    'zhihu_global': ('engines_builders_batch10', '_build_zhihu_global_engine'),
    'zhihu_questions': ('engines_builders_batch10', '_build_zhihu_questions_engine'),
    'zhihu_kb': ('engines_builders_batch10', '_build_zhihu_kb_engine'),
    'zhihu_user': ('engines_builders_cn', '_build_zhihu_user_engine'),
    'fred': ('engines_builders_data_macro', '_build_fred_engine'),
    'so': ('engines_builders_batch12', '_build_so_engine'),
    'shenma': ('engines_builders_batch12', '_build_shenma_engine'),
    'fx_rate': ('engines_builders_data_macro', '_build_fx_rate_engine'),
    'worldbank': ('engines_builders_data_macro', '_build_worldbank_engine'),
    'nbs_stats': ('engines_builders_data_macro', '_build_nbs_stats_engine'),
    'pubchem': ('engines_builders_science', '_build_pubchem_engine'),
    'eurostat': ('engines_builders_data_macro', '_build_eurostat_engine'),
    'gbif': ('engines_builders_science', '_build_gbif_engine'),
    'rfc_editor': ('engines_builders_data', '_build_rfc_editor_engine'),
    'uniprot': ('engines_builders_science', '_build_uniprot_engine'),
    'rcsb_pdb': ('engines_builders_science', '_build_rcsb_pdb_engine'),
    'courtlistener': ('engines_builders_archive', '_build_courtlistener_engine'),
    'gutenberg': ('engines_builders_archive', '_build_gutenberg_engine'),
    'wayback_cdx': ('engines_builders_archive', '_build_wayback_cdx_engine'),
    'usgs': ('engines_builders_science', '_build_usgs_engine'),
    'free_dictionary': ('engines_builders_data', '_build_free_dictionary_engine'),
    'baidu_baike': ('engines_builders_data', '_build_baidu_baike_engine'),
    'pypi': ('engines_builders_data', '_build_pypi_engine'),
    'openfda': ('engines_builders_science', '_build_openfda_engine'),
    'juejin': ('engines_builders_data', '_build_juejin_engine'),
    'models_dev': ('engines_builders_data', '_build_models_dev_engine'),
    'finviz': ('engines_builders_finance', '_build_finviz_engine'),
    'yahoo_finance': ('engines_builders_batch13', '_build_yahoo_finance_engine'),
    'sec_companyfacts': ('engines_builders_batch13', '_build_sec_companyfacts_engine'),
    'frankfurter': ('engines_builders_batch13', '_build_frankfurter_engine'),
    'hkex': ('engines_builders_batch14', '_build_hkex_engine'),
    'shfe': ('engines_builders_batch14', '_build_shfe_engine'),
    'cfets': ('engines_builders_batch14', '_build_cfets_engine'),
    'defillama': ('engines_builders_batch14', '_build_defillama_engine'),
    'yuanbao': ('engines_builders_batch15', '_build_yuanbao_engine'),
    'seeking_alpha': ('engines_builders_finance', '_build_seeking_alpha_engine'),
    'qweather': ('engines_builders_data', '_build_qweather_engine'),
    'wenshu': ('engines_builders_archive', '_build_wenshu_engine'),
    'jin10': ('engines_builders_finance', '_build_jin10_engine'),
    'octen': ('engines_builders_data', '_build_octen_engine'),
    'bocha': ('engines_builders_cn', '_build_bocha_engine'),
    'parallel': ('engines_builders_search', '_build_parallel_engine'),
    'parallel_free': ('engines_builders_search', '_build_parallel_free_engine'),
    'seltz': ('engines_builders_search', '_build_seltz_engine'),
    'contextdev': ('engines_builders_search', '_build_contextdev_engine'),
    'you': ('engines_builders_search', '_build_you_engine'),
    'bocha_ai': ('engines_builders_cn', '_build_bocha_ai_engine'),
    'imdb': ('engines_builders_media', '_build_imdb_engine'),
    'thesportsdb': ('engines_builders_media', '_build_thesportsdb_engine'),
    'itunes': ('engines_builders_media', '_build_itunes_engine'),
    'opencorporates': ('engines_builders_finance', '_build_opencorporates_engine'),
    'google_patents': ('engines_builders_archive', '_build_google_patents_engine'),
    'marginalia': ('engines_builders_data', '_build_marginalia_engine'),
    'wiby': ('engines_builders_data', '_build_wiby_engine'),
    'rss_feed': ('engines_builders_feeds', '_build_rss_feed_engine'),
    'ndl': ('engines_builders_intl', '_build_ndl_engine'),
    'kor_law': ('engines_builders_intl', '_build_kor_law_engine'),
    'hatena_bookmark': ('engines_builders_intl', '_build_hatena_bookmark_engine'),
    'dnb': ('engines_builders_intl', '_build_dnb_engine'),
    'open_meteo': ('engines_builders_intl', '_build_open_meteo_engine'),
    'open_meteo_aq': ('engines_builders_intl', '_build_open_meteo_aq_engine'),
    'opencitations': ('engines_builders_science', '_build_opencitations_engine'),
    'searchmysite': ('engines_builders_intl', '_build_searchmysite_engine'),
    'lieu': ('engines_builders_intl', '_build_lieu_engine'),
    'opensky': ('engines_builders_intl', '_build_opensky_engine'),
    'electricity_maps': ('engines_builders_intl', '_build_electricity_maps_engine'),
    'tencent_kline': ('engines_builders_intl', '_build_tencent_kline_engine'),
    'qq_music': ('engines_builders_intl', '_build_qq_music_engine'),
    'who_don': ('engines_builders_batch9', '_build_who_don_engine'),
    'who_gho': ('engines_builders_batch9', '_build_who_gho_engine'),
    'pubmed': ('engines_builders_batch9', '_build_pubmed_engine'),
    'core': ('engines_builders_batch9', '_build_core_engine'),
    'gdacs': ('engines_builders_batch9', '_build_gdacs_engine'),
    'obis': ('engines_builders_batch9', '_build_obis_engine'),
    'worms': ('engines_builders_batch9', '_build_worms_engine'),
    'energy_charts': ('engines_builders_batch9', '_build_energy_charts_engine'),
    'jolpica': ('engines_builders_batch9', '_build_jolpica_engine'),
    'openf1': ('engines_builders_batch9', '_build_openf1_engine'),
    'openligadb': ('engines_builders_batch9', '_build_openligadb_engine'),
    'wikimedia_commons': ('engines_builders_batch11', '_build_wikimedia_commons_engine'),
    'listenbrainz': ('engines_builders_batch9', '_build_listenbrainz_engine'),
    'egov_law': ('engines_builders_batch9', '_build_egov_law_engine'),
    'k10plus': ('engines_builders_batch9', '_build_k10plus_engine'),
    'ror': ('engines_builders_batch9', '_build_ror_engine'),
    'noaa_swpc': ('engines_builders_batch9', '_build_noaa_swpc_engine'),
    'satnogs': ('engines_builders_batch9', '_build_satnogs_engine'),
    'tle_mirror': ('engines_builders_batch9', '_build_tle_mirror_engine'),
    'nhtsa_vpic': ('engines_builders_batch9', '_build_nhtsa_vpic_engine'),
    'anilist': ('engines_builders_media', '_build_anilist_engine'),
    'nhtsa_recalls': ('engines_builders_batch9', '_build_nhtsa_recalls_engine'),
}
_FUNC_TO_MOD: dict[str, tuple[str, str]] = {fn: (mod, fn) for mod, fn in _BUILDER_SPECS.values() if mod != "__self__"}
def __getattr__(name: str):
    target = _FUNC_TO_MOD.get(name)
    if target is not None:
        val = getattr(_importlib.import_module(target[0]), target[1]); globals()[name] = val; return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
class _LazyBuilderDict(dict):
    """按需导入 builder 的字典，消除 import engines 时的 25 模块全量加载。"""
    def __init__(self, specs: dict[str, tuple[str, str]]):
        super().__init__(); self._specs = dict(specs)
    def _resolve(self, key: str):
        if super().__contains__(key): return super().__getitem__(key)
        spec = self._specs.get(key)
        if spec is None: raise KeyError(key)
        mod_name, fn_name = spec; fn = globals()[fn_name] if mod_name == "__self__" else getattr(_importlib.import_module(mod_name), fn_name); super().__setitem__(key, fn); return fn
    def __contains__(self, key): return super().__contains__(key) or key in self._specs
    def __getitem__(self, key): return self._resolve(key)
    def get(self, key, default=None):
        try:
            return self._resolve(key)
        except KeyError:
            return default
    def __setitem__(self, key, value):
        self._specs.pop(key, None); super().__setitem__(key, value)
    def __len__(self): return len(self._specs | dict.fromkeys(super().keys()))
    def __iter__(self):
        seen = set(self._specs)
        yield from self._specs
        for k in super().keys():
            if k not in seen: yield k
    def keys(self): return list(self.__iter__())
    def items(self): return [(k, self._resolve(k)) for k in self]
    def values(self): return [self._resolve(k) for k in self]
_BUILDERS: dict[str, Any] = _LazyBuilderDict(_BUILDER_SPECS)
_SEMANTIC_ENGINES = frozenset({"byted", "bocha", "anysearch", "tavily", "tavily_free", "exa", "octen", "uapi", "searxng", "parallel", "parallel_free", "you", "bocha_ai", "keenable", "keenable_free", "contextdev", "seltz", "yuanbao", "firecrawl"})
_ENTITY_QUERY_ENGINES = frozenset({"wikidata", "thesportsdb", "local_openstreetmap"})
_ENCYCLOPEDIA_QUERY_ENGINES = frozenset({"wikipedia", "zh_wikipedia", "baidu_baike"})
_ENTITY_Q_PREFIX_RE = re.compile(r"(?i)^\s*(where\s+(is|are|was|were)|where'?s|who\s+(is|are|was)|who'?s" r"|what\s+(is|are)|when\s+(was|is|did)|which\s+\w+\s+(is|was)|how\s+much\s+(is|are)" r"|哪里|在哪[里儿]?|是谁?|是什么|什么时候|哪一[个国年])\s*")
_ENTITY_ATTR_RE = re.compile(
    r"(?i)\b(founding year|founded|established|headquarters?|located( in)?"
    r"|population|capital|address|club|team|stadium|league|album|discography"
    r"|song|movie|film|director|cast|price|pricing|cost|reviews?|tutorial"
    r"|guide|download|official|comparison|salary|hiring"
    r"|revenue|earnings|market cap|market value|net profit|lifespan"
    r"|feeding|breeding|ingredients|efficacy|dosage|side effects)\b",
)
_ENTITY_ATTR_TAILS = (
    "成立年份", "官方价格", "市场规模", "成立", "创立", "創立", "总部", "總部",
    "位置", "球队", "球隊", "俱乐部", "俱樂部", "职能", "職能", "职责", "職責",
    "专辑", "專輯", "歌曲", "电影", "電影", "导演", "導演", "主演",
    "多少钱", "多少字", "怎么选", "怎么样", "价格", "價格", "全书", "字数",
    "万字", "评测", "对比", "推荐", "官网", "官方", "下载", "教程", "指南",
    "简介", "招聘", "岗位",
    "净利润", "营收", "市值", "年报", "季报", "财报", "寿命",
    "怎么养", "饲养", "繁殖", "成分", "功效", "用法", "用量", "副作用",
)
_TRAILING_YEAR_RE = re.compile(r"\s+(?:19\d\d|20[0-3]\d)\s*$")
def _entity_core_query(query: str) -> str:
    raw = (query or "").strip(); q = _ENTITY_Q_PREFIX_RE.sub(" ", raw); q = re.sub(r"(?i)(在哪里|在哪|哪儿|哪里|是什么|是谁|什么时候|有哪些)\s*[?？]?\s*$", " ", q); q = _ENTITY_ATTR_RE.sub(" ", q); q = re.sub(r"\s+", " ", q).strip(); changed = True
    while changed:
        changed = False
        for tail in _ENTITY_ATTR_TAILS:
            if q.endswith(tail) and len(q) > len(tail) + 1:
                q = q[:-len(tail)].strip()
                changed = True; break
        if not changed and q.endswith("的") and len(q) > 3:
            q = q[:-1].strip()
            changed = True
        if not changed:
            ym = _TRAILING_YEAR_RE.search(q)
            if ym and ym.start() >= 2 and not q[:ym.start()].strip().isdigit():
                q = q[:ym.start()].strip()
                changed = True
    q = re.sub(r"[?？:：，,]+", " ", q)
    q = re.sub(r"\s+", " ", q).strip(); return q or raw
_engine_registry: dict[str, Any] = {}
_engine_specs: dict[str, dict[str, Any]] = {}
_engine_registry_loaded = False
_registry_stamp: float | None = None
class _LazyEngineRegistry(dict):
    """按需实例化单个引擎闭包，避免冷启动一次构建全部引擎。"""
    def __init__(self, specs: dict[str, dict[str, Any]]):
        super().__init__(); self._specs = specs
    def _build(self, name: str):
        if super().__contains__(name): return super().__getitem__(name)
        spec = self._specs.get(name)
        if spec is None: raise KeyError(name)
        builder = _BUILDERS.get(spec.get("type", "cli"))
        if builder is None: raise KeyError(name)
        fn = builder(spec); super().__setitem__(name, fn); return fn
    def __contains__(self, key): return super().__contains__(key) or key in self._specs
    def __getitem__(self, key): return self._build(key)
    def get(self, key, default=None):
        try:
            return self._build(key)
        except KeyError:
            return default
    def __setitem__(self, key, value): super().__setitem__(key, value)
    def __len__(self): return len(self._specs | dict.fromkeys(super().keys()))
    def __iter__(self):
        seen = set(self._specs)
        yield from self._specs
        for k in super().keys():
            if k not in seen: yield k
    def keys(self): return list(self.__iter__())
    def items(self): return [(k, self._build(k)) for k in self]
    def values(self): return [self._build(k) for k in self]
def _load_registry():
    global _engine_registry, _engine_specs, _engine_registry_loaded, _registry_stamp
    if _engine_registry_loaded: return
    cfg = load_config(); engines = get_engines(cfg)
    valid_specs: dict[str, dict[str, Any]] = {}
    for name, raw_spec in engines.items():
        spec = dict(raw_spec); spec["_name"] = name
        if name == "local_search": spec["type"] = "local_search"
        if name == "anysearch" and spec.get("type", "cli") not in _BUILDERS: spec["type"] = "anysearch"
        if spec.get("type", "cli") in _BUILDERS: valid_specs[name] = spec
        else:
            logger.warning(f"未知引擎类型: {spec.get('type')} (引擎 {name})")
    _engine_registry = _LazyEngineRegistry(valid_specs); _engine_specs = engines; _engine_registry_loaded = True
    try:
        from config import config_stamp
        _registry_stamp = config_stamp()
    except ImportError:
        _registry_stamp = None
def get_registry() -> dict[str, Any]:
    """引擎注册表。config 变更（综合 mtime 指纹）时自动重建——"""
    global _engine_registry, _engine_specs, _engine_registry_loaded, _registry_stamp
    try:
        from config import config_stamp
        stamp = config_stamp()
    except ImportError:
        stamp = _registry_stamp
    if _engine_registry_loaded and _registry_stamp is not None and stamp != _registry_stamp:
        logger.info("config 变更 → 重建引擎注册表"); _engine_registry = {}; _engine_specs = {}; _engine_registry_loaded = False
    _load_registry(); return _engine_registry
def get_engine_spec(name: str) -> dict[str, Any] | None:
    """返回引擎原始声明（spec），无此引擎返回 None。"""
    get_registry()  # 触发热重建检查，保持侧表与注册表同步
    return _engine_specs.get(name)
def available_engines(routable_only: bool = False) -> list[str]:
    """可实例化的引擎名（有 builder）。"""
    names = sorted(get_registry().keys())
    if not routable_only: return names
    try:
        from engine_status import list_routable_engine_ids
        routable = set(list_routable_engine_ids()); return [n for n in names if n in routable]
    except Exception:
        return names
_NUM_BUCKETS = (10, 20, 50, 100)
def _free_engine(engine: str) -> bool:
    try:
        from config import cost_tier_of
        return cost_tier_of(engine) == "free"
    except Exception:
        return False
def bucket_n(engine: str, n: int) -> int:
    """免费引擎：n 向上 snap 到缓存友好桶（≤100）；付费引擎原样。"""
    n = max(1, min(int(n), 100))
    if not _free_engine(engine): return n
    for b in _NUM_BUCKETS:
        if n <= b: return b
    return 100
def _call_key(query: str, engine: str, n: int, kwargs: dict[str, Any], *, timeout: float | None = None, depth: str = "fast", mode: str = "fast") -> str:
    import json as _json
    try:
        params = _json.dumps(kwargs, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        params = str(sorted(kwargs.items()))
    if timeout is None or isinstance(timeout, bool): to_seg = str(timeout)
    elif isinstance(timeout, (int, float)): to_seg = f"{float(timeout):g}"
    else:
        to_seg = str(timeout)
    return f"{engine}|{n}|{query}|{params}|{depth}|{mode}|{to_seg}"
def search(query: str, engine: str, n: int = 5, timeout: float = 8, depth: str = "fast", mode: str = "fast", **kwargs) -> list[dict[str, Any]]:
    """统一引擎调用入口；失败返回空 list，不抛异常。kwargs 透传到引擎 builder（如 since/until 时间窗）。

    例外：效果策略拒绝抛 EffectDenied（BaseException）——它不可被 except Exception 吞掉，
    必须由调用边界显式接住并转成可见结局（见 engine_dispatch._run_one）。
    """
    from effect_policy import check_effect
    from effect_stamp import effect_of
    check_effect(effect_of(get_engine_spec(engine) or {}), op=f"engine:{engine}")
    registry = get_registry(); fn = registry.get(engine)
    if not fn:
        _warn_unknown_engine(engine); return []
    video_only = bool(kwargs.pop("video_only", False))
    # 是否补 site: 只看原始查询；拼接必须放在结构化剥离之后——parallel_free 属
    # _SEMANTIC_ENGINES，strip_structured 会把刚拼上的 site:youtube.com 当结构化
    # 字段剥掉，--video 模式的站点限定因此静默失效。
    _had_site = "site:" in query.lower()
    if engine in _SEMANTIC_ENGINES: query = strip_structured(query)
    elif engine in _ENTITY_QUERY_ENGINES or engine in _ENCYCLOPEDIA_QUERY_ENGINES: query = _entity_core_query(query)
    if video_only and engine == "parallel_free" and not _had_site: query = f"{query} site:youtube.com"
    eff_n = bucket_n(engine, n); spec_to = (_engine_specs or {}).get(engine) or {}; st = spec_to.get("timeout") if isinstance(spec_to, dict) else None; call_to = timeout
    if mode != "deep" and isinstance(st, (int, float)) and 0 < st < timeout: call_to = float(st)
    key = _call_key(query, engine, eff_n, kwargs, timeout=call_to, depth=depth, mode=mode)
    from search_outcome import is_search_outcome
    def _execute() -> list[dict[str, Any]]:
        t0 = time.time()
        try:
            from engine_budget import bind_budget
            _budget = bind_budget(call_to)
        except ImportError:  # pragma: no cover - 模块缺失时不阻断引擎调用
            _budget = contextlib.nullcontext()
        with _budget: results = _call_engine(fn, query, eff_n, call_to, depth, mode, kwargs, engine)
        elapsed = time.time() - t0
        if is_search_outcome(results):
            for r in results["items"]:
                if isinstance(r, dict):
                    r["_engine"] = engine; r["_elapsed"] = round(elapsed, 3)
            return results
        if results and isinstance(results, list):
            for r in results:
                if isinstance(r, dict) and "error" not in r:
                    r["_engine"] = engine; r["_elapsed"] = round(elapsed, 3)
        return results if (isinstance(results, list) or is_search_outcome(results)) else []
    def _call_engine(fn, query, eff_n, call_to, depth, mode, kwargs, engine) -> list[dict[str, Any]]:
        try:
            results = fn(query, eff_n, call_to, depth=depth, mode=mode, **kwargs)
        except Exception as e:
            _retry_simple = False
            if isinstance(e, TypeError):
                try:
                    sig = inspect.signature(fn); params = list(sig.parameters.keys())
                    _retry_simple = not ("depth" in params or "mode" in params or "kwargs" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for _, p in sig.parameters.items()))
                except (ValueError, TypeError):
                    _retry_simple = False
            if _retry_simple:
                try:
                    results = fn(query, eff_n, call_to)
                except Exception as e2:
                    logger.error(f"引擎 {engine} 回退失败: {type(e2).__name__}: {e2}")
                    results = []
            else:
                logger.error(f"引擎 {engine} 异常: {type(e).__name__}: {e}")
                results = []
        return results if (isinstance(results, list) or is_search_outcome(results)) else []
    try:
        results = engine_coalescer().run(key, _execute)
    except Exception:
        results = []
    results = results or []
    try:
        from serp_kill_log import serp_guard_apply
        results = serp_guard_apply(engine, query, results)
    except ImportError:
        pass
    return results
def _cli():
    import argparse
    parser = argparse.ArgumentParser(description="引擎适配层调试"); parser.add_argument("query", nargs="?"); parser.add_argument("--engine", "-e", default="anysearch"); parser.add_argument("-n", type=int, default=5)
    parser.add_argument("--timeout", "-t", type=float, default=8); parser.add_argument("--list", action="store_true"); args = parser.parse_args()
    if args.list:
        print(dumps(available_engines())); return
    if not args.query: parser.error("必须提供 query")
    print(dumps(search(args.query, args.engine, args.n, args.timeout)))
if __name__ == "__main__": _cli()
