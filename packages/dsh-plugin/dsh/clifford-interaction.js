/**
 * clifford-interaction.js — CliffordNet Geometric Algebra Multi-Agent Interaction Engine
 *
 * Zero-dependency ESM counterpart to scripts/clifford_interaction.py, grounded in
 * CliffordNet (arXiv:2601.06793v2): uv = u·v + u∧v on a sparse rolling ring Z_K (O(K·|S|)).
 *
 * - Inner product (u·v): measures semantic coherence across subagent tracks & catches
 *   semantic homogenization even when URLs differ.
 * - Exterior wedge product (u∧v): measures orthogonal gain, detects cross-track numeric
 *   & polarity tensions, and generates wedge-rotated follow-up tracks.
 * - Dual-scale context (C = ΔH + β·C_glo): injects an O(1) Clifford Neighborhood Context
 *   Packet into Stage 2+ and follow-up subagents instead of dumping all K tracks.
 * - Gated Geometric Residual (GGR): ranks sources by geometric information density for
 *   compact synthesis ("No-FFN" token efficiency).
 */

const DEFAULT_COHERENCE_MAX = 0.72
const DEFAULT_GLOBAL_BETA = 0.5
const DEFAULT_NUMERIC_DIVERGENCE = 0.25

const STOPWORDS = new Set([
  'is', 'in', 'on', 'of', 'to', 'by', 'as', 'at', 'an', 'be', 'or', 'it', 'we', 'do', 'no', 'so', 'up', 'if',
  'the', 'and', 'for', 'with', 'that', 'this', 'from', 'are', 'was', 'were',
  'have', 'has', 'had', 'not', 'but', 'can', 'will', 'about', 'into', 'more',
  'than', 'also', 'been', 'being', 'its', 'their', 'they', 'them', 'which',
  'when', 'what', 'where', 'who', 'how', 'why', 'all', 'any', 'each', 'other',
  'some', 'such', 'only', 'very', 'just', 'over', 'under', 'between', 'after',
  'before', 'during', 'through', 'using', 'used', 'based', 'http', 'https',
  'www', 'com', 'org', 'net', 'html', 'pdf', 'news', 'report', 'source',
  '的', '了', '在', '是', '和', '与', '及', '对', '为', '中', '上', '下',
  '有', '不', '也', '就', '都', '而', '被', '将', '把', '等', '于', '或',
  '但', '并', '以', '由', '从', '到', '可', '能', '会', '这', '那', '其',
  '我们', '他们', '通过', '进行', '相关', '主要', '包括', '显示', '表示',
])

const LATIN_RE = /[a-z][a-z0-9_+-]{1,24}/g
const CJK_SEQ_RE = /[\u4e00-\u9fff]{2,}/g
const NUM_UNIT_RE = /(?<![a-zA-Z0-9.])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(%|％|亿美元|亿元|万元|亿|万|千|倍|ms|s|秒|分钟|小时|天|年|次|个|家|款|bn|billion|mn|million|gb|mb|tb|b|m|k)?/gi
const POS_POLARITY_RE = /(?:领先|增长|上升|突破|显著优于|高于|支持|证实|成立|通过|盈利|正向|推荐|outperform|surpass|increase|growth|higher|confirmed|verified|beats|superior|gain)/gi
const NEG_POLARITY_RE = /(?:下滑|下降|衰退|失败|落后|低于|驳斥|证伪|否认|亏损|风险|不足|缺陷|质疑|decline|decrease|drop|fail|lower|refute|falsif|denied|deficit|worse|inferior|flaw|risk)/gi

