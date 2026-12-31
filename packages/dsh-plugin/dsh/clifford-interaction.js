/**
 * clifford-interaction.js — CliffordNet 几何代数多轨与子智能体交互引擎 v2（与 Python v2 对等，零依赖）。
 *
 * 论文 CliffordNet (arXiv:2601.06793v2)：
 * - 双尺度上下文 C = ΔH + β·C_glo（λ=1 Differential Mode）与 Hybrid 场；
 * - 稀疏移位几何积 Eq.11：D_s = SiLU(H⊙T_s(C))，W_s = H⊙T_s(C) - T_s(H)⊙C（严格反对称，带方向力矩）；
 *   解耦 S_dot / S_wedge（§6 Decoupled Sampling）与 inner-only 消融（Table 4）；
 * - GGR Eq.13 门控 sigmoid 计算 ggrDensity，真实参与上下文包与综合简报锚点排序；
 * - 四维口径（metric/unit/period/basis）数值冲突 + 否定感知极性冲突 + 补漏口径说明消解闭环。
 */

import { cleanQueryTerms, normalizeRole, rolePromptDirective, roleForTrack } from "./clifford-team.js"

const DEFAULT_COHERENCE_MAX = 0.68
const DEFAULT_GLOBAL_BETA = 0.5
const NUMERIC_DIVERGENCE = 0.25
const RING_DIM = 64

const STOPWORDS = new Set([
  "is", "in", "on", "of", "to", "by", "as", "at", "an", "be", "or", "it", "we", "do", "no", "so", "up", "if",
  "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "have", "has", "had", "not", "but",
  "can", "will", "about", "into", "more", "than", "also", "been", "being", "its", "their", "they", "them", "which",
  "when", "what", "where", "who", "how", "why", "all", "any", "each", "other", "some", "such", "only", "very",
  "just", "over", "under", "between", "after", "before", "during", "through", "using", "used", "based",
  "http", "https", "www", "com", "org", "net", "html", "pdf", "news", "report", "source", "s",
  "的", "了", "在", "是", "和", "与", "及", "对", "为", "中", "上", "下", "有", "不", "也", "就", "都", "而",
  "被", "将", "把", "等", "于", "或", "但", "并", "以", "由", "从", "到", "可", "能", "会", "这", "那", "其",
  "我们", "他们", "通过", "进行", "相关", "主要", "包括", "显示", "表示", "指出", "认为",
])

const STOP_CHARS = new Set("的了在是和与及对为中上有不也就都而被将等或但并以为从到可能这那我其".split(""))
const LATIN_RE = /[a-z][a-z0-9_+-]{1,24}/g
const CJK_SEQ_RE = /[\u4e00-\u9fff]+/g
const CJK_CHAR_RE = /[\u4e00-\u9fff]/g

const NUM_RE = /(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![\d.])(?:\s*)(亿美元|亿美金|亿元|亿人民币|万元|万人民币|万亿|个百分点|百万吨|万吨|吨|元|亿|万|千|倍|%|％|GWh|MWh|kWh|Wh|GW|MW|ms|毫秒|分钟|小时|秒|年|个|家|款|billion|million|bn|mn|tps|fps|tok\/s)?/gi
const YEAR_FULL_RE = /(?<![\d.])((?:19|20)\d{2})\s*年?/
const NEG_CUE_RE = /(并未|并非|未获|未能|尚未|没有|没|未|不|无|难以|否认|not\b|never\b|without\b|fail(?:ed|s)?\s+to)/i
const POS_POL_RE = /(领先|增长|上升|突破|优于|高于|支持|证实|成立|通过|盈利|正向|推荐|达标|落地|量产成功|outperform|surpass|increase|growth|higher|confirmed|verified|beats|superior|profitab|succeed)/gi
const NEG_POL_RE = /(下滑|下降|衰退|失败|落后|低于|驳斥|证伪|亏损|风险|不足|缺陷|推迟|延期|受阻|不及预期|decline|decrease|drop|fail|lower|refute|falsif|loss|risk|delay|setback)/gi

const METRIC_TERMS = {
  gross_margin: ["毛利率", "gross margin"],
  net_margin: ["净利率", "net margin"],
  operating_margin: ["营业利润率", "operating margin"],
  revenue: ["营收", "营业收入", "销售额", "revenue"],
  net_profit: ["净利润", "归母净利", "净利", "net profit", "net income"],
  market_size: ["市场规模", "市场空间", "market size"],
  market_share: ["市场份额", "市占率", "market share"],
  penetration: ["渗透率", "penetration"],
  growth_rate: ["同比增速", "同比增长", "增速", "cagr", "yoy", "growth rate"],
  capacity: ["产能", "capacity"],
  shipment: ["出货量", "交付量", "销量", "shipment", "deliveries"],
  cost: ["成本", "cost"], price: ["价格", "单价", "售价", "报价", "price"], yield: ["良率", "yield"],
  latency: ["延迟", "延时", "时延", "latency"], throughput: ["吞吐量", "吞吐", "throughput"],
  accuracy: ["准确率", "精度", "top-1", "accuracy"], params: ["参数量", "参数规模", "parameters", "params"],
  energy_density: ["能量密度", "energy density"], cycle_life: ["循环寿命", "cycle life"],
  capex: ["资本开支", "资本支出", "capex", "投资金额", "投资额"], funding: ["融资", "估值", "funding", "valuation"],
}
const ALL_METRIC_WORDS = new Set(Object.values(METRIC_TERMS).flat().filter(w => /[\u4e00-\u9fff]/.test(w)))

const UNIT_MAP = new Map([
  ["%", ["pct", 1]], ["％", ["pct", 1]], ["个百分点", ["pct", 1]], ["倍", ["ratio", 1]],
  ["gwh", ["energy_mwh", 1000]], ["mwh", ["energy_mwh", 1]], ["kwh", ["energy_kwh", 1]], ["wh", ["energy_kwh", 0.001]],
  ["gw", ["power_mw", 1000]], ["mw", ["power_mw", 1]],
  ["ms", ["time_ms", 1]], ["毫秒", ["time_ms", 1]], ["秒", ["time_ms", 1000]],
  ["分钟", ["time_min", 1]], ["小时", ["time_hr", 1]],
  ["tps", ["rate_tps", 1]], ["fps", ["rate_tps", 1]], ["tok/s", ["rate_tps", 1]],
  ["吨", ["mass_ton", 1]], ["万吨", ["mass_ton", 1e4]], ["百万吨", ["mass_ton", 1e6]],
])

const FORECAST_CUES = ["预计", "预测", "有望达", "有望达到", "预期将达", "forecast", "predict", "projected", "expected to"]
const CONTRAST_DIMENSIONS = [
  { liquid: ["液态电池", "液态电芯", "液态锂电", "磷酸铁锂", "三元电池", "液态锂离子"], semi_solid: ["半固态"], all_solid: ["全固态", "固态电池", "固态电芯", "硫化物固态"] },
  { cell: ["电芯", "cell"], pack: ["电池包", "pack", "系统成本"], electrolyte: ["电解质", "硫化锂", "电解液"], material_bom: ["bom", "材料成本", "原料"] },
  { theoretical: ["理论", "theoretical", "实验室", "实验室级"], actual: ["实际", "量产", "出货", "市场均价"] },
]
const TARGET_CONDITIONAL_CUES = ["降到", "以下", "只有", "才能", "降至"]
function objectFacets(text) {
  const low = String(text || "").toLowerCase()
  const facets = {}
  CONTRAST_DIMENSIONS.forEach((dim, idx) => {
    const matched = Object.entries(dim).filter(([, terms]) => terms.some(t => low.includes(t))).map(([k]) => k)
    if (matched.length === 1) facets["d" + idx] = matched[0]
  })
  return facets
}
function facetsCompatible(fa, fb) {
  return Object.entries(fa || {}).every(([k, v]) => fb[k] === undefined || fb[k] === v)
}
const TARGET_CUES = ["目标", "规划", "计划", "target", "plan to", "aim to"]

