/**
 * clifford-team.js — 角色化子智能体研究团队（与 Python scripts/clifford_team.py 对等）。
 *
 * 六种明确职能角色 + 专属检索/精读/核验指令 + 上游证据交接（Stage 2+ 团队协同）。
 * 开关：ARGO_CLIFFORD_TEAM=0 退回无角色分工的旧派发。
 */

export const VALID_ROLES = Object.freeze([
  "primary_retriever", "deep_reader", "quant_auditor",
  "falsifier", "cross_lingual", "synthesizer",
])

const ROLE_SET = new Set(VALID_ROLES)

export const ROLE_DIRECTIVES = Object.freeze({
  primary_retriever: "Role=primary_retriever (一手检索员): Prioritize official filings, regulator/industry bodies, standards, original papers (arXiv/DOI) and company announcements. Prefer site: or official domains; set sourceType accurately (official/paper/filing). Do not cite SEO farms or repost chains.",
  deep_reader: "Role=deep_reader (全文精读员): Do not stop at SERP snippets. Use argo_fetch / web_fetch to open the most promising primary URLs, read actual tables/methodology/paragraphs, and record verbatim-grounded claims with concrete excerpts and explicit limitations.",
  quant_auditor: "Role=quant_auditor (数据口径审计员): For every number record its metric definition, time period, currency/unit scale, sample scope and actual-vs-forecast basis. When sources disagree, check gross-vs-net, geographic scope, hardware/precision (e.g. FP16 vs FP32), or period, and state the caliber explicitly.",
  falsifier: "Role=falsifier (反方证伪员): Actively seek disconfirming evidence, negative results, failed replications, delays, cost blowouts and boundary conditions under which the mainstream thesis breaks. Record specific falsification signals and separate opinion from documented failures.",
  cross_lingual: "Role=cross_lingual (跨语言对照员): Search authoritative sources in English and the original language of the field (and compare with Chinese-language reporting). Reconcile terminology translations and flag where cross-language figures or claims diverge in meaning or scope.",
  synthesizer: "Role=synthesizer (集中综合员): Reconcile established consensus, cross-verified numbers and residual conflicts. Cite only ledger keys [S#], never merge conflicting calibers silently, and downgrade claims whose gates cap them.",
})

const GENERIC_TERMS = new Set([
  "报告", "指出", "官方", "公司", "行业", "研究", "显示", "主要", "数据", "情况", "分析", "市场",
  "来源", "信息", "内容", "进行", "相关", "通过", "以及", "一个", "这些", "这个", "可以", "认为",
  "report", "analysis", "study", "official", "source", "sources", "company", "industry",
])

export function teamRolesEnabled(env = process.env) {
  const raw = String(env.ARGO_CLIFFORD_TEAM ?? "1").trim().toLowerCase()
  return !(["0", "false", "no", "off", "disable", "disabled"].includes(raw))
}

export function cliffordInteractionEnabled(env = process.env) {
  const raw = String(env.ARGO_CLIFFORD_INTERACTION ?? "1").trim().toLowerCase()
  return !(["0", "false", "no", "off", "disable", "disabled"].includes(raw))
}

export function normalizeRole(raw) {
  const r = String(raw || "").trim().toLowerCase().replace(/-/g, "_")
  return ROLE_SET.has(r) ? r : ""
}

export function rolePromptDirective(role) {
  const r = normalizeRole(role) || "primary_retriever"
  return ROLE_DIRECTIVES[r] || ROLE_DIRECTIVES.primary_retriever
}

export function roleForTrack(track, fallback = "") {
  if (!track || typeof track !== "object") return fallback || "primary_retriever"
  const explicit = normalizeRole(track.role)
  if (explicit) return explicit
  const head = [track.id, track.trackId, track.track_id, track.title, track.rationale].filter(Boolean).join(" ").toLowerCase()
  if (/(counter|risk|falsif|skeptic|critique|bear|争议|风险|证伪|质疑|反例|局限|批判|挑战)/.test(head)) return "falsifier"
  if (/(cross.?lingual|global|international|english|multilingual|国际|全球|英文|跨语言|海外|外文)/.test(head)) return "cross_lingual"
  if (/(data|quant|market|sizing|cost|margin|price|benchmark|metrics|数据|测算|规模|成本|价格|利润|良率|量化|财务)/.test(head)) return "quant_auditor"
  if (/(method|mechanism|deep|paper|tech|architecture|方法|机制|技术|原理|精读|路线)/.test(head)) return "deep_reader"
  if (/(primary|official|definition|fact|survey|一手|官方|定义|事实|综述|文献|政策|法规)/.test(head)) return "primary_retriever"
  return fallback || "primary_retriever"
}