const UNIT_SCALE = new Map([
  ['%', ['pct', 1]],
  ['％', ['pct', 1]],
  ['亿美元', ['usd', 1e8]],
  ['billion', ['amount', 1e9]],
  ['bn', ['amount', 1e9]],
  ['b', ['amount', 1e9]],
  ['million', ['amount', 1e6]],
  ['mn', ['amount', 1e6]],
  ['m', ['amount', 1e6]],
  ['k', ['amount', 1e3]],
  ['亿元', ['cny', 1e8]],
  ['万元', ['cny', 1e4]],
  ['亿', ['count', 1e8]],
  ['万', ['count', 1e4]],
  ['千', ['count', 1e3]],
  ['ms', ['time_ms', 1]],
  ['s', ['time_ms', 1000]],
  ['秒', ['time_ms', 1000]],
  ['倍', ['ratio', 1]],
  ['gb', ['bytes_mb', 1024]],
  ['mb', ['bytes_mb', 1]],
  ['tb', ['bytes_mb', 1024 * 1024]],
])

export function tokenize(text) {
  if (!text) return []
  const str = String(text)
  const low = str.toLowerCase()
  const tokens = []
  for (const m of low.matchAll(LATIN_RE)) {
    if (!STOPWORDS.has(m[0])) tokens.push(m[0])
  }
  for (const m of str.matchAll(CJK_SEQ_RE)) {
    const seq = m[0]
    if (seq.length <= 4 && !STOPWORDS.has(seq)) tokens.push(seq)
    for (let i = 0; i < seq.length - 1; i += 1) {
      const bg = seq.slice(i, i + 2)
      if (!STOPWORDS.has(bg)) tokens.push(bg)
    }
  }
  return tokens
}

function outcomeTrackId(outcome, idx) {
  return String(outcome?.track?.id || outcome?.result?.trackId || outcome?.track_id || `track-${idx + 1}`)
}

function outcomeResult(outcome) {
  return outcome?.result && typeof outcome.result === 'object' ? outcome.result : outcome
}

function trackText(outcome) {
  const res = outcomeResult(outcome) || {}
  const parts = []
  if (res.summary) parts.push(String(res.summary))
  if (Array.isArray(res.findings)) parts.push(...res.findings.map(String))
  if (Array.isArray(res.sources)) {
    for (const s of res.sources) {
      if (!s || typeof s !== 'object') continue
      if (s.title) parts.push(String(s.title))
      if (s.claim) parts.push(String(s.claim))
      if (s.excerpt) parts.push(String(s.excerpt))
    }
  }
  return parts.join(' ')
}

function sourceText(src) {
  if (!src || typeof src !== 'object') return ''
  return [src.title, src.claim, src.excerpt].filter(Boolean).map(String).join(' ')
}

function buildTfIdfVectors(texts) {
  const n = texts.length
  if (n === 0) return { vecs: [], idf: new Map() }
  const docTfs = []
  const df = new Map()
  for (const t of texts) {
    const tf = new Map()
    for (const tok of tokenize(t)) tf.set(tok, (tf.get(tok) || 0) + 1)
    docTfs.push(tf)
    for (const k of tf.keys()) df.set(k, (df.get(k) || 0) + 1)
  }
  const idf = new Map()
  for (const [term, cnt] of df.entries()) {
    idf.set(term, Math.log((n + 1) / (cnt + 1)) + 1)
  }
  const vecs = docTfs.map(tf => {
    if (tf.size === 0) return new Map()
    const raw = new Map()
    let sumSq = 0
    for (const [term, cnt] of tf.entries()) {
      const w = (1 + Math.log(cnt)) * (idf.get(term) || 1)
      raw.set(term, w)
      sumSq += w * w
    }
    const norm = Math.sqrt(sumSq)
    if (norm <= 1e-12) return new Map()
    const out = new Map()
    for (const [k, v] of raw.entries()) out.set(k, v / norm)
    return out
  })
  return { vecs, idf }
}

function vectorizeWithIdf(text, idf) {
  const toks = tokenize(text)
  if (!toks.length) return new Map()
  const tf = new Map()
  for (const tok of toks) tf.set(tok, (tf.get(tok) || 0) + 1)
  const defaultIdf = Math.log(2) + 1
  const raw = new Map()
  let sumSq = 0
  for (const [term, cnt] of tf.entries()) {
    const w = (1 + Math.log(cnt)) * (idf.get(term) ?? defaultIdf)
    raw.set(term, w)
    sumSq += w * w
  }
  const norm = Math.sqrt(sumSq)
  if (norm <= 1e-12) return new Map()
  const out = new Map()
  for (const [k, v] of raw.entries()) out.set(k, v / norm)
  return out
}