function round4(x) { return Number((Number.isFinite(x) ? x : 0).toFixed(4)) }

function fnv1a(str) {
  let h = 0x811c9dc5
  const bytes = new TextEncoder().encode(String(str))
  for (const b of bytes) {
    h ^= b
    h = Math.imul(h, 0x01000193) >>> 0
  }
  return h >>> 0
}

function stem(w) {
  if (w.length > 4 && w.endsWith("ies")) return w.slice(0, -3) + "y"
  if (w.length > 5 && w.endsWith("ing")) return w.slice(0, -3)
  if (w.length > 3 && w.endsWith("s") && !w.endsWith("ss")) return w.slice(0, -1)
  return w
}

export function tokenize(text) {
  if (!text) return []
  const str = String(text)
  const low = str.toLowerCase()
  const tokens = []
  for (const m of low.matchAll(LATIN_RE)) {
    const s = stem(m[0])
    if (!STOPWORDS.has(s) && !STOPWORDS.has(m[0])) tokens.push(s)
  }
  for (const m of str.matchAll(CJK_SEQ_RE)) {
    const seq = m[0]
    if (seq.length >= 2 && seq.length <= 6 && !STOPWORDS.has(seq)) tokens.push(seq)
    for (let i = 0; i < seq.length - 1; i += 1) {
      const bg = seq.slice(i, i + 2)
      if (!STOPWORDS.has(bg)) tokens.push(bg)
    }
  }
  return tokens
}

function toMap(v) {
  if (!v) return new Map()
  if (v instanceof Map) return v
  return new Map(Object.entries(v))
}

function dot(u, v) {
  if (!u || !v || !u.size || !v.size) return 0
  const [s, b] = u.size <= v.size ? [u, v] : [v, u]
  let acc = 0
  for (const [k, val] of s) { const bv = b.get(k); if (bv !== undefined) acc += val * bv }
  return acc
}

function norm(u) { let a = 0; for (const v of u.values()) a += v * v; return Math.sqrt(a) }
function normalizeVec(u) {
  const n = norm(u)
  if (n <= 1e-12) return new Map()
  const out = new Map()
  for (const [k, v] of u) out.set(k, v / n)
  return out
}
function addScaled(a, b, scaleB = 1) {
  const out = new Map(a)
  for (const [k, v] of b) {
    const nv = (out.get(k) || 0) + v * scaleB
    if (Math.abs(nv) > 1e-12) out.set(k, nv); else out.delete(k)
  }
  return out
}

function contentChars(text) {
  const out = new Set()
  for (const ch of (String(text || "").match(CJK_CHAR_RE) || [])) if (!STOP_CHARS.has(ch)) out.add(ch)
  return out
}

function outcomeTrackId(outcome, idx) {
  return String(outcome?.track?.id || outcome?.result?.trackId || outcome?.track_id || `track-${idx + 1}`)
}
function outcomeResult(outcome) {
  return outcome?.result && typeof outcome.result === "object" ? outcome.result : outcome
}
function isValidOutcome(o) {
  if (!o || o.error) return false
  const r = outcomeResult(o)
  return Boolean(r && ((r.sources && r.sources.length) || (r.findings && r.findings.length) || r.summary))
}
function trackText(rowIn) {
  // rowIn may be outcome or normalized row; deduplicate findings/claims, exclude summary boilerplate
  const r = rowIn?.track_id || rowIn?.sources || rowIn?.findings ? outcomeResult(rowIn) : outcomeResult(rowIn)
  const parts = []; const seen = []
  const add = (x) => {
    const s = String(x || "").trim()
    if (!s || seen.some(p => p.includes(s))) return
    seen.push(s); parts.push(s)
  }
  for (const f of (r?.findings || [])) add(f)
  for (const s of (r?.sources || [])) {
    if (!s || typeof s !== "object") continue
    if (s.claim) add(s.claim)
    else { add(s.title); add(s.excerpt) }
  }
  if (!parts.length && r?.summary) add(r.summary)
  return parts.join(" ")
}
function sourceText(s) {
  if (!s || typeof s !== "object") return ""
  return [s.title, s.claim, s.excerpt].filter(Boolean).map(String).join(" ")
}

function buildTfIdf(texts) {
  const n = texts.length
  if (!n) return { vecs: [], idf: new Map() }
  const tfs = []; const df = new Map()
  for (const t of texts) {
    const c = new Map()
    for (const tok of tokenize(t)) c.set(tok, (c.get(tok) || 0) + 1)
    tfs.push(c)
    for (const k of c.keys()) df.set(k, (df.get(k) || 0) + 1)
  }
  const idf = new Map()
  for (const [term, cnt] of df) idf.set(term, Math.log((n + 1) / (cnt + 1)) + 1)
  const vecs = tfs.map(c => {
    const raw = new Map(); let sumSq = 0
    for (const [term, cnt] of c) { const w = (1 + Math.log(cnt)) * (idf.get(term) || 1); raw.set(term, w); sumSq += w * w }
    const nrm = Math.sqrt(sumSq)
    if (nrm <= 1e-12) return new Map()
    const out = new Map()
    for (const [k, v] of raw) out.set(k, v / nrm)
    return out
  })
  return { vecs, idf }
}
function vectorizeWithIdf(text, idf) {
  const t = new Map()
  for (const tok of tokenize(text)) t.set(tok, (t.get(tok) || 0) + 1)
  if (!t.size) return new Map()
  const defaultIdf = Math.log(2) + 1
  const raw = new Map(); let sumSq = 0
  for (const [k, c] of t) { const w = (1 + Math.log(c)) * (idf.get(k) ?? defaultIdf); raw.set(k, w); sumSq += w * w }
  const nrm = Math.sqrt(sumSq)
  const out = new Map()
  if (nrm > 1e-12) for (const [k, v] of raw) out.set(k, v / nrm)
  return out
}

function projectRing(vec, dim = RING_DIM) {
  const ring = new Array(dim).fill(0)
  for (const [term, val] of vec) ring[fnv1a(term) % dim] += val
  let sumSq = 0; for (const x of ring) sumSq += x * x
  const n = Math.sqrt(sumSq)
  return n > 1e-12 ? ring.map(x => x / n) : ring
}
function roll(arr, s) {
  const d = arr.length
  return Array.from({ length: d }, (_, i) => arr[(i + s) % d])
}
export function silu(x) {
  if (x < -20) return x * Math.exp(x)
  if (x > 20) return x
  return x / (1 + Math.exp(-x))
}
function shiftedComponents(hRing, cRing, shifts) {
  const d = hRing.length
  const dots = []; const wedges = []
  for (const s of shifts) {
    const cr = roll(cRing, s), hr = roll(hRing, s)
    for (let i = 0; i < d; i += 1) {
      const prod = hRing[i] * cr[i]
      dots.push(silu(prod))
      wedges.push(prod - cRing[i] * hr[i])
    }
  }
  return [dots, wedges]
}

