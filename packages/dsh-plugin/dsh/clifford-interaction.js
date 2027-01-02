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
import {
  STOPWORDS, CJK_SEQ_RE, CJK_CHAR_RE, tokenize,
  outcomeTrackId, outcomeResult, isValidOutcome, trackText, sourceText,
  extractPeriod, extractNumericClaims, stancePolarity, detectPairTensions,
} from "./clifford-claims.js"

export { tokenize }

const DEFAULT_COHERENCE_MAX = 0.68
const DEFAULT_GLOBAL_BETA = 0.5
const RING_DIM = 64

const STOP_CHARS = new Set("的了在是和与及对为中上有不也就都而被将等或但并以为从到可能这那我其".split(""))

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
function shiftedWedge(hRing, cRing, shifts) {
  const d = hRing.length
  const wedges = []
  for (const s of shifts) {
    const cr = roll(cRing, s), hr = roll(hRing, s)
    for (let i = 0; i < d; i += 1) {
      wedges.push(hRing[i] * cr[i] - cRing[i] * hr[i])
    }
  }
  return wedges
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
  const wUv = shiftedWedge(projectRing(u), projectRing(v), shifts)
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
      const wDec = shiftedWedge(projectRing(vecs[i]), projectRing(vecs[j]), sWedge)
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
  const isRec = (idx) => {
    const tid = valid[idx].track_id || ""
    return tid.startsWith("wedge-reconcile") || tid.endsWith("-followup") || tid.endsWith("-gap")
      || valid[idx].clifford_mode === "wedge_reconcile" || valid[idx].clifford_mode === "gap_followup"
  }
  const pairGpCache = new Map(), seenPairClaim = new Set()
  for (const items of buckets.values()) {
    for (let a = 0; a < items.length; a += 1) {
      const [i, ca] = items[a]
      for (let b = a + 1; b < items.length; b += 1) {
        const [j, cb] = items[b]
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
      if (isRec(i) || isRec(j)) continue
      const ta = valid[i].track_id, tb = valid[j].track_id
      const gpT = ringInteractions.find(r => r.trackA === ta && r.trackB === tb) || cliffordGeometricProduct(vecs[i], vecs[j], { topK: 5, shifts: sDot })
      for (const t of detectPairTensions(valid[i], valid[j], gpT, [], [])) {
        if (t.kind === "polarity_conflict") rawTensions.push(t)
      }
    }
  }

  const dedup = new Map()
  for (const t of rawTensions) {
    const vals = [String(t.valueA || ""), String(t.valueB || "")].sort().join("|")
    const basis = t.kind === "numeric_conflict" && "basis" in t ? (t.basis || "") : ""
    const dk = t.kind === "numeric_conflict" ? `${t.kind}|${t.metric || ""}|${t.period || ""}|${basis}|${vals}` : `${t.kind}|${t.entity}`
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