function dot(u, v) {
  if (!u || !v || u.size === 0 || v.size === 0) return 0
  const [small, big] = u.size <= v.size ? [u, v] : [v, u]
  let acc = 0
  for (const [k, val] of small.entries()) {
    const bv = big.get(k)
    if (bv !== undefined) acc += val * bv
  }
  return acc
}

function vecNorm(u) {
  let acc = 0
  for (const v of u.values()) acc += v * v
  return Math.sqrt(acc)
}

function normalize(u) {
  const n = vecNorm(u)
  if (n <= 1e-12) return new Map()
  const out = new Map()
  for (const [k, v] of u.entries()) out.set(k, v / n)
  return out
}

function addScaled(a, b, scaleB = 1) {
  const out = new Map(a)
  for (const [k, v] of b.entries()) {
    const nv = (out.get(k) || 0) + v * scaleB
    if (Math.abs(nv) > 1e-12) out.set(k, nv)
    else out.delete(k)
  }
  return out
}

export function cliffordGeometricProduct(u, v, topK = 5) {
  if (!u?.size || !v?.size) {
    return {
      coherence: 0,
      wedgeNorm: (u?.size || v?.size) ? 1 : 0,
      alignedTerms: [],
      uOrthogonalTerms: u?.size ? [...u.entries()].sort((a, b) => b[1] - a[1]).slice(0, topK).map(x => x[0]) : [],
      vOrthogonalTerms: v?.size ? [...v.entries()].sort((a, b) => b[1] - a[1]).slice(0, topK).map(x => x[0]) : [],
    }
  }
  const coh = Math.max(0, Math.min(1, dot(u, v)))
  const wedge = Math.sqrt(Math.max(0, 1 - coh * coh))

  const aligned = []
  for (const [k, uv] of u.entries()) {
    const vv = v.get(k)
    if (vv !== undefined) aligned.push([k, uv * vv])
  }
  aligned.sort((a, b) => b[1] - a[1])

  const uPerp = []
  for (const [k, uv] of u.entries()) {
    const diff = uv - coh * (v.get(k) || 0)
    if (diff > 0.05) uPerp.push([k, diff])
  }
  uPerp.sort((a, b) => b[1] - a[1])

  const vPerp = []
  for (const [k, vv] of v.entries()) {
    const diff = vv - coh * (u.get(k) || 0)
    if (diff > 0.05) vPerp.push([k, diff])
  }
  vPerp.sort((a, b) => b[1] - a[1])

  return {
    coherence: Number(coh.toFixed(4)),
    wedgeNorm: Number(wedge.toFixed(4)),
    alignedTerms: aligned.slice(0, topK).map(x => x[0]),
    uOrthogonalTerms: uPerp.slice(0, topK).map(x => x[0]),
    vOrthogonalTerms: vPerp.slice(0, topK).map(x => x[0]),
  }
}

function extractNumericClaims(outcome, tid) {
  const res = outcomeResult(outcome) || {}
  const sources = Array.isArray(res.sources) ? res.sources : []
  const claims = []
  for (let i = 0; i < sources.length; i += 1) {
    const s = sources[i]
    const text = sourceText(s)
    if (!text) continue
    const skey = String(s.key || `${tid}#src${i + 1}`)
    for (const m of text.matchAll(NUM_UNIT_RE)) {
      const rawNum = m[1].replace(/,/g, '')
      const rawUnit = (m[2] || '').trim()
      const val = Number(rawNum)
      if (!Number.isFinite(val)) continue
      if (!rawUnit && val >= 1900 && val <= 2099 && Number.isInteger(val)) continue
      if (!rawUnit && val < 2) continue
      const unitEntry = UNIT_SCALE.get(rawUnit.toLowerCase())
      if (!unitEntry) continue
      const [unitFamily, scale] = unitEntry
      const start = Math.max(0, m.index - 48)
      const end = Math.min(text.length, m.index + m[0].length + 48)
      const ctxTokens = new Set(tokenize(text.slice(start, end)))
      if (ctxTokens.size === 0) continue
      claims.push({
        trackId: tid,
        sourceKey: skey,
        raw: `${m[1]}${rawUnit}`,
        value: val * scale,
        unitFamily,
        ctxTokens,
      })
    }
  }
  return claims
}