export function cliffordGeometricProduct(uIn, vIn, options = {}) {
  const topK = Number.isFinite(options.topK) ? options.topK : 5
  const shifts = Array.isArray(options.shifts) && options.shifts.length ? options.shifts : [1, 2, 4]
  const u = toMap(uIn), v = toMap(vIn)
  const alignedScores = []
  for (const [k, uv] of u) { const vv = v.get(k); if (vv !== undefined) alignedScores.push([k, uv * vv]) }
  alignedScores.sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
  const coh = Math.max(0, Math.min(1, dot(u, v)))
  const uPerp = [...u.entries()].map(([k, uv]) => [k, uv - coh * (v.get(k) || 0)]).sort((a, b) => b[1] - a[1])
  const vPerp = [...v.entries()].map(([k, vv]) => [k, vv - coh * (u.get(k) || 0)]).sort((a, b) => b[1] - a[1])

  if (!u.size || !v.size) {
    return {
      coherence: round4(coh), wedgeNorm: (u.size || v.size) ? 1 : 0, wedgeTorque: 0,
      alignedTerms: alignedScores.slice(0, topK).map(x => x[0]),
      uOrthogonalTerms: [...u.entries()].sort((a, b) => b[1] - a[1]).slice(0, topK).map(x => x[0]),
      vOrthogonalTerms: [...v.entries()].sort((a, b) => b[1] - a[1]).slice(0, topK).map(x => x[0]),
    }
  }
  const [, wUv] = shiftedComponents(projectRing(u), projectRing(v), shifts)
  const wn = Math.sqrt(wUv.reduce((s, x) => s + x * x, 0) / Math.max(1, wUv.length))
  let uOnly = 0, vOnly = 0
  for (const [, val] of uPerp) uOnly += Math.max(0, val) ** 2
  for (const [, val] of vPerp) vOnly += Math.max(0, val) ** 2
  const torque = (Math.sqrt(uOnly) - Math.sqrt(vOnly)) / (Math.sqrt(uOnly) + Math.sqrt(vOnly) + 1e-9)
  return {
    coherence: round4(coh),
    wedgeNorm: round4(Math.min(1, wn * 8)),
    wedgeTorque: round4(torque),
    alignedTerms: alignedScores.slice(0, topK).map(x => x[0]),
    uOrthogonalTerms: uPerp.filter(x => x[1] > 0.05).slice(0, topK).map(x => x[0]),
    vOrthogonalTerms: vPerp.filter(x => x[1] > 0.05).slice(0, topK).map(x => x[0]),
  }
}

function extractPeriod(text) {
  const m = YEAR_FULL_RE.exec(text || "")
  return m ? m[1] : ""
}
function extractMetric(text) {
  const low = String(text || "").toLowerCase()
  for (const [canon, terms] of Object.entries(METRIC_TERMS)) {
    if (terms.some(t => low.includes(t))) return canon
  }
  return ""
}
function parseUnit(rawUnit, prefixSymbol, tail, comp = "") {
  const u = String(rawUnit || "").trim().toLowerCase()
  const tailLow = String(tail || "").slice(0, 10).toLowerCase()
  let cur = "cny"
  if (["$", "US$"].includes(prefixSymbol) || tailLow.includes("usd") || tail.includes("美元") || tail.includes("美金") || tail.slice(0, 3).includes("$")) cur = "usd"
  else if (tailLow.includes("eur") || tail.includes("欧元") || prefixSymbol.includes("€")) cur = "eur"
  if (comp) {
    const isAmount = ["万元", "万人民币", "亿元", "亿人民币"].includes(u)
    const scaleBase = ["万元", "万人民币", "万"].includes(u) ? 1e4 : (["亿元", "亿人民币", "亿"].includes(u) ? 1e8 : 1)
    if ((comp === "wh" || comp === "瓦时") && !isAmount) return [cur + "_per_wh", 1]
    if (["kwh", "mwh", "gwh"].includes(comp) && !isAmount) return [cur + "_per_" + comp, scaleBase]
    if (comp === "kg") return [cur + "_per_kg", scaleBase]
    if (comp === "吨") return [cur + "_per_ton", scaleBase]
  }
  if (u === "亿美元" || u === "亿美金") return ["usd", 1e8]
  if (u === "亿元" || u === "亿人民币") return cur === "usd" ? ["usd", 1e8] : ["cny", 1e8]
  if (u === "万元" || u === "万人民币") return cur === "usd" ? ["usd", 1e4] : ["cny", 1e4]
  if (u === "亿") return [cur, 1e8]
  if (u === "万") return [cur, 1e4]
  if (u === "万亿") return [cur, 1e12]
  if (u === "billion" || u === "bn") return [cur === "cny" ? "usd" : cur, 1e9]
  if (u === "million" || u === "mn") return [cur === "cny" ? "usd" : cur, 1e6]
  if (u === "元") return [cur, 1]
  if (u === "千") return ["count", 1e3]
  if (UNIT_MAP.has(u)) return UNIT_MAP.get(u)
  return null
}

function extractNumericClaims(row) {
  const claims = []
  const sources = row.sources || []
  const tid = String(row.track_id || row.trackId || "")
  sources.forEach((s, idx) => {
    if (!s || typeof s !== "object") return
    const title = String(s.title || "")
    const text = sourceText(s)
    if (!text) return
    const skey = String(s.key || `${tid}#src${idx + 1}`)
    for (const m of text.matchAll(NUM_RE)) {
      const mIdx = Number(m.index || 0)
      const rawNum = m[1].replace(/,/g, "")
      const frac = m[2] || ""
      const unit = (m[3] || "").trim()
      const val = Number(frac ? `${rawNum}.${frac}` : rawNum)
      if (!Number.isFinite(val)) continue
      if (unit === "年" && ((val >= 1900 && val <= 2099) || (val >= 20 && val <= 39))) continue
      const before = text.slice(Math.max(0, mIdx - 4), mIdx)
      const pm = before.match(/(US\$|\$|¥|￥|€)$/); const prefixSymbol = pm ? pm[1] : ""
      const tail = text.slice(mIdx + m[0].length, mIdx + m[0].length + 10)
      const prevCh = text[mIdx - 1] || ""
      const nextCh = text[mIdx + m[0].length] || ""
      if (["-", "~", "至", "—"].includes(prevCh) || ["-", "~", "至"].includes(nextCh)) continue
      const compM = tail.match(/^\s*\/\s*(Wh|kWh|MWh|GWh|kg|吨|瓦时|千瓦时)/i)
      const compKey = compM ? compM[1].toLowerCase() : ""
      const unitStrClean = unit + (compM ? "/" + compM[1] : "")
      const parsed = parseUnit(unit, prefixSymbol, tail, compKey)
      if (!parsed) continue
      const [unitFamily, scale] = /** @type {[string, number]} */ (parsed)
      const windowTxt = text.slice(Math.max(0, mIdx - 28), Math.min(text.length, mIdx + m[0].length + 22))
      const segBound = Math.max(...["。", "，", "；", "、", "（", "(", ",", ";"].map(ch => text.lastIndexOf(ch, mIdx - 1)))
      const leftWin = text.slice(Math.max(segBound + 1, mIdx - 20), mIdx)
      const rightWin = text.slice(mIdx + m[0].length, Math.min(text.length, mIdx + m[0].length + 10))
      const objLocal = (leftWin + unitStrClean + rightWin.split("，")[0]).toLowerCase()
      const metric = extractMetric(windowTxt) || extractMetric(title)
      const period = extractPeriod(windowTxt) || extractPeriod(title)
      const basis = (FORECAST_CUES.some(c => objLocal.includes(c)) || leftWin.includes("预计") || leftWin.includes("预测") || /(?:到|至|by)\s*20[2-9]\d\s*年/.test(leftWin))
        ? "forecast"
        : ((TARGET_CUES.some(c => objLocal.includes(c)) || TARGET_CONDITIONAL_CUES.slice(0, 4).some(c => rightWin.slice(0, 7).includes(c) || objLocal.includes(c)) || leftWin.includes("只有")) ? "target" : "actual")
      const objFacets = objectFacets(leftWin + " " + rightWin.slice(0, 4))
      const subjectPrefix = subjectPrefixOf(text, mIdx || 0)
      const ctxTokens = new Set(tokenize(windowTxt).filter(t => !/^\d+$/.test(t) && !ALL_METRIC_WORDS.has(t) && !["亿", "亿元", "万元", "年", "月", "日", "公司", "报告"].includes(t)))
      claims.push({
        track_id: tid, source_key: skey,
        raw: rawNum + (frac ? "." + frac : "") + unitStrClean,
        value: val * scale, unit_family: unitFamily, metric, period, basis, ctx_tokens: ctxTokens,
        window: windowTxt, subjectPrefix, obj_facets: objFacets,
      })
    }
  })
  return claims
}

