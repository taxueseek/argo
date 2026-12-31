// clifford-claims.js — CliffordNet 几何交互的数值/极性主张抽取与口径级张力（与 Python scripts/clifford_claims.py 对等）。
// 从 clifford-interaction.js 拆出的主张分析层（防千行体积门禁）：双语分词、四维口径（metric/unit/period/basis）
// 抽取、口径级冲突与极性冲突判定；由 clifford-interaction.js 导入复用。

const NUMERIC_DIVERGENCE = 0.25
export const STOPWORDS = new Set([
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
const LATIN_RE = /[a-z][a-z0-9_+-]{1,24}/g
export const CJK_SEQ_RE = /[\u4e00-\u9fff]+/g
export const CJK_CHAR_RE = /[\u4e00-\u9fff]/g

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
export function outcomeTrackId(outcome, idx) {
  return String(outcome?.track?.id || outcome?.result?.trackId || outcome?.track_id || `track-${idx + 1}`)
}
export function outcomeResult(outcome) {
  return outcome?.result && typeof outcome.result === "object" ? outcome.result : outcome
}
export function isValidOutcome(o) {
  if (!o || o.error) return false
  const r = outcomeResult(o)
  return Boolean(r && ((r.sources && r.sources.length) || (r.findings && r.findings.length) || r.summary))
}
export function trackText(rowIn) {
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
export function sourceText(s) {
  if (!s || typeof s !== "object") return ""
  return [s.title, s.claim, s.excerpt].filter(Boolean).map(String).join(" ")
}
export function extractPeriod(text) {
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
const CLAUSE_BREAKS = ["。", "，", "；", ";", ",", "、", "\n", "（", "）", "(", ")"]
// 数字所在分句内离它最近的指标词（与 Python clifford_claims._metric_near_number 同口径）：
// 不能按字典序取窗口首个命中的指标词——「出货量为 120GWh，同比增长 30%」里 120GWh 会被
// 后半句的「同比增长」抢判成 growth_rate，与另一轨按 shipment 抽取的数值不同桶而漏检冲突。
function metricNearNumber(text, start, end) {
  let cut = -1
  for (const b of CLAUSE_BREAKS) {
    const i = text.lastIndexOf(b, start - 1)
    if (i > cut) cut = i
  }
  const left = cut + 1
  let right = Math.min(text.length, end + 14)
  for (const b of CLAUSE_BREAKS) {
    const i = text.indexOf(b, end)
    if (i !== -1 && i < right) right = i
  }
  const local = text.slice(left, right).toLowerCase()
  const numStart = start - left, numEnd = end - left
  let best = null
  for (const [canon, terms] of Object.entries(METRIC_TERMS)) {
    for (const term of terms) {
      let idx = local.indexOf(term)
      while (idx !== -1) {
        const termEnd = idx + term.length - 1
        const dist = termEnd < numStart ? numStart - termEnd : (idx > numEnd ? idx - numEnd : 0)
        if (!best || dist < best.dist) best = { dist, canon }
        idx = local.indexOf(term, idx + 1)
      }
    }
  }
  return best ? best.canon : ""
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

export function extractNumericClaims(row) {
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
      const metric = metricNearNumber(text, mIdx, mIdx + m[0].length) || extractMetric(windowTxt) || extractMetric(title)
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

export function stancePolarity(text) {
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

export function detectPairTensions(rowA, rowB, gp, claimsA, claimsB) {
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