function polaritySignal(text) {
  const pos = (text.match(POS_POLARITY_RE) || []).length
  const neg = (text.match(NEG_POLARITY_RE) || []).length
  if (pos >= 2 && pos >= neg * 2) return 1
  if (neg >= 2 && neg >= pos * 2) return -1
  return 0
}

function detectPairTensions(outA, outB, tidA, tidB, gp, claimsA, claimsB, numericDivergence = DEFAULT_NUMERIC_DIVERGENCE) {
  const tensions = []
  const seen = new Set()
  for (const ca of claimsA) {
    for (const cb of claimsB) {
      if (ca.unitFamily !== cb.unitFamily) continue
      const shared = [...ca.ctxTokens].filter(t => cb.ctxTokens.has(t))
      if (shared.length < 2) continue
      const denom = Math.max(Math.abs(ca.value), Math.abs(cb.value), 1e-9)
      const relDiff = Math.abs(ca.value - cb.value) / denom
      if (relDiff < numericDivergence) continue
      const sig = `${ca.unitFamily}|${ca.raw}|${cb.raw}`
      if (seen.has(sig)) continue
      seen.add(sig)
      const anchor = shared.sort().slice(0, 3).join(' ')
      tensions.push({
        kind: 'numeric_conflict',
        trackA: tidA,
        trackB: tidB,
        sourceA: ca.sourceKey,
        sourceB: cb.sourceKey,
        entity: anchor,
        valueA: ca.raw,
        valueB: cb.raw,
        relDiff: Number(relDiff.toFixed(3)),
        coherence: gp.coherence,
        wedgeNorm: gp.wedgeNorm,
        detail: `跨轨数值张力（${tidA} vs ${tidB}）：围绕「${anchor}」，[${ca.sourceKey}] 给出 ${ca.raw}，而 [${cb.sourceKey}] 给出 ${cb.raw}（偏差 ${Math.round(relDiff * 100)}%，wedge=${gp.wedgeNorm.toFixed(2)}）`,
      })
      if (tensions.length >= 2) break
    }
    if (tensions.length >= 2) break
  }

  if (tensions.length === 0 && gp.alignedTerms.length > 0 && gp.wedgeNorm >= 0.45) {
    const polA = polaritySignal(trackText(outA))
    const polB = polaritySignal(trackText(outB))
    if (polA !== 0 && polB !== 0 && polA === -polB) {
      const anchor = gp.alignedTerms.slice(0, 3).join(' ')
      const srcA = outcomeResult(outA)?.sources?.[0]?.key || tidA
      const srcB = outcomeResult(outB)?.sources?.[0]?.key || tidB
      tensions.push({
        kind: 'polarity_conflict',
        trackA: tidA,
        trackB: tidB,
        sourceA: String(srcA),
        sourceB: String(srcB),
        entity: anchor,
        coherence: gp.coherence,
        wedgeNorm: gp.wedgeNorm,
        detail: `跨轨极性张力（${tidA} vs ${tidB}）：围绕「${anchor}」结论方向相反（[${srcA}] 与 [${srcB}]，wedge=${gp.wedgeNorm.toFixed(2)}），需补证核实边界条件`,
      })
    }
  }
  return tensions
}