function stancePolarity(text) {
  let pos = 0, neg = 0
  for (const sent of String(text || "").split(/[。！？!?；;\n]+/)) {
    if (!sent.trim()) continue
    const sPos0 = (sent.match(POS_POL_RE) || []).length
    const sNeg = (sent.match(NEG_POL_RE) || []).length
    let negatedPos = 0
    if (NEG_CUE_RE.test(sent)) {
      for (const m of sent.matchAll(new RegExp(POS_POL_RE.source, "gi"))) {
        const pre = sent.slice(Math.max(0, m.index - 5), m.index)
        if (NEG_CUE_RE.test(pre)) negatedPos += 1
      }
    }
    const sPos = Math.max(0, sPos0 - negatedPos)
    const totalNeg = sNeg + negatedPos
    if (sPos >= 1 && sPos > totalNeg) pos += 1
    else if (totalNeg >= 1 && totalNeg > sPos) neg += 1
  }
  return pos > neg ? 1 : (neg > pos ? -1 : 0)
}

function subjectPrefixOf(text, pos) {
  const parts = text.slice(Math.max(0, pos - 26), pos).split(/[，,。；;：:（）()（）]+/)
  let pre = (parts[parts.length - 1] || "").trim()
  pre = pre.replace(/(?:19|20)\d{2}\s*年?/g, "").replace(/ /g, "")
  pre = pre.replace(/(有望|预计|预测|达到|达|仅为|仅|高达|为|约|是|测算)$/, "")
  pre = pre.replace(/(推理)?(延迟|良率|毛利率|净利率|成本|价格|产能|出货量|营收|收入|市场规模|规模|精度|准确率|参数规模)$/, "")
  pre = pre.replace(/(业务|对象)$/, "")
  const m = pre.match(/(储能|动力电池|行业|市场|电池|电芯|成本|材料)/)
  if (m && m.index > 0) pre = pre.slice(0, m.index)
  if (["", "公司", "该", "其", "行业", "全球", "中国", "国内", "另一", "机构", "据机构", "分析师", "同行"].includes(pre)) return ""
  return pre.slice(0, 12)
}
function lcsLen(a, b) {
  if (!a || !b) return 0
  let prev = new Array(b.length + 1).fill(0), best = 0
  for (let i = 1; i <= a.length; i += 1) {
    const cur = new Array(b.length + 1).fill(0)
    for (let j = 1; j <= b.length; j += 1) if (a[i - 1] === b[j - 1]) { cur[j] = prev[j - 1] + 1; best = Math.max(best, cur[j]) }
    prev = cur
  }
  return best
}
const GENERIC_CTX_WORDS = new Set([
  "业务", "储能", "行业", "市场", "规模", "增长", "同比", "营收", "收入", "保持", "持续", "公司", "报告",
  "官方", "数据", "情况", "发展", "提升", "增加", "表现", "水平", "趋势", "达到", "仅", "高达", "电池",
  "电源", "动力", "系统", "产品", "技术", "全球", "中国", "亿元", "万元", "亿", "万", "元", "为", "是",
])
function subjectAnchors(winA, winB, prefixA = "", prefixB = "") {
  const pa = String(prefixA || "").trim(), pb = String(prefixB || "").trim()
  const genericPrefixes = ["", "公司", "实际", "全球", "中国", "该", "其", "另一机构", "机构", "行业", "分析师"]
  if (!genericPrefixes.includes(pa) && !genericPrefixes.includes(pb) && !pb.includes(pa) && !pa.includes(pb) && lcsLen(pa, pb) < 2) return []
  const toksA = new Set(tokenize(winA).filter(t => !GENERIC_CTX_WORDS.has(t) && !/^\d+年?$/.test(t)))
  const toksB = new Set(tokenize(winB).filter(t => !GENERIC_CTX_WORDS.has(t) && !/^\d+年?$/.test(t)))
  const shared = [...toksA].filter(t => toksB.has(t) && t.length >= 2 && !["为", "仅", "达", "约", "收", "务"].some(s => t.endsWith(s)) && !["年储", "能业"].includes(t)).sort((a, b) => b.length - a.length || a.localeCompare(b))
  if (pa && pb && (pb.includes(pa) || pa.includes(pb)) && shared.length) return shared
  const longShared = shared.filter(t => t.length >= 3 || /^[a-z][a-z0-9_+-]{3,}$/.test(t))
  if (longShared.length) return longShared
  const clean2 = shared.filter(t => t.length === 2 && !["为", "仅", "达", "约", "高", "低", "强", "快", "大", "多"].some(s => t.endsWith(s)))
  return clean2.length >= 2 ? clean2.slice(0, 3) : []
}

function detectPairTensions(rowA, rowB, gp, claimsA, claimsB) {
  const out = []
  const tidA = String(rowA.track_id || rowA.trackId || "")
  const tidB = String(rowB.track_id || rowB.trackId || "")
  outer: for (const ca of claimsA) {
    for (const cb of claimsB) {
      if (ca.unit_family !== cb.unit_family) continue
      if (ca.metric && cb.metric && ca.metric !== cb.metric) continue
      if (ca.period && cb.period && ca.period !== cb.period) continue
      if (ca.basis !== cb.basis) continue
      if (!facetsCompatible(ca.obj_facets, cb.obj_facets)) continue
      const strongShared = subjectAnchors(ca.window, cb.window, ca.subjectPrefix, cb.subjectPrefix)
      if (!strongShared.length) continue
      const shared = [...ca.ctx_tokens].filter(t => cb.ctx_tokens.has(t))
      const unionSize = new Set([...ca.ctx_tokens, ...cb.ctx_tokens]).size
      const jacc = shared.length / Math.max(1, unionSize)
      if (!(ca.metric && ca.metric === cb.metric) && (strongShared.length < 2 || jacc < 0.30)) continue
      const va = ca.value, vb = cb.value
      const relDiff = Math.abs(va - vb) / Math.max(Math.abs(va), Math.abs(vb), 1e-9)
      const ratioMaxMin = Math.max(Math.abs(va), Math.abs(vb)) / Math.max(1e-12, Math.min(Math.abs(va), Math.abs(vb)))
      if (relDiff < NUMERIC_DIVERGENCE || ratioMaxMin > 100.0) continue
      const anchorTerms = [...strongShared].sort((a, b) => b.length - a.length).slice(0, 2)
      const anchor = (anchorTerms.length ? anchorTerms : shared).slice(0, 2).join("/") || ca.metric || ca.unit_family
      out.push({
        kind: "numeric_conflict", trackA: tidA, trackB: tidB, sourceA: ca.source_key, sourceB: cb.source_key,
        entity: anchor.slice(0, 40), metric: ca.metric, period: ca.period || cb.period, unitFamily: ca.unit_family,
        valueA: ca.raw, valueB: cb.raw, valueNumA: va, valueNumB: vb, relDiff: Number(relDiff.toFixed(3)),
        coherence: gp.coherence, wedgeNorm: gp.wedgeNorm,
        detail: `跨轨数值张力（${tidA} vs ${tidB}）：同口径「${ca.metric || ca.unit_family}·${ca.period || cb.period || "同期"}·${anchor}」下，[${ca.source_key}] 给出 ${ca.raw}，[${cb.source_key}] 给出 ${cb.raw}（偏差 ${Math.round(relDiff * 100)}%，wedge=${gp.wedgeNorm.toFixed(2)}）`,
      })
      break
    }
    if (out.length >= 2) break
  }
  if (!out.length && gp.coherence >= 0.18) {
    const pa = stancePolarity(trackText(rowA)), pb = stancePolarity(trackText(rowB))
    const core = (gp.alignedTerms || []).slice(0, 5).filter(t => t.length >= 3 || /^[\u4e00-\u9fff]/.test(t[0]))
    if (pa !== 0 && pb !== 0 && pa === -pb && core.length >= 2) {
      const srcA = rowA.sources?.[0]?.key || tidA, srcB = rowB.sources?.[0]?.key || tidB
      const anchor = core.slice(0, 3).join("/")
      out.push({
        kind: "polarity_conflict", trackA: tidA, trackB: tidB, sourceA: String(srcA), sourceB: String(srcB),
        entity: anchor.slice(0, 40), metric: "", period: "", unitFamily: "", coherence: gp.coherence, wedgeNorm: gp.wedgeNorm,
        detail: `跨轨极性张力（${tidA} vs ${tidB}）：围绕「${anchor}」一侧正向断言、另一侧含否定/证伪表述（[${srcA}] 与 [${srcB}]，coherence=${gp.coherence.toFixed(2)}），需核验前提条件与适用范围`,
      })
    }
  }
  return out
}