export function assignTeamRoles(tracks) {
  const out = []
  const used = new Set()
  const cycle = ["primary_retriever", "quant_auditor", "deep_reader", "falsifier", "cross_lingual"]
  for (let idx = 0; idx < (tracks || []).length; idx += 1) {
    const item = { ...tracks[idx] }
    const explicit = normalizeRole(item.role)
    let role = explicit || roleForTrack(item, cycle[idx % cycle.length])
    if (!explicit && role === "primary_retriever" && used.has(role)) {
      const alt = cycle.find(c => !used.has(c))
      if (alt) role = alt
    }
    used.add(role)
    item.role = role
    if (!item.role_directive) item.role_directive = rolePromptDirective(role)
    out.push(item)
  }
  return out
}

export function cleanQueryTerms(terms, limit = 3) {
  const rawList = (Array.isArray(terms) ? terms : []).map(t => String(t || "").trim()).filter(Boolean)
  const cleaned = []
  for (let term of rawList) {
    if (term.length < 2 || /^\d+$/.test(term) || GENERIC_TERMS.has(term)) continue
    if (/^[\W_]+$/.test(term)) continue
    if (term.length === 2 && /[的是为在和与了及于或将把被这那其不也就都]/.test(term)) continue
    if (rawList.some(other => other !== term && other.includes(term))) continue
    term = term.replace(/(达到|延续增长态势|保持|有所|为)$/, "").trim()
    if (term.length < 2 || GENERIC_TERMS.has(term)) continue
    if (cleaned.includes(term)) continue
    cleaned.push(term)
    if (cleaned.length >= Math.max(1, limit)) break
  }
  return cleaned
}

export function buildUpstreamDigest(outcomesOrResults, dependsOn, maxChars = 700, maxItemsPerTrack = 3) {
  const deps = (Array.isArray(dependsOn) ? dependsOn : []).map(String).filter(Boolean)
  if (!deps.length) return ""
  const norm = (outcomesOrResults || []).map(o => {
    if (o && o.track && (o.result || o.error)) {
      return o.result ? { ...o.result, track_id: o.track.id, depends_on: o.track.depends_on || [] } : { track_id: o.track.id, error: o.error }
    }
    return o || {}
  })
  const byTid = new Map(norm.map(r => [String(r.track_id || r.trackId || ""), r]))
  const blocks = []
  for (const d of deps) {
    const row = byTid.get(d)
    if (!row || row.error) continue
    const lines = [`[Upstream track ${d}] ${String(row.summary || "").slice(0, 180)}`]
    const urls = row.finding_urls || []
    ;(row.findings || []).slice(0, maxItemsPerTrack).forEach((f, idx) => {
      const u = urls[idx] || ""
      lines.push(`  - ${String(f).slice(0, 200)}` + (u ? ` (${u})` : ""))
    })
    blocks.push(lines.join("\n"))
  }
  if (!blocks.length) return ""
  return ("Upstream Team Evidence Handoff (build on these verified findings instead of re-searching them):\n" + blocks.join("\n\n")).slice(0, maxChars)
}

export function buildTeamWorkerPrompt(track, question, { stageIndex = 0, upstreamResults = [], cliffordPacket = "", maxSources = 8 } = {}) {
  const role = normalizeRole(track?.role) || roleForTrack(track)
  const directive = track?.role_directive || rolePromptDirective(role)
  const lines = [
    "You are one specialist worker in an evidence-first Wide Research team.",
    `Main question: ${question}`,
    `Your role (${role}): ${directive}`,
    `Your dedicated track (${track?.id || track?.trackId || ""}): ${track?.title || ""}`,
    `Track question: ${track?.question || ""}`,
    `Why this track exists: ${track?.rationale || ""}`,
  ]
  if (stageIndex > 0) {
    const up = buildUpstreamDigest(upstreamResults, track?.depends_on || [])
    if (up) lines.push(up)
  }
  if (cliffordPacket) lines.push(cliffordPacket)
  lines.push(
    `Return at most ${maxSources} sources. Every source requires a real URL and a concrete supported claim, with period, unit, metric definition and actual-vs-forecast basis for numbers.`,
    "If your track contains conflicting numbers, explain whether they come from different metrics, periods, currencies or calibers.",
    "Record disagreements and evidence gaps. Do not call wide_research or delegate to another agent.",
    "Return only JSON conforming to the output schema.",
  )
  return lines.join("\n")
}