export function analyzeTracksClifford(outcomes, options = {}) {
  const question = String(options.question || '')
  const shifts = Array.isArray(options.shifts) && options.shifts.length ? options.shifts : [1, 2]
  const betaGlobal = Number.isFinite(options.betaGlobal) ? options.betaGlobal : DEFAULT_GLOBAL_BETA
  const coherenceMax = Number.isFinite(options.coherenceMax) ? options.coherenceMax : DEFAULT_COHERENCE_MAX

  const valid = (Array.isArray(outcomes) ? outcomes : []).filter(o => {
    if (!o || o.error) return false
    const res = outcomeResult(o)
    return Boolean(res && ((res.sources && res.sources.length) || (res.findings && res.findings.length) || res.summary))
  })
  const k = valid.length
  if (k < 2) {
    return {
      enabled: true,
      trackCount: k,
      shifts: [],
      complexity: `O(${k})`,
      meanCoherence: 0,
      maxCoherence: 0,
      meanWedgeNorm: 0,
      coherenceThreshold: coherenceMax,
      semanticHomogenized: false,
      coherenceCore: [],
      ringInteractions: [],
      trackProfiles: {},
      wedgeTensions: [],
      ggrSourceScores: {},
    }
  }

  const effShifts = [...new Set(shifts.map(s => ((s % k) + k) % k).filter(s => s > 0 && s < k))].sort((a, b) => a - b)
  if (!effShifts.length) effShifts.push(1)

  const tids = valid.map((o, idx) => outcomeTrackId(o, idx))
  const texts = valid.map(trackText)
  const { vecs, idf } = buildTfIdfVectors(texts)

  // Global Mean Field C_glo = (1/K) Σ H_k
  let gloRaw = new Map()
  for (const v of vecs) gloRaw = addScaled(gloRaw, v, 1 / k)
  const cGlo = normalize(gloRaw)

  // Sparse Rolling Ring Interaction O(K·|S|)
  const ringInteractions = []
  const seenPairs = new Set()
  const claimsByIdx = valid.map((o, idx) => extractNumericClaims(o, tids[idx]))
  const wedgeTensions = []
  const coherences = []
  const wedges = []

  for (let i = 0; i < k; i += 1) {
    for (const s of effShifts) {
      const j = (i + s) % k
      const pk = i < j ? `${i}:${j}` : `${j}:${i}`
      if (seenPairs.has(pk)) continue
      seenPairs.add(pk)
      const gp = cliffordGeometricProduct(vecs[i], vecs[j], 5)
      coherences.push(gp.coherence)
      wedges.push(gp.wedgeNorm)
      ringInteractions.push({ shift: s, trackA: tids[i], trackB: tids[j], ...gp })
      wedgeTensions.push(...detectPairTensions(valid[i], valid[j], tids[i], tids[j], gp, claimsByIdx[i], claimsByIdx[j]))
    }
  }

  // Dual-Scale Local-Global Track Profiles: C_i = ΔH_i + β·C_glo
  const trackProfiles = {}
  for (let i = 0; i < k; i += 1) {
    let locRaw = new Map()
    for (const s of effShifts) locRaw = addScaled(locRaw, vecs[(i + s) % k], 1 / effShifts.length)
    const deltaH = addScaled(locRaw, vecs[i], -1)
    const hybridC = normalize(addScaled(deltaH, cGlo, betaGlobal))
    const gpGlo = cliffordGeometricProduct(vecs[i], cGlo, 5)
    const gpHyb = cliffordGeometricProduct(vecs[i], hybridC, 5)
    trackProfiles[tids[i]] = {
      globalCoherence: gpGlo.coherence,
      globalWedgeNorm: gpGlo.wedgeNorm,
      laplacianEnergy: Number(vecNorm(deltaH).toFixed(4)),
      uniqueEdgeTerms: gpGlo.uOrthogonalTerms,
      blindSpotTerms: gpHyb.vOrthogonalTerms,
      alignedCoreTerms: gpGlo.alignedTerms,
    }
  }

  // GGR Source Information Density
  const qVec = question ? vectorizeWithIdf(question, idf) : new Map()
  const ggrSourceScores = {}
  for (const o of valid) {
    const res = outcomeResult(o) || {}
    for (const src of res.sources || []) {
      const skey = String(src?.key || src?.url || '')
      if (!skey) continue
      const svec = vectorizeWithIdf(sourceText(src), idf)
      const cohG = Math.max(0, Math.min(1, dot(svec, cGlo)))
      const wedgeNov = Math.sqrt(Math.max(0, 1 - cohG * cohG))
      const qAlign = qVec.size ? Math.max(0, Math.min(1, dot(svec, qVec))) : 0.5
      const baseRel = Math.max(0.35, qAlign)
      ggrSourceScores[skey] = {
        ggrDensity: Number((baseRel * (0.45 * cohG + 0.55 * wedgeNov + 0.15)).toFixed(4)),
        coherence: Number(cohG.toFixed(4)),
        wedgeNovelty: Number(wedgeNov.toFixed(4)),
      }
    }
  }

  const meanCoherence = coherences.length ? Number((coherences.reduce((a, b) => a + b, 0) / coherences.length).toFixed(4)) : 0
  const maxCoherence = coherences.length ? Number(Math.max(...coherences).toFixed(4)) : 0
  const meanWedgeNorm = wedges.length ? Number((wedges.reduce((a, b) => a + b, 0) / wedges.length).toFixed(4)) : 0
  const coherenceCore = [...cGlo.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6).map(x => x[0])

  return {
    enabled: true,
    trackCount: k,
    shifts: effShifts,
    complexity: `O(${k}*${effShifts.length})`,
    meanCoherence,
    maxCoherence,
    meanWedgeNorm,
    coherenceThreshold: coherenceMax,
    semanticHomogenized: Boolean(coherences.length && meanCoherence >= coherenceMax),
    coherenceCore,
    ringInteractions,
    trackProfiles,
    wedgeTensions: wedgeTensions.slice(0, 6),
    ggrSourceScores,
  }
}