function sharedAnchors(textA, textB, minLen = 3) {
  const gramsA = new Set()
  for (const seq of (textA.match(CJK_SEQ_RE) || [])) {
    for (let L = minLen; L <= Math.min(10, seq.length); L += 1) {
      for (let i = 0; i <= seq.length - L; i += 1) gramsA.add(seq.slice(i, i + L))
    }
  }
  const common = new Set()
  for (const seq of (textB.match(CJK_SEQ_RE) || [])) {
    for (let L = minLen; L <= Math.min(10, seq.length); L += 1) {
      for (let i = 0; i <= seq.length - L; i += 1) {
        const g = seq.slice(i, i + L)
        if (gramsA.has(g)) common.add(g)
      }
    }
  }
  const bannedChars = ["的", "是", "和", "与", "及", "在"]
  const cleaned = [...common].filter(g => !STOPWORDS.has(g) && !bannedChars.some(ch => g.includes(ch)))
  const maximal = cleaned.filter(g => !cleaned.some(o => o !== g && o.includes(g)))
  const enA = new Set(tokenize(textA).filter(w => /^[a-z][a-z0-9_+-]+$/.test(w) && w.length >= 3))
  const enShared = [...new Set(tokenize(textB).filter(w => /^[a-z][a-z0-9_+-]+$/.test(w) && w.length >= 3))].filter(w => enA.has(w))
  const sorted = [...maximal.sort((a, b) => b.length - a.length || a.localeCompare(b)), ...enShared.sort((a, b) => b.length - a.length)]
  const final = []
  for (const t of sorted) {
    if (final.some(f => f.includes(t) && f !== t)) continue
    final.push(t)
    if (final.length >= 12) break
  }
  return final
}

function pairInformationOverlap(textA, textB) {
  const ca = contentChars(textA), cb = contentChars(textB)
  let interC = 0; for (const ch of ca) if (cb.has(ch)) interC += 1
  const charDice = (ca.size && cb.size) ? (2 * interC) / (ca.size + cb.size) : 0
  const aChars = new Set()
  for (const anc of sharedAnchors(textA, textB)) for (const ch of (anc.match(CJK_CHAR_RE) || [])) aChars.add(ch)
  const anchorCov = (ca.size && cb.size && aChars.size) ? aChars.size / Math.max(1, Math.min(ca.size, cb.size)) : 0

  const enSet = (txt) => new Set(cleanQueryTerms(tokenize(txt), 80).filter(w => /^[a-z][a-z0-9_+-]{2,}$/.test(w)))
  const ea = enSet(textA), eb = enSet(textB)
  let ei = 0; for (const w of ea) if (eb.has(w)) ei += 1
  const enMinCov = (ea.size && eb.size) ? ei / Math.max(1, Math.min(ea.size, eb.size)) : 0
  const enJacc = (ea.size || eb.size) ? ei / Math.max(1, ea.size + eb.size - ei) : 0
  const cjkPresent = Math.min(ca.size, cb.size) >= 10
  if (!cjkPresent) {
    const sc = 0.55 * enMinCov + 0.45 * enJacc
    return [round4(sc), round4(enMinCov)]
  }
  const enPart = (ea.size && eb.size) ? enJacc : charDice
  const sc = 0.32 * charDice + 0.38 * anchorCov + 0.30 * enPart
  return [round4(Math.min(1, sc)), round4(anchorCov)]
}

const DOMAIN_TERMS = [
  "界面阻抗", "锂枝晶", "硫化物", "氧化物", "干法电极", "湿法工艺", "量产成本", "能量密度", "循环寿命",
  "毛利率", "净利率", "市场份额", "产能利用率", "固态电池", "储能电芯", "磷酸铁锂", "三元正极",
  "碳酸锂价格", "原材料成本", "固态电解质", "正极材料", "负极材料", "隔膜涂覆", "设备投资", "良率提升",
  "渗透率", "出货量", "资本开支", "供应链", "价格战", "关税壁垒",
]
function ownAnchors(text, othersText, topK = 6) {
  const ownD = DOMAIN_TERMS.filter(dt => text.includes(dt) && !othersText.includes(dt))
  const cands = new Set(ownD)
  for (const seq of (text.match(CJK_SEQ_RE) || [])) {
    for (const pieceRaw of seq.split(/[的是为在和与及以将对于把被不也很更最或而但了]+/)) {
      const piece = pieceRaw.trim()
      if (piece.length >= 3 && piece.length <= 10 && !othersText.includes(piece) && !STOPWORDS.has(piece)) {
        const hit = DOMAIN_TERMS.find(dt => piece.includes(dt))
        cands.add(hit || piece)
      }
    }
  }
  const maximal = [...cands]
    .filter(c => ![...cands].some(o => o !== c && o.includes(c)))
    .sort((a, b) => (ownD.includes(b) ? 1 : 0) - (ownD.includes(a) ? 1 : 0) || b.length - a.length || a.localeCompare(b))
  const enWords = cleanQueryTerms(tokenize(text), 30).filter(w => /^[a-z][a-z0-9_+-]+$/.test(w) && !othersText.toLowerCase().includes(w))
  const final = []
  for (const t of [...maximal, ...enWords]) {
    if (!final.some(f => f.includes(t))) final.push(t)
    if (final.length >= topK) break
  }
  return final
}

function selectRingPairs(k, shifts) {
  if (k < 2) return []
  if (k <= 4) {
    const out = []
    for (let i = 0; i < k; i += 1) for (let j = i + 1; j < k; j += 1) out.push([i, j, (j - i) % k])
    return out
  }
  const sSet = [...new Set(shifts.map(s => s % k).filter(s => s > 0 && s < k))]
  if (!sSet.length) sSet.push(1)
  const pairs = []; const seen = new Set()
  for (let i = 0; i < k; i += 1) {
    for (const s of sSet) {
      const j = (i + s) % k
      const key = `${Math.min(i, j)},${Math.max(i, j)}`
      if (seen.has(key) || i === j) continue
      seen.add(key); pairs.push([i, j, s])
    }
  }
  const half = Math.floor(k / 2)
  for (let i = 0; i < k; i += 1) {
    const j = (i + half) % k
    const key = `${Math.min(i, j)},${Math.max(i, j)}`
    if (!seen.has(key) && i !== j) { seen.add(key); pairs.push([i, j, half]) }
  }
  return pairs
}

function reconcileTensions(tensions, allRows) {
  const active = [], resolved = []
  const normRows = allRows.map(o => ({ ...outcomeResult(o), track_id: outcomeTrackId(o, 0), raw: o }))
  const recRows = normRows.filter(r =>
    String(r.track_id || "").startsWith("wedge-reconcile") || r.clifford_mode === "wedge_reconcile" || r.raw?.track?.clifford_mode === "wedge_reconcile",
  )
  for (const t of tensions) {
    const evidence = []
    for (const r of recRows) {
      for (const s of (r.sources || [])) {
        if (!s || typeof s !== "object") continue
        const blob = sourceText(s)
        const hasQual = /(口径|条件|分别为|取决于|基准|精度|场景|batch|fp16|fp32|cpu|gpu|范围|时间窗|分别|explanation|scope|condition|respectively)/i.test(blob)
        const numA = String(t.valueA || "").replace(/[^0-9.]/g, "")
        const numB = String(t.valueB || "").replace(/[^0-9.]/g, "")
        const bothVals = Boolean(numA && numB && blob.includes(numA) && blob.includes(numB))
        const entityHit = Boolean(t.entity && blob.includes(String(t.entity).slice(0, 2)))
        if ((bothVals && (hasQual || entityHit)) || (hasQual && entityHit && t.kind === "polarity_conflict")) {
          const sk = String(s.key || s.url || r.track_id)
          if (!evidence.includes(sk)) evidence.push(sk)
        }
      }
    }
    if (evidence.length) {
      resolved.push({ ...t, status: "explained", explainedBy: evidence.slice(0, 3), detail: `${t.detail}（已由补漏口径说明给出边界解释，不再作为未决冲突封顶）` })
    } else {
      active.push({ ...t, status: "active" })
    }
  }
  return [active, resolved]
}