export function buildWorkerContextPacket(analysis, trackId = '') {
  if (!analysis || !analysis.enabled || (analysis.trackCount || 0) < 2) return ''
  const lines = [
    'Clifford Geometric Context (O(1) local-global summary; do not repeat saturated consensus):',
  ]
  if (Array.isArray(analysis.coherenceCore) && analysis.coherenceCore.length) {
    lines.push(`- Global Coherence Core (u·v already established): ${analysis.coherenceCore.slice(0, 6).join(', ')}`)
  }
  if (Array.isArray(analysis.wedgeTensions) && analysis.wedgeTensions.length) {
    lines.push('- Active Cross-Track Wedge Tensions (u∧v conflicts to verify):')
    for (const t of analysis.wedgeTensions.slice(0, 3)) {
      lines.push(`  * ${t.detail}`)
    }
  }
  const prof = analysis.trackProfiles?.[trackId]
  if (prof?.blindSpotTerms?.length) {
    lines.push(`- Orthogonal Wedge Direction (explore under-covered angles): ${prof.blindSpotTerms.slice(0, 5).join(', ')}`)
  }
  return lines.join('\n')
}

export function buildSynthesisBrief(analysis) {
  if (!analysis || !analysis.enabled || (analysis.trackCount || 0) < 2) return null
  return {
    complexity: analysis.complexity,
    meanCoherence: analysis.meanCoherence,
    meanWedgeNorm: analysis.meanWedgeNorm,
    semanticHomogenized: analysis.semanticHomogenized,
    coherenceCore: (analysis.coherenceCore || []).slice(0, 6),
    wedgeTensions: (analysis.wedgeTensions || []).slice(0, 6).map(t => ({
      kind: t.kind,
      tracks: [t.trackA, t.trackB],
      sources: [t.sourceA, t.sourceB],
      entity: t.entity,
      detail: t.detail,
    })),
  }
}