export function analyzeTracksClifford(outcomes, options = {}) {
  const question = String(options.question || "")
  const shifts = Array.isArray(options.shifts) && options.shifts.length ? options.shifts : [1, 2, 4]
  const betaGlobal = Number.isFinite(options.betaGlobal) ? options.betaGlobal : DEFAULT_GLOBAL_BETA
  const rawEnvThr = Number(process.env.ARGO_CLIFFORD_COHERENCE_MAX)
  const defaultThr = Number.isFinite(rawEnvThr) && rawEnvThr >= 0.1 && rawEnvThr <= 0.99 ? rawEnvThr : DEFAULT_COHERENCE_MAX
  const thrCoh = Number.isFinite(options.coherenceMax) ? options.coherenceMax : defaultThr
  const innerOnly = options.innerOnly === true
  const sDot = Array.isArray(options.sDot) && options.sDot.length ? options.sDot : [1, 2, 4]
  const sWedge = Array.isArray(options.sWedge) && options.sWedge.length ? options.sWedge : [1, 3, 8]

  const validPairs = (Array.isArray(outcomes) ? outcomes : []).map((o, idx) => ({ o, idx })).filter(x => isValidOutcome(x.o))
  const valid = validPairs.map(x => {
    const r = outcomeResult(x.o)
    return { ...r, track_id: outcomeTrackId(x.o, x.idx) }
  })
  const k = valid.length
  const base = { enabled: true, shifts, sDot, sWedge, innerOnly, mode: innerOnly ? "inner" : "full" }
  if (k < 2) {
    return {
      ...base, trackCount: k, complexity: `O(${k})`, meanCoherence: 0, maxCoherence: 0, meanWedgeNorm: 0,
      meanWedgeTorque: 0, complementarity: 0, coherenceThreshold: thrCoh, semanticHomogenized: false,
      homogenizedPairs: [], coherenceCore: [], saturatedTerms: [], ringInteractions: [], trackProfiles: {},
      wedgeTensions: [], resolvedTensions: [], ggrSourceScores: {},
    }
  }

  const ringPairs = selectRingPairs(k, shifts)
  const texts = valid.map(trackText)
  const { vecs, idf } = buildTfIdf(texts)
  let gloRaw = new Map()
  for (const v of vecs) gloRaw = addScaled(gloRaw, v, 1 / k)
  const cGlo = normalizeVec(gloRaw)

  const ringInteractions = []
  const claimsByIdx = valid.map(extractNumericClaims)
  const rawTensions = []
  const coherences = [], wedges = []
  const alignedCounter = new Map()
  const homogenizedPairs = []

  for (const [i, j, s] of ringPairs) {
    const gp = cliffordGeometricProduct(vecs[i], vecs[j], { topK: 5, shifts: sDot })
    if (sWedge.join(",") !== sDot.join(",") && !innerOnly) {
      const [, wDec] = shiftedComponents(projectRing(vecs[i]), projectRing(vecs[j]), sWedge)
      gp.wedgeNorm = round4(Math.min(1, Math.sqrt(wDec.reduce((a, x) => a + x * x, 0) / Math.max(1, wDec.length)) * 8))
    }
    const cosC = Math.max(0, Math.min(1, dot(vecs[i], vecs[j])))
    const chA = contentChars(texts[i]), chB = contentChars(texts[j])
    let ciInter = 0; for (const c of chA) if (chB.has(c)) ciInter += 1
    const diceC = (chA.size && chB.size) ? 2 * ciInter / (chA.size + chB.size) : 0
    const semCoh = round4(Math.min(1, 0.55 * cosC + 0.45 * diceC))
    gp.shiftedInnerCoherence = gp.coherence
    gp.coherence = semCoh
    coherences.push(semCoh)
    wedges.push(innerOnly ? 0 : gp.wedgeNorm)
    for (const t of gp.alignedTerms) alignedCounter.set(t, (alignedCounter.get(t) || 0) + 1)
    const tidA = valid[i].track_id, tidB = valid[j].track_id
    ringInteractions.push({ shift: s, trackA: tidA, trackB: tidB, ...gp })
    const [pairOv, wCov] = pairInformationOverlap(texts[i], texts[j])
    const ya = extractPeriod(texts[i]), yb = extractPeriod(texts[j])
    const distinctPeriods = Boolean(ya && yb && ya !== yb)
    if (!distinctPeriods && pairOv >= 0.62 && wCov >= 0.52) {
      homogenizedPairs.push({ trackA: tidA, trackB: tidB, coherence: Math.max(semCoh, pairOv), infoOverlap: pairOv })
    }
  }

  // 数值冲突：按口径元组分桶
  const buckets = new Map()
  claimsByIdx.forEach((clist, idx) => {
    for (const c of clist) {
      const keys = [`${c.unit_family}|${c.metric}|${c.period || "*"}|${c.basis}`]
      if (c.period) keys.push(`${c.unit_family}|${c.metric}|*|${c.basis}`)
      for (const bk of keys) {
        if (!buckets.has(bk)) buckets.set(bk, [])
        buckets.get(bk).push([idx, c])
      }
    }
  })
  const pairGpCache = new Map(), seenPairClaim = new Set()
  for (const items of buckets.values()) {
    for (let a = 0; a < items.length; a += 1) {
      const [i, ca] = items[a]
      for (let b = a + 1; b < items.length; b += 1) {
        const [j, cb] = items[b]
        const isRec = (idx) => valid[idx].track_id.startsWith("wedge-reconcile") || valid[idx].clifford_mode === "wedge_reconcile"
        if (i === j || isRec(i) || isRec(j)) continue
        const [lo, hi] = i < j ? [ca, cb] : [cb, ca]
        const i0 = Math.min(i, j), j0 = Math.max(i, j)
        const ck = `${i0}|${j0}|${lo.raw}${lo.value}|${hi.raw}${hi.value}`
        if (seenPairClaim.has(ck)) continue
        seenPairClaim.add(ck)
        const pk = `${i0}|${j0}`
        if (!pairGpCache.has(pk)) {
          const gpT = cliffordGeometricProduct(vecs[i0], vecs[j0], { topK: 5, shifts: sDot })
          const [pOv] = pairInformationOverlap(texts[i0], texts[j0])
          gpT.coherence = pOv
          pairGpCache.set(pk, gpT)
        }
        rawTensions.push(...detectPairTensions(valid[i0], valid[j0], pairGpCache.get(pk), [lo], [hi]))
      }
    }
  }
  for (let i = 0; i < k; i += 1) {
    for (let j = i + 1; j < k; j += 1) {
      const ta = valid[i].track_id, tb = valid[j].track_id
      const gpT = ringInteractions.find(r => r.trackA === ta && r.trackB === tb) || cliffordGeometricProduct(vecs[i], vecs[j], { topK: 5 })
      for (const t of detectPairTensions(valid[i], valid[j], gpT, [], [])) {
        if (t.kind === "polarity_conflict") rawTensions.push(t)
      }
    }
  }

  const dedup = new Map()
  for (const t of rawTensions) {
    const vals = [String(t.valueA || ""), String(t.valueB || "")].sort().join("|")
    const dk = t.kind === "numeric_conflict" ? `${t.kind}|${t.metric || ""}|${vals}` : `${t.kind}|${t.entity}`
    if (!dedup.has(dk)) dedup.set(dk, t)
  }
  const [allActive, resolved] = reconcileTensions([...dedup.values()], outcomes || [])
  allActive.sort((a, b) => (b.relDiff || 0.8) - (a.relDiff || 0.8))

  const trackProfiles = {}
  for (let i = 0; i < k; i += 1) {
    const tid = valid[i].track_id
    let locRaw = new Map()
    for (const ni of [(i - 1 + k) % k, (i + 1) % k]) locRaw = addScaled(locRaw, vecs[ni], 0.5)
    const cLoc = normalizeVec(addScaled(locRaw, vecs[i], 1))
    const deltaH = addScaled(cLoc, vecs[i], -1)
    const hybridC = normalizeVec(addScaled(deltaH, cGlo, betaGlobal))
    const gpGlo = cliffordGeometricProduct(vecs[i], cGlo, { topK: 5, shifts: sWedge })
    const gpHyb = cliffordGeometricProduct(vecs[i], hybridC, { topK: 5, shifts: sWedge })
    const othersText = texts.filter((_, j) => j !== i).join(" ")
    trackProfiles[tid] = {
      globalCoherence: gpGlo.coherence, globalWedgeNorm: gpGlo.wedgeNorm, globalWedgeTorque: gpGlo.wedgeTorque,
      laplacianEnergy: round4(norm(deltaH)),
      uniqueEdgeTerms: ownAnchors(texts[i], othersText, 6),
      blindSpotTerms: gpGlo.vOrthogonalTerms.filter(t => t.length >= 3 || (/^[\u4e00-\u9fff]/.test(t[0]) && t.length >= 2)).slice(0, 5),
      alignedCoreTerms: gpGlo.alignedTerms, hybridCoherence: gpHyb.coherence,
    }
  }

  const qVec = question ? vectorizeWithIdf(question, idf) : new Map()
  const ggrSourceScores = {}
  for (const row of valid) {
    for (const src of (row.sources || [])) {
      if (!src || typeof src !== "object") continue
      const skey = String(src.key || src.url || "")
      if (!skey) continue
      const svec = vectorizeWithIdf(sourceText(src), idf)
      const cohG = Math.max(0, Math.min(1, dot(svec, cGlo)))
      const novG = Math.sqrt(Math.max(0, 1 - cohG * cohG))
      const qAlign = qVec.size ? Math.max(0, Math.min(1, dot(svec, qVec))) : 0.5
      const rel = src.relevance !== undefined && src.relevance !== null ? Number(src.relevance) : Math.max(0.35, Math.min(1, qAlign + 0.25))
      const confBonus = ({ high: 0.12, medium: 0.05 }[String(src.confidence || "").toLowerCase()] || 0)
      const z = 1.6 * cohG + 1.8 * novG + 1.2 * qAlign + confBonus * 5 - 1.0
      const alpha = 1 / (1 + Math.exp(-Math.max(-30, Math.min(30, z))))
      const density = innerOnly
        ? rel * (0.35 + 0.65 * cohG)
        : Math.min(1, rel * (0.25 + 0.95 * alpha * (0.45 * cohG + 0.55 * Math.min(1, 0.5 * cohG + 0.8 * novG))) + confBonus * 0.4)
      ggrSourceScores[skey] = { ggrDensity: round4(density), gateAlpha: round4(alpha), coherence: round4(cohG), wedgeNovelty: round4(Math.min(1, novG)) }
    }
  }

  const meanCoh = round4(coherences.reduce((a, b) => a + b, 0) / Math.max(1, coherences.length))
  const homogShare = homogenizedPairs.length / Math.max(1, ringPairs.length)
  const semanticHomogenized = Boolean(coherences.length && (meanCoh >= thrCoh || (homogShare >= 0.5 && meanCoh >= thrCoh * 0.62)))
  const coherenceCore = [...cGlo.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 6).map(x => x[0])
  const satTerms = [...alignedCounter.entries()].filter(([, c]) => c >= 2).sort((a, b) => b[1] - a[1]).slice(0, 6).map(x => x[0])

  return {
    ...base, trackCount: k,
    shifts: [...new Set(ringPairs.map(p => p[2]))].sort((a, b) => a - b),
    complexity: `O(${k}*S*D)`,
    meanCoherence: meanCoh,
    maxCoherence: round4(Math.max(...coherences)),
    meanWedgeNorm: round4(wedges.reduce((a, b) => a + b, 0) / Math.max(1, wedges.length)),
    meanWedgeTorque: round4(ringInteractions.reduce((a, r) => a + (r.wedgeTorque || 0), 0) / Math.max(1, ringInteractions.length)),
    complementarity: round4(1 - meanCoh),
    coherenceThreshold: thrCoh, semanticHomogenized,
    homogenizedPairs: homogenizedPairs.slice(0, 6),
    coherenceCore, saturatedTerms: satTerms.length ? satTerms : coherenceCore.slice(0, 4),
    ringInteractions, trackProfiles,
    wedgeTensions: allActive.slice(0, 6),
    resolvedTensions: resolved.slice(0, 6),
    ggrSourceScores,
  }
}

function coreSubjectQuery(qClean) {
  const head = String(qClean || "").split(/[（(？?，,。；;：:、]|量产进展|技术瓶颈|商业化进展/)[0].trim()
  if (head.length > 20) {
    const parts = head.split(/[\s和与及]+/).filter(p => p.length >= 2)
    return (parts[0] || head).slice(0, 20)
  }
  return head || String(qClean || "").slice(0, 18).trim()
}
function buildReconcileQuery(qClean, t) {
  const metricZh = ({
    gross_margin: "毛利率", net_margin: "净利率", revenue: "营收", net_profit: "净利润",
    market_size: "市场规模", market_share: "市场份额", capacity: "产能", cost: "成本",
    price: "价格", latency: "延迟", accuracy: "准确率", yield: "良率",
  })[t.metric || ""] || ""
  const period = String(t.period || "")
  const va = String(t.valueA || ""), vb = String(t.valueB || "")
  const numPart = (t.kind === "numeric_conflict" && va && vb && va.length <= 12 && vb.length <= 12) ? (va + " " + vb).trim() : ""
  const parts = [coreSubjectQuery(qClean), metricZh || "", period, numPart, "口径", "说明"]
  const out = []
  for (const p of parts) { const s = String(p || "").trim(); if (s && !out.includes(s)) out.push(s) }
  return out.join(" ").slice(0, 180)
}

export function planCliffordFollowups(analysis, question, tracks = [], { maxTracks = 2, existingIds = [] } = {}) {
  const limit = Math.max(0, Math.floor(maxTracks))
  if (limit === 0 || !analysis?.enabled) return []
  const seen = new Set(existingIds || [])
  const out = []
  const qClean = String(question || "").trim()
  const byId = new Map((tracks || []).map(t => [String(t.id || ""), t]))

  for (let idx = 0; idx < (analysis.wedgeTensions || []).length && out.length < limit; idx += 1) {
    const t = analysis.wedgeTensions[idx]
    const fid = `wedge-reconcile-${idx + 1}`
    if (seen.has(fid)) continue
    seen.add(fid)
    const entity = String(t.entity || "").trim()
    const role = t.kind === "numeric_conflict" ? "quant_auditor" : "falsifier"
    const item = {
      id: fid, title: `外积张力核验：${(entity || String(t.trackA)).slice(0, 40)}`,
      question: buildReconcileQuery(qClean, t),
      rationale: `Clifford wedge reconciliation (${t.kind}): ${String(t.detail || "").slice(0, 160)}`,
      depends_on: [], role, role_directive: rolePromptDirective(role),
      clifford_mode: "wedge_reconcile",
      tensionRef: { kind: t.kind, sourceA: t.sourceA, sourceB: t.sourceB },
    }
    const base = byId.get(String(t.trackA)) || {}
    if (base.intent && role === "quant_auditor") item.intent = base.intent
    out.push(item)
  }

  const semHomog = Boolean(analysis.semanticHomogenized)
  let orthBudget = (semHomog || limit >= 3) ? 1 : 0
  for (const t of (analysis.homogenizedPairs || [])) {
    if (out.length >= limit || orthBudget <= 0) break
    const tid = String(t.trackB || t.trackA || "")
    const base = byId.get(tid) || byId.get(String(t.trackA)) || {}
    const fid = `${tid || "track"}-wedge-orth`
    if (!tid || seen.has(fid)) continue
    const prof = (analysis.trackProfiles || {})[tid] || {}
    const kwList = cleanQueryTerms(prof.uniqueEdgeTerms || prof.blindSpotTerms || [], 3)
    if (!kwList.length) continue
    seen.add(fid); orthBudget -= 1
    const baseQ = String(base.question || qClean)
    const kwStr = kwList.join(" ")
    out.push({
      id: fid, title: `正交差异化补证：${String(base.title || tid).slice(0, 40)}`,
      question: (semHomog ? `${qClean.slice(0, 50)} ${kwStr} 边界条件 替代路线` : `${baseQ.slice(0, 100)} ${kwStr}`).trim().slice(0, 200),
      rationale: `Clifford orthogonal rotation (coherence=${t.coherence}): rotating into [${kwList.join(", ")}].`,
      depends_on: [], role: base.role || roleForTrack(base), clifford_mode: "wedge_orthogonal",
      ...(base.intent ? { intent: base.intent } : {}),
    })
  }
  return out
}

export function buildWorkerContextPacket(analysis, trackId = "", options = {}) {
  if (!analysis?.enabled || (analysis.trackCount || 0) < 2) return ""
  const role = options.role || "", sources = Array.isArray(options.sources) ? options.sources : []
  const maxChars = Number.isFinite(options.maxChars) ? options.maxChars : 1100
  const lines = ["Clifford Geometric Context (dual-scale O(K·|S|) interaction; avoid saturated consensus, resolve wedge tensions, pursue orthogonal blind spots):"]
  const core = analysis.coherenceCore || []
  if (core.length) lines.push(`- Global Coherence Core (u·v already established, do not re-search from scratch): ${core.slice(0, 6).join(", ")}`)
  const tensions = analysis.wedgeTensions || []
  if (tensions.length) {
    lines.push("- Active Cross-Track Wedge Tensions (u∧v conflicts requiring primary-caliber verification):")
    for (const t of tensions.slice(0, 3)) lines.push(`  * ${String(t.detail).slice(0, 240)}`)
  }
  if ((analysis.resolvedTensions || []).length) {
    lines.push(`- Already Explained Tensions (${analysis.resolvedTensions.length}): use their reconciled scope conditions rather than re-flagging as unresolved.`)
  }
  const prof = (analysis.trackProfiles || {})[trackId]
  if (prof?.blindSpotTerms?.length) lines.push(`- Orthogonal Wedge Direction for ${trackId} (explore under-covered angles): ${prof.blindSpotTerms.slice(0, 5).join(", ")}`)
  if (sources.length && analysis.ggrSourceScores) {
    const scores = analysis.ggrSourceScores
    const ranked = sources
      .filter(s => s && (s.key || s.url))
      .map(s => [s, scores[String(s.key || s.url)]?.ggrDensity || 0])
      .sort((a, b) => b[1] - a[1])
    const picks = []
    for (const [s, d] of ranked) {
      const title = String(s.title || "").slice(0, 60)
      if (d > 0 && title) picks.push(`[${s.key || s.url}] ${title} (GGR=${d.toFixed(2)})`)
      if (picks.length >= 4) break
    }
    if (picks.length) lines.push("- GGR High-Density Evidence Anchors (verify full text first): " + picks.join("; "))
  }
  if (role) lines.push(`- Team Role Directive (${role}): ${rolePromptDirective(role)}`)
  return lines.join("\n").slice(0, maxChars)
}

export function buildSynthesisBrief(analysis) {
  if (!analysis?.enabled) return {}
  const ggr = analysis.ggrSourceScores || {}
  const topEv = Object.entries(ggr)
    .filter(([k]) => k.startsWith("S"))
    .sort((a, b) => (b[1]?.ggrDensity || 0) - (a[1]?.ggrDensity || 0))
    .slice(0, 8)
  return {
    complexity: analysis.complexity || "O(K·S·D)",
    meanCoherence: analysis.meanCoherence || 0,
    meanWedgeNorm: analysis.meanWedgeNorm || 0,
    complementarity: analysis.complementarity || 0,
    semanticHomogenized: Boolean(analysis.semanticHomogenized),
    coherenceCore: (analysis.coherenceCore || []).slice(0, 6),
    topGgrSources: topEv.map(([k, v]) => ({ key: k, ggrDensity: v?.ggrDensity || 0 })),
    wedgeTensions: (analysis.wedgeTensions || []).slice(0, 6).map(t => ({
      kind: t.kind, tracks: [t.trackA, t.trackB], sources: [t.sourceA, t.sourceB], entity: t.entity, status: t.status || "active", detail: t.detail,
    })),
    resolvedTensionsCount: (analysis.resolvedTensions || []).length,
  }
}

export function cliffordGateWarnings(clifford, homogenization = null) {
  if (!clifford?.enabled) return []
  const out = []
  const active = (clifford.wedgeTensions || []).filter(t => (t.status || "active") === "active")
  if (active.length) {
    out.push({
      id: "cross_track_wedge_tension",
      detail: `Clifford 外积检测到 ${active.length} 处未消解跨轨口径/极性张力（如：${active[0].detail.slice(0, 120)}），结论上限封顶 medium。`,
    })
  }
  const urlHomog = Boolean(homogenization && (homogenization.homogenized || homogenization.detected))
  if (clifford.semanticHomogenized && !urlHomog) {
    out.push({
      id: "semantic_track_homogenization",
      detail: `Clifford 内积检测到跨轨语义高度同质（meanCoherence=${(clifford.meanCoherence || 0).toFixed(2)} >= ${(clifford.coherenceThreshold || 0.68).toFixed(2)}），虽 URL 不同但信息增量有限。`,
    })
  }
  return out
}
