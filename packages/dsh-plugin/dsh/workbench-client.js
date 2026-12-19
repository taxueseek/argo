const STATE_KEY = 'argo-workbench:state.v1'
const CONFIG_NS = 'wide-research'
const REFRESH_TIME_OPTIONS = ['07:00', '08:00', '08:30', '09:00', '12:00', '18:00', '20:00', '22:00']
const DEFAULT_REFRESH_TIME = '08:30'
const DEPTH_AXES = [
  { id: 'search', label: '快速搜索', en: 'Quick Search', desc: '秒级汇总多方来源，先给结论再列出处', ph: '搜任何问题、概念、报错或资料（Enter 发送，Shift+Enter 换行）…' },
  { id: 'deep', label: '深度研究', en: 'Deep Research', desc: '抓取原文核对细节，把单个问题查透', ph: '输入需要核对真假或深入调研的问题…' },
  { id: 'wide', label: '广泛研究', en: 'Wide Research', desc: '从多个角度同时调研并交叉核对，生成完整报告', ph: '输入需要全面调研的复杂问题，生成带来源清单的报告…' },
]
const SCOPE_AXES = [
  { id: 'web', label: '全网', en: 'Web' },
  { id: 'local', label: '本机文件', en: 'Local' },
  { id: 'hybrid', label: '全网 + 本机', en: 'Web + Local' },
]
const FALLBACK_DOMAIN_PACKS = [
  { id: 'general', labelZh: '通用', labelEn: 'General', descZh: '日常查资料、核对真假、了解多方观点', samples: { zh: ['今日科技与 AI 行业重要进展', '核验某项公开行业统计数据的原始官方出处'] } },
  { id: 'academic', labelZh: '科研学术', labelEn: 'Academic', descZh: '找论文、理清研究方法、实验数据与争议', samples: { zh: ['推理时计算扩展方法最新研究综述与实验对比', '多智能体协作与检索增强生成前沿论文梳理'] } },
  { id: 'industry', labelZh: '行业与公司', labelEn: 'Industry', descZh: '看市场规模、产业链、竞争格局与风险', samples: { zh: ['AI 算力液冷赛道市场规模、毛利率与竞争格局', '中国低空经济产业链与商业化进度深度行研'] } },
  { id: 'tech', labelZh: '科技与开发', labelEn: 'Tech', descZh: '查技术原理、性能对比、选型与避坑', samples: { zh: ['主流本地全文检索与向量数据库选型对比', '开源 Agent 沙箱隔离方案架构与安全边界评测'] } },
  { id: 'sports', labelZh: '体育赛事', labelEn: 'Sports', descZh: '看赛程战报、球队数据、伤病与转会动态', samples: { zh: ['NBA 本周争冠热门球队伤病报告与季后赛对位分析', '英超争冠与欧冠席位最新积分走势与关键伤停盘点'] } },
]
const INTENT_CHIPS = [
  { id: 'verify', label: '核对真假', depth: 'deep' },
  { id: 'compare', label: '方案对比', depth: 'deep' },
  { id: 'hotspot', label: '看热点脉络', depth: 'search' },
]
const EVIDENCE_TIER_META = {
  verified: { zh: '原文已核验', en: 'Verified', bg: '#ecfdf5', color: '#047857' },
  inferred: { zh: '多方印证', en: 'Corroborated', bg: '#eff6ff', color: '#1d4ed8' },
  unverified: { zh: '单方来源', en: 'Single Source', bg: 'var(--aw-sunken)', color: 'var(--aw-text-3)' },
}
const pickSample = (samples) => {
  const list = Array.isArray(samples) ? samples : (Array.isArray(samples?.zh) ? samples.zh : [])
  return list.length ? list[Math.floor(Math.random() * list.length)] : ''
}
let mdModule = null; let mdPromise = null
let intelViewFactory = null; let intelPromise = null
function injectStyle() {
  if (typeof document === 'undefined' || !mdModule) return; if (document.getElementById('argo-wb-style')) return; const el = document.createElement('style'); el.id = 'argo-wb-style'
  el.textContent = mdModule.CSS; document.head.appendChild(el)
}
function loadMdModule() {
  if (mdModule) { injectStyle(); return Promise.resolve(mdModule) }
  if (!mdPromise) mdPromise = import('/argo/workbench-md.js').then((mod) => { mdModule = mod; injectStyle(); return mod }).catch((err) => { mdPromise = null; throw err })
  return mdPromise
}
function loadIntelViewFactory(react) {
  if (intelViewFactory) return Promise.resolve(intelViewFactory)
  if (!intelPromise) intelPromise = import('/argo/workbench-intel.js').then((mod) => { intelViewFactory = mod.createIntelWorkbenchView(react); return intelViewFactory }).catch((err) => { intelPromise = null; throw err })
  return intelPromise
}
function renderMarkdownLazy(h, markdown, cards, onCite) {
  return mdModule && typeof mdModule.renderMarkdown === 'function' ? mdModule.renderMarkdown(h, markdown, cards, onCite) : markdown
}
function readStorage(key, fallback) {
  try {
    const raw = window.localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback
  } catch { return fallback }
}
function writeStorage(key, value) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value))
  } catch {  }
}
function safeGetService(ctx, key) {
  try {
    if (typeof ctx?.get === 'function') return ctx.get(key)
    return ctx?.[key]
  } catch { return undefined }
}
function configForm(ctx) {
  try {
    return safeGetService(ctx, 'configForms')?.get?.(CONFIG_NS)
  } catch { return undefined }
}
function readSwitch(ctx, key, fallback) { const snapshot = configForm(ctx)?.getSnapshot?.(); const value = snapshot && snapshot.value ? snapshot.value[key] : undefined; return value === undefined ? fallback : value !== false }
async function writeSwitch(ctx, key, next) {
  const form = configForm(ctx); if (!form || typeof form.set !== 'function') return false
  try {
    return await form.set(key, next)
  } catch { return false }
}
function formatInterval(mins) {
  if (mins >= 43200) return '每月一次'; if (mins >= 10080) return '每周一次'; if (mins >= 1440) return '每日一次'
  return mins >= 60 ? `每 ${Math.round(mins / 60)} 小时` : `每 ${mins} 分钟`
}
function formatTime(iso) {
  if (!iso) return '尚未运行'
  try {
    const d = new Date(iso)
    return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  } catch { return iso }
}
export function createWorkbenchApp(ctx, react, externalBridge = null) {
  const h = react.createElement
  const { useState, useEffect, useRef } = react
  function LazyIntelView(props) {
    const [View, setView] = useState(null)
    useEffect(() => {
      let alive = true
      loadIntelViewFactory(react).then((factory) => { if (alive) setView(() => factory) }).catch(() => {})
      return () => { alive = false }
    }, [])
    if (!View) return h('div', { className: 'aw-root' }, h('div', { style: { padding: '24px', color: 'var(--aw-text-3)', fontSize: '13px' } }, props.lang === 'en' ? 'Loading Intelligence Hub…' : '正在加载情报追踪…'))
    return h(View, props)
  }
  let pendingExternal = null; const listeners = new Set()
  const requestSearch = (query, mode = 'general') => {
    if (externalBridge && typeof externalBridge.requestSearch === 'function') return externalBridge.requestSearch(query, mode)
    const clean = String(query || '').trim(); if (!clean) return false
    pendingExternal = { query: clean, mode }
    for (const fn of listeners) fn(pendingExternal); return true
  }
  const resolveLang = () => {
    const loc = safeGetService(ctx, 'locale'); const active = loc?.getSnapshot?.()?.active || (typeof navigator !== 'undefined' ? navigator.language : 'zh')
    return String(active).toLowerCase().startsWith('en') ? 'en' : 'zh'
  }
  function WorkbenchApp(slotProps = {}) {
    const { SessionProvider, renderSlot } = slotProps
    const [initialSaved] = useState(() => readStorage(STATE_KEY, null)); const [pillOn, setPillOn] = useState(() => readSwitch(ctx, 'selectionPill', true))
    const [mdReady, setMdReady] = useState(() => Boolean(mdModule))
    useEffect(() => {
      const form = configForm(ctx); if (!form || typeof form.subscribe !== 'function') return undefined; return form.subscribe(() => setPillOn(readSwitch(ctx, 'selectionPill', true)))
    }, [])
    useEffect(() => {
      if (mdModule) { setMdReady(true); return undefined }
      let alive = true
      loadMdModule().then(() => { if (alive) setMdReady(true) }).catch(() => {})
      return () => { alive = false }
    }, [])
    useEffect(() => {
      if (!externalBridge) return undefined
      const trigger = (req) => { if (req && req.query && startSearchRef.current) startSearchRef.current(req.query, req.mode || 'general') }
      const pending = typeof externalBridge.consumePending === 'function' ? externalBridge.consumePending() : null
      if (pending) trigger(pending)
      return typeof externalBridge.subscribe === 'function' ? externalBridge.subscribe(trigger) : undefined
    }, [])
    const [lang, setLang] = useState(resolveLang); const [view, setView] = useState('home'); const [input, setInput] = useState(''); const [activeQuery, setActiveQuery] = useState(() => initialSaved?.query || '')
    const [mode, setMode] = useState('general')
    const [depth, setDepth] = useState('search'); const [domain, setDomain] = useState('general'); const [scope, setScope] = useState('web')
    const [domainPacks, setDomainPacks] = useState(FALLBACK_DOMAIN_PACKS)
    const [suggestions, setSuggestions] = useState([])
    const [hotspotMeta, setHotspotMeta] = useState({ refreshTime: '08:30', lastRefreshedAt: '' })
    const [hotspotBusy, setHotspotBusy] = useState(false); const [hotspotNote, setHotspotNote] = useState(''); const [cards, setCards] = useState(() => initialSaved?.cards || [])
    const [turns, setTurns] = useState(() => initialSaved?.turns || []); const [stageText, setStageText] = useState(''); const [loading, setLoading] = useState(false); const [filter, setFilter] = useState('all')
    const [flashId, setFlashId] = useState(''); const [followup, setFollowup] = useState(''); const [popover, setPopover] = useState(null); const [diagItems, setDiagItems] = useState([])
    const [healthInfo, setHealthInfo] = useState(null); const [gateResult, setGateResult] = useState(null); const [clarifyInfo, setClarifyInfo] = useState(null)
    const [evidenceSummary, setEvidenceSummary] = useState(null); const [watches, setWatches] = useState([]); const [watchQuery, setWatchQuery] = useState(''); const [watchInterval, setWatchInterval] = useState(1440)
    const [funnelInfo, setFunnelInfo] = useState(null); const [searchWarnings, setSearchWarnings] = useState([]); const [exportNote, setExportNote] = useState('')
    const [watchBusyId, setWatchBusyId] = useState(''); const [leftTab, setLeftTab] = useState('summary')
    const [nativeSession, setNativeSession] = useState(null); const [sessionBusy, setSessionBusy] = useState(false); const [sessionError, setSessionError] = useState('')
    const inputRef = useRef(null); const esRef = useRef(null); const abortRef = useRef(null)
    const modeRef = useRef(mode); const startSearchRef = useRef(null); const suggestSeqRef = useRef(0)
    const sessionLeaseRef = useRef(null); const sessionRevRef = useRef(0)
    const pendingDeltaRef = useRef(''); const rafRef = useRef(0)
    modeRef.current = mode
    const flushPendingDelta = () => {
      if (rafRef.current) { cancelAnimationFrame(rafRef.current); rafRef.current = 0 }
      const chunk = pendingDeltaRef.current; if (!chunk) return
      pendingDeltaRef.current = ''
      setTurns(prev => {
        const next = [...prev]; const last = next[next.length - 1]
        if (last && last.role === 'assistant') next[next.length - 1] = { ...last, text: last.text + chunk }
        return next
      })
    }
    const queueAnswerDelta = (delta) => {
      if (!delta) return
      pendingDeltaRef.current += delta
      if (typeof requestAnimationFrame !== 'function') { flushPendingDelta(); return }
      if (!rafRef.current) rafRef.current = requestAnimationFrame(flushPendingDelta)
    }
    const releaseNativeSession = () => {
      sessionRevRef.current += 1
      const lease = sessionLeaseRef.current; sessionLeaseRef.current = null
      if (lease && !lease.released) { lease.released = true; try { lease.value?.release?.() } catch {} }
      setNativeSession(null); setSessionError(''); setLeftTab('summary')
    }
    const pickLocalPath = () => {
      const bridge = typeof window !== 'undefined' ? window.__DSH_HOST_PATHS__ : null
      if (typeof bridge?.pathFor !== 'function') return
      const el = document.createElement('input'); el.type = 'file'; el.style.display = 'none'
      const cleanup = () => { try { el.remove() } catch {} }
      el.addEventListener('cancel', cleanup, { once: true })
      el.addEventListener('change', () => {
        const file = el.files?.[0]; cleanup(); if (!file) return
        try {
          const p = bridge.pathFor(file)
          if (typeof p === 'string' && p.trim()) { setInput(p.trim()); setMode('local'); inputRef.current?.focus?.() }
        } catch {}
      }, { once: true })
      document.body.append(el); el.click()
    }
    const openNativeSession = async (extraQuestion = '', override = null) => {
      const targetQuery = String(override?.query ?? activeQuery ?? '').trim()
      if (!targetQuery || sessionBusy) return
      if (!override && nativeSession?.sessionId && !extraQuestion) { setLeftTab('session'); return }
      const turnRev = ++sessionRevRef.current
      setSessionBusy(true); setSessionError('')
      try {
        const firstAnswer = override?.answer ?? (turns.find(t => t.role === 'assistant')?.text || '')
        const targetCards = Array.isArray(override?.cards) ? override.cards : cards
        const targetMode = override?.mode || mode
        const res = await fetch('/argo/api/native-session', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: targetQuery, mode: targetMode, answer: firstAnswer, cards: targetCards, question: extraQuestion }),
        })
        const data = await res.json().catch(() => ({}))
        if (!res.ok || !data.sessionId) throw new Error(data.message || data.error || `HTTP ${res.status}`)
        if (turnRev !== sessionRevRef.current) return
        const sessionsSvc = typeof ctx?.get === 'function' ? ctx.get('sessions') : ctx?.sessions
        if (SessionProvider && renderSlot && typeof sessionsSvc?.retain === 'function') {
          const prevLease = sessionLeaseRef.current; sessionLeaseRef.current = null
          if (prevLease && !prevLease.released) { prevLease.released = true; try { prevLease.value?.release?.() } catch {} }
          const retained = sessionsSvc.retain(data.sessionId, { source: 'argo-workbench', facets: { conversation: true } })
          const lease = { value: retained, released: false }
          sessionLeaseRef.current = lease
          await retained.ready
          if (turnRev !== sessionRevRef.current) { if (!lease.released) { lease.released = true; retained.release?.() }; return }
          setNativeSession({ sessionId: data.sessionId, title: data.title, reference: retained })
          setLeftTab('session')
        } else {
          setNativeSession({ sessionId: data.sessionId, title: data.title, reference: null })
          ctx?.get?.('uiSession')?.selectSession?.(data.sessionId)
          ctx?.get?.('layout')?.selectPanel?.('conversation')
        }
      } catch (err) {
        if (turnRev === sessionRevRef.current) setSessionError(err?.message || '无法打开 DSH 原生会话')
      } finally {
        if (turnRev === sessionRevRef.current) setSessionBusy(false)
      }
    }
    useEffect(() => {
      if (loading) return undefined
      const t = setTimeout(() => {
        writeStorage(STATE_KEY, { query: activeQuery, mode, cards, turns })
      }, 400)
      return () => clearTimeout(t)
    }, [activeQuery, mode, cards, turns, loading])
    const refreshWatches = async () => {
      try {
        const res = await fetch('/argo/api/watches'); const data = await res.json(); if (Array.isArray(data.items)) setWatches(data.items)
      } catch {  }
    }
    const refreshSuggestions = async (targetMode = mode, targetLang = lang, shuffle = false) => {
      const seq = ++suggestSeqRef.current
      try {
        const res = await fetch(`/argo/api/suggestions?mode=${encodeURIComponent(targetMode)}&lang=${encodeURIComponent(targetLang)}&shuffle=${shuffle ? '1' : '0'}`)
        const data = await res.json()
        if (seq === suggestSeqRef.current && Array.isArray(data?.items)) {
          setSuggestions(data.items)
          if (data.meta) setHotspotMeta(prev => ({ ...prev, ...data.meta }))
        }
      } catch {  }
    }
    useEffect(() => {
      const loc = safeGetService(ctx, 'locale'); if (!loc?.subscribe) return undefined; return loc.subscribe(() => setLang(resolveLang()))
    }, [])
    useEffect(() => {
      refreshSuggestions(mode, lang, false)
    }, [mode, lang])
    useEffect(() => {
      refreshWatches()
      fetch('/argo/api/domain-packs').then(r => r.json()).then(d => {
        if (Array.isArray(d?.packs) && d.packs.length) setDomainPacks(d.packs)
      }).catch(() => {})
    }, [])
    const startSearch = (qText, targetMode = mode, refresh = false, overrides = null) => {
      const q = String(qText || '').trim(); if (!q) return
      const nextDepth = overrides?.depth || depth
      const nextDomain = overrides?.domain || domain
      const nextScope = overrides?.scope || scope
      if (esRef.current) { esRef.current.close(); esRef.current = null }
      if (abortRef.current) { abortRef.current.abort(); abortRef.current = null }
      pendingDeltaRef.current = ''; if (rafRef.current) { cancelAnimationFrame(rafRef.current); rafRef.current = 0 }
      releaseNativeSession()
      setView('result'); setActiveQuery(q); setInput(q); setMode(targetMode)
      setDepth(nextDepth); setDomain(nextDomain); setScope(nextScope)
      setCards([])
      setTurns([{ role: 'assistant', text: '' }])
      setStageText('正在连接 Argo 多源检索引擎…'); setLoading(true); setFilter('all'); setPopover(null)
      setGateResult(null); setClarifyInfo(null); setEvidenceSummary(null); setFunnelInfo(null); setSearchWarnings([]); setExportNote('')
      const url = `/argo/api/stream?q=${encodeURIComponent(q)}&mode=${encodeURIComponent(targetMode)}&depth=${encodeURIComponent(nextDepth)}&domain=${encodeURIComponent(nextDomain)}&scope=${encodeURIComponent(nextScope)}&refresh=${refresh ? '1' : '0'}`
      const es = new EventSource(url); esRef.current = es
      const parse = (ev) => { try { return JSON.parse(ev.data) } catch { return {} } }
      es.addEventListener('status', (ev) => { const d = parse(ev); if (d.message) setStageText(d.message) })
      es.addEventListener('clarify', (ev) => { const d = parse(ev); if (d && (d.explanation || d.ambiguities?.length)) setClarifyInfo(d) })
      es.addEventListener('evidence', (ev) => { const d = parse(ev); if (d && (d.crossValidation || d.summary)) setEvidenceSummary(d) })
      es.addEventListener('cards', (ev) => {
        const d = parse(ev)
        if (Array.isArray(d.cards)) setCards(d.cards)
        if (d.funnel && typeof d.funnel === 'object') setFunnelInfo(d.funnel)
        if (Array.isArray(d.warnings) && d.warnings.length) setSearchWarnings(d.warnings)
      })
      es.addEventListener('gate', (ev) => { const d = parse(ev); if (typeof d.passed === 'boolean') setGateResult(d) })
      es.addEventListener('answer', (ev) => {
        const d = parse(ev); if (!d.delta) return
        queueAnswerDelta(d.delta)
      })
      es.addEventListener('answer-status', (ev) => { const d = parse(ev); if (d.message) setStageText(d.message) })
      es.addEventListener('done', () => { flushPendingDelta(); setLoading(false); setStageText(''); es.close(); esRef.current = null })
      es.addEventListener('failure', (ev) => { flushPendingDelta(); const d = parse(ev); setLoading(false); setStageText(`检索出错：${d.message || '未知错误'}`); es.close(); esRef.current = null })
      es.onerror = () => {
        flushPendingDelta(); es.close()
        if (esRef.current === es) { esRef.current = null; setLoading(false) }
      }
    }
    startSearchRef.current = startSearch
    useEffect(() => {
      const handler = (req) => {
        if (!req) return; pendingExternal = null
        startSearchRef.current?.(req.query, req.mode || modeRef.current)
      }
      listeners.add(handler); if (pendingExternal) handler(pendingExternal)
      return () => {
        listeners.delete(handler)
        if (esRef.current) esRef.current.close()
        if (abortRef.current) abortRef.current.abort()
        if (rafRef.current) cancelAnimationFrame(rafRef.current)
        const lease = sessionLeaseRef.current; sessionLeaseRef.current = null
        if (lease && !lease.released) { lease.released = true; try { lease.value?.release?.() } catch {} }
      }
    }, [])
    const handleFollowup = async (e) => {
      e.preventDefault(); const q = followup.trim(); if (!q || loading) return; setFollowup('')
      setLoading(true); setStageText('正在结合当前证据回答追问…'); const historySnapshot = [...turns]
      setTurns(prev => [...prev, { role: 'user', text: q }, { role: 'assistant', text: '' }])
      const ac = new AbortController(); abortRef.current = ac; let failedMsg = ''
      try {
        const res = await fetch('/argo/api/followup', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: activeQuery, mode, cards, history: historySnapshot, question: q }),
          signal: ac.signal,
        })
        if (!res.ok || !res.body) {
          failedMsg = `追问失败（HTTP ${res.status}）`
          return
        }
        const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = ''
        while (true) {
          const { value, done } = await reader.read()
          if (done) break
          buf += dec.decode(value, { stream: true })
          const parts = buf.split('\n\n'); buf = parts.pop() || ''
          for (const chunk of parts) {
            const evMatch = chunk.match(/^event:\s*(.+)$/m); const dataMatch = chunk.match(/^data:\s*(.+)$/m); if (!dataMatch) continue; const evName = evMatch ? evMatch[1].trim() : 'message'
            let payload
            try { payload = JSON.parse(dataMatch[1]) } catch { continue }
            if (evName === 'answer' && payload.delta) {
              queueAnswerDelta(payload.delta)
            } else if (evName === 'failure' && payload.message) {
              failedMsg = `追问出错：${payload.message}`
            }
          }
        }
        flushPendingDelta()
      } catch (err) {
        if (!ac.signal.aborted) {
          failedMsg = `追问连接中断：${err?.message || '网络异常'}`
        }
      } finally {
        if (abortRef.current === ac) { abortRef.current = null; setLoading(false); setStageText(failedMsg) }
      }
    }
    const createWatch = async (qStr, targetMode = mode, mins = watchInterval) => {
      const q = String(qStr || '').trim(); if (!q) return
      try {
        const res = await fetch('/argo/api/watches', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: q, mode: targetMode, intervalMinutes: mins }),
        })
        const data = await res.json(); if (Array.isArray(data.items)) setWatches(data.items); setWatchQuery(''); setPopover('watch')
      } catch {  }
    }
    const runWatchNow = async (id) => {
      setWatchBusyId(id)
      try {
        const res = await fetch('/argo/api/watches/run', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id }),
        })
        const data = await res.json(); if (Array.isArray(data.items)) setWatches(data.items)
      } finally { setWatchBusyId('') }
    }
    const deleteWatch = async (id) => {
      try {
        const res = await fetch(`/argo/api/watches?id=${encodeURIComponent(id)}`, { method: 'DELETE' })
        const data = await res.json(); if (Array.isArray(data.items)) setWatches(data.items)
      } catch {  }
    }
    const openWatchResult = (w) => {
      setView('result'); setActiveQuery(w.query); setInput(w.query); setMode(w.mode || 'general')
      setCards(Array.isArray(w.lastCards) ? w.lastCards : [])
      setTurns([{ role: 'assistant', text: w.lastSummary || '该主题尚未生成摘要，可点击「立即执行」或「强制刷新」。' }])
      setPopover(null)
    }
    const exportResultMarkdown = async () => {
      const answerTurns = turns.filter(t => t.role === 'assistant' && t.text)
      const latestAnswer = answerTurns.length ? answerTurns[answerTurns.length - 1].text : ''
      if (!activeQuery || !cards.length) { setExportNote('暂无可导出的结果'); return }
      const sourceLines = cards.map(c => `- [${c.index}] [${c.title || c.url}](${c.url})（${c.source || 'web'}${c.verified ? ' · 已核验' : ''}）`)
      const funnelText = funnelInfo
        ? `\n\n> 检索漏斗：${['routed', 'called', 'returned', 'deduped', 'serp_dropped', 'filtered', 'kept'].filter(k => k in funnelInfo).map(k => `${k} ${funnelInfo[k]}`).join(' → ')}`
        : ''
      const md = `# ${activeQuery}\n\n- 模式：${currentDepthObj.label} · ${currentDomainObj.labelZh}\n- 来源：${cards.length} 条${funnelText}\n\n## 结论\n\n${latestAnswer || '（无模型直出结果）'}\n\n## 来源账本\n\n${sourceLines.join('\n')}\n\n## 历史轮次\n\n${turns.map(t => `${t.role === 'user' ? '问' : '答'}：${t.text}`).join('\n\n')}\n`
      try {
        const res = await fetch('/argo/api/note-study', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ payload: { query: activeQuery, mode, markdown: md, cards }, title: activeQuery }),
        })
        const data = await res.json().catch(() => ({}))
        if (!res.ok) throw new Error(data.message || data.error || `HTTP ${res.status}`)
        setExportNote(data.path ? `已导出：${data.path}` : '已保存为笔记')
      } catch (err) {
        try {
          const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' })
          const url = URL.createObjectURL(blob)
          const a = document.createElement('a'); a.href = url; a.download = `${activeQuery.slice(0, 40) || 'argo-result'}.md`; a.click()
          setTimeout(() => URL.revokeObjectURL(url), 1000)
          setExportNote('已下载 Markdown（服务端保存失败，已回落本地下载）')
        } catch { setExportNote(`导出失败：${err?.message || err}`) }
      }
    }
    const scrollToCard = (cardId) => {
      const el = document.getElementById(`aw-${cardId}`)
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' })
        setFlashId(cardId); setTimeout(() => setFlashId(''), 1400)
      }
    }
    const refreshHealth = async () => {
      try {
        const res = await fetch('/argo/api/health'); const data = await res.json(); if (data?.ok) setHealthInfo(data)
      } catch {  }
    }
    const openDebug = async () => {
      const next = popover === 'debug' ? null : 'debug'; setPopover(next)
      if (next === 'debug') {
        refreshHealth()
        try {
          const res = await fetch('/argo/api/diagnostics'); const data = await res.json(); setDiagItems(data.items || [])
        } catch {  }
      }
    }
    const toggleWatchPanel = () => { const next = popover === 'watch' ? null : 'watch'; setPopover(next); if (next === 'watch') refreshWatches() }
    const toggleSettingsPanel = () => { const next = popover === 'settings' ? null : 'settings'; setPopover(next); if (next === 'settings') refreshHealth() }
    const updateHotspotRefreshTime = async (refreshTime) => {
      setHotspotMeta(prev => ({ ...prev, refreshTime }))
      try {
        const res = await fetch('/argo/api/suggestions/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refreshTime }),
        })
        const data = await res.json()
        if (data?.ok) {
          const sched = { refreshTime: data.refreshTime, lastRefreshedAt: data.lastRefreshedAt }
          setHotspotMeta(sched)
          setHealthInfo(prev => ({ ...(prev || {}), hotspotSchedule: sched }))
        }
      } catch {  }
    }
    const refreshHotspotsNow = async () => {
      if (hotspotBusy) return; setHotspotBusy(true)
      try {
        const res = await fetch('/argo/api/suggestions/config', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refreshNow: true }),
        })
        const data = await res.json()
        if (data?.skipped === 'lock_busy') {
          setHotspotNote(lang === 'en' ? 'Another host is refreshing…' : '另一宿主刷新中…'); window.setTimeout(() => setHotspotNote(''), 8000)
        } else if (data?.ok) {
          setHotspotNote('')
          const sched = { refreshTime: data.refreshTime, lastRefreshedAt: data.lastRefreshedAt }
          setHotspotMeta(sched)
          setHealthInfo(prev => ({ ...(prev || {}), hotspotSchedule: sched }))
        }
        await refreshSuggestions(modeRef.current, lang, false)
      } catch {  } finally { setHotspotBusy(false) }
    }
    const toggleArgoSearch = async () => {
      const current = Boolean((healthInfo?.argoSearch ?? healthInfo?.egoSearch)?.enabled)
      try {
        const res = await fetch('/argo/api/argo-search', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ enabled: !current }),
        })
        const data = await res.json()
        if (data?.ok) setHealthInfo(prev => ({ ...(prev || {}), egoSearch: data.argoSearch ?? data.egoSearch, argoSearch: data.argoSearch ?? data.egoSearch }))
      } catch {  }
    }
    const toggleSelectionPref = async () => { const next = !pillOn; setPillOn(next); const ok = await writeSwitch(ctx, 'selectionPill', next); if (!ok) setPillOn(readSwitch(ctx, 'selectionPill', true)) }
    const currentDepthObj = DEPTH_AXES.find(d => d.id === depth) || DEPTH_AXES[0]
    const currentDomainObj = domainPacks.find(p => p.id === domain) || domainPacks[0]
    const verifiedCount = cards.filter(c => c.verified || c.evidenceTier === 'verified').length
    const visibleCards = filter === 'verified'
      ? cards.filter(c => c.verified || c.evidenceTier === 'verified')
      : (filter === 'all' ? cards : cards.filter(c => c.source === filter))
    const sources = [...new Set(cards.map(c => c.source))]
    const addCurrentToRadar = async () => {
      const q = (activeQuery || input).trim(); if (!q) return
      await createWatch(q, depth === 'wide' ? 'research' : 'hotspot', watchInterval)
      setExportNote('已加入持续关注')
    }
    if (view === 'intel') {
      return h(LazyIntelView, {
        lang,
        onBack: () => setView(activeQuery && cards.length > 0 ? 'result' : 'home'),
        onStartSearch: (q, opts) => startSearch(q, opts?.mode || 'general', false, opts),
        onOpenNativeSession: (payload) => {
          const q = String(payload?.query || '').trim(); if (!q) return
          releaseNativeSession()
          setActiveQuery(q); setInput(q); setMode(payload.mode || 'research')
          setCards(Array.isArray(payload.cards) ? payload.cards : [])
          setTurns(payload.answer ? [{ role: 'assistant', text: payload.answer }] : [])
          setView('result')
          void openNativeSession('', { query: q, mode: payload.mode || 'research', answer: payload.answer || '', cards: Array.isArray(payload.cards) ? payload.cards : [] })
        },
      })
    }
    if (view === 'home') {
      return h('div', { className: 'aw-root' },
        h('div', { className: 'aw-hero' },
          h('div', { className: 'aw-hero-top', style: { gap: '8px' } },
            h('button', {
              type: 'button',
              className: 'aw-mode-btn active',
              onClick: () => setView('intel'),
            }, lang === 'en' ? `Hotspots & Watch (${watches.length})` : `每日热点与关注 (${watches.length})`),
            h('label', { style: { display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: '12px', color: 'var(--aw-text-2)' } },
              h('span', null, lang === 'en' ? 'Daily hotspot' : '每日热点'),
              h('select', {
                value: hotspotMeta.refreshTime || DEFAULT_REFRESH_TIME,
                onChange: (e) => updateHotspotRefreshTime(e.target.value),
                style: { fontSize: '12px', padding: '2px 6px', borderRadius: '6px', border: '1px solid var(--aw-border)', background: 'var(--aw-sunken)', color: 'inherit' },
              }, REFRESH_TIME_OPTIONS.map(t => h('option', { key: t, value: t }, t)))),
            h('button', {
              type: 'button',
              className: 'aw-icon-btn',
              disabled: hotspotBusy,
              onClick: refreshHotspotsNow,
            }, hotspotBusy
              ? (lang === 'en' ? 'Refreshing…' : '刷新中…')
              : (hotspotNote || (lang === 'en' ? 'Refresh Hotspots' : '刷新热点')))),
          h('div', { className: 'aw-hero-inner' },
            h('h1', { className: 'aw-slogan' }, lang === 'en' ? 'Search Wide, Verify Fast' : '搜得到，查得准'),
            h('p', { className: 'aw-sub' }, lang === 'en' ? 'Quick search, deep research, wide research & ongoing topic tracking' : '快速搜索、深度研究、广泛研究，以及每日热点与持续关注'),
            h('form', {
              className: 'aw-box',
              onSubmit: (e) => { e.preventDefault(); startSearch(input, mode) },
            },
              h('textarea', {
                ref: inputRef,
                className: 'aw-textarea',
                placeholder: currentDepthObj.ph,
                value: input,
                onChange: (e) => setInput(e.target.value),
                onKeyDown: (e) => {
                  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); startSearch(input, mode) }
                },
              }),
              h('div', { className: 'aw-box-foot', style: { flexWrap: 'wrap', gap: '8px' } },
                h('div', { className: 'aw-modes' },
                  DEPTH_AXES.map(d => h('button', {
                    key: d.id,
                    type: 'button',
                    title: d.desc,
                    className: `aw-mode-btn ${depth === d.id ? 'active' : ''}`,
                    onClick: () => setDepth(d.id),
                  }, lang === 'en' ? d.en : d.label)),
                  h('select', {
                    className: 'aw-select',
                    title: '选择研究领域',
                    value: domain,
                    onChange: (e) => setDomain(e.target.value),
                  }, domainPacks.map(p => h('option', { key: p.id, value: p.id }, lang === 'en' ? p.labelEn : p.labelZh))),
                  h('select', {
                    className: 'aw-select',
                    title: '选择搜索范围',
                    value: scope,
                    onChange: (e) => setScope(e.target.value),
                  }, SCOPE_AXES.map(s => h('option', { key: s.id, value: s.id }, lang === 'en' ? s.en : s.label)))),
                scope !== 'web' && typeof window !== 'undefined' && typeof window.__DSH_HOST_PATHS__?.pathFor === 'function'
                  ? h('button', { type: 'button', className: 'aw-mode-btn', onClick: pickLocalPath, title: '选择本机文件或路径' }, lang === 'en' ? 'Pick File' : '选文件')
                  : null,
                h('button', {
                  type: 'submit',
                  className: 'aw-send',
                  disabled: !input.trim(),
                  title: '开始检索分析',
                }, '→'))),
            h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '6px', marginTop: '10px', alignItems: 'center' } },
              INTENT_CHIPS.map(ch => h('button', {
                key: ch.id,
                type: 'button',
                className: `aw-filter ${mode === ch.id ? 'active' : ''}`,
                onClick: () => { setMode(mode === ch.id ? 'general' : ch.id); setDepth(ch.depth); inputRef.current?.focus?.() },
              }, ch.label)),
              suggestions.slice(0, 5).map((s, idx) => h('button', {
                key: `${s.source}-${idx}`,
                type: 'button',
                className: 'aw-filter',
                style: { display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: '12px', maxWidth: '100%' },
                onClick: () => startSearch(s.query, mode),
              },
                h('span', { style: { opacity: 0.7, fontSize: '11px' } }, `[${s.tag}]`),
                h('span', { style: { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '220px' } }, s.query))),
              h('button', {
                type: 'button',
                className: 'aw-preset-try',
                style: { color: 'var(--aw-text-3)', marginLeft: 'auto' },
                onClick: () => refreshSuggestions(mode, lang, true),
              }, lang === 'en' ? 'Shuffle' : '换一批')),
            h('div', { className: 'aw-sec-head' },
              h('span', null, lang === 'en' ? 'Research by Field' : '按领域研究'),
              activeQuery && cards.length > 0 ? h('button', {
                type: 'button',
                className: 'aw-preset-try',
                onClick: () => setView('result'),
              }, `继续上次：${activeQuery.slice(0, 14)}${activeQuery.length > 14 ? '…' : ''} ↗`) : null),
            h('div', { className: 'aw-presets' },
              domainPacks.map(pack => h('div', {
                key: pack.id,
                className: `aw-preset ${domain === pack.id ? 'selected' : ''}`,
                onClick: () => { setDomain(pack.id); inputRef.current?.focus?.() },
              },
                h('div', null,
                  h('div', { className: 'aw-preset-tag' }, `${lang === 'en' ? pack.labelEn : pack.labelZh}${pack.layer === 'user' ? ' · 自定义' : ''}`),
                  h('div', { className: 'aw-preset-desc', style: { marginTop: '4px' } }, lang === 'en' ? pack.descEn : pack.descZh)),
                h('button', {
                  type: 'button',
                  className: 'aw-preset-try',
                  onClick: (e) => {
                    e.stopPropagation()
                    const sample = pickSample(pack.samples)
                    if (sample) startSearch(sample, 'general', false, { depth: 'wide', domain: pack.id, scope: 'web' })
                  },
                }, '广泛研究 ↗')))))))
    }
    return h('div', { className: 'aw-root' },
      h('div', { className: 'aw-topbar' },
        h('button', { type: 'button', className: 'aw-icon-btn', onClick: () => setView('home') }, '← 首页'),
        h('select', {
          className: 'aw-select',
          value: depth,
          onChange: (e) => { const next = e.target.value; setDepth(next); if (activeQuery) startSearch(activeQuery, mode, false, { depth: next }) },
        }, DEPTH_AXES.map(d => h('option', { key: d.id, value: d.id }, lang === 'en' ? d.en : d.label))),
        h('select', {
          className: 'aw-select',
          value: domain,
          onChange: (e) => { const next = e.target.value; setDomain(next); if (activeQuery) startSearch(activeQuery, mode, false, { domain: next }) },
        }, domainPacks.map(p => h('option', { key: p.id, value: p.id }, lang === 'en' ? p.labelEn : p.labelZh))),
        h('form', {
          className: 'aw-top-form',
          onSubmit: (e) => { e.preventDefault(); startSearch(input, mode) },
        },
          h('input', {
            className: 'aw-top-input',
            value: input,
            onChange: (e) => setInput(e.target.value),
            placeholder: '输入新的查询…',
          }),
          h('button', {
            type: 'button',
            className: 'aw-filter',
            title: '跳过缓存重新检索',
            onClick: () => startSearch(input || activeQuery, mode, true),
          }, '强制刷新'),
          h('button', {
            type: 'submit',
            className: 'aw-send',
            style: { width: '28px', height: '28px' },
            disabled: !input.trim(),
          }, '→')),
        h('div', { className: 'aw-stat-pill' }, `${cards.length} 条来源，${verifiedCount} 条已核验`),
        h('button', {
          type: 'button',
          className: 'aw-icon-btn',
          title: '把当前问题加入每日持续关注',
          onClick: addCurrentToRadar,
        }, '+ 持续关注'),
        h('button', { type: 'button', className: 'aw-mode-btn active', onClick: () => setView('intel') }, lang === 'en' ? `Hotspots & Watch (${watches.length})` : `热点与关注 (${watches.length})`),
        h('button', { type: 'button', className: 'aw-icon-btn', onClick: openDebug }, 'DEBUG'),
        h('button', {
          type: 'button',
          className: 'aw-icon-btn',
          onClick: toggleSettingsPanel,
        }, '设置')),
      popover === 'debug' ? h('div', { className: 'aw-popover' },
        h('div', { style: { fontWeight: 600, marginBottom: '8px' } }, '最近 20 次工作台检索诊断'),
        healthInfo?.breaker ? h('div', { style: { padding: '6px 8px', marginBottom: '8px', borderRadius: '8px', background: 'var(--aw-sunken)', fontSize: '12px' } },
          `熔断器：${healthInfo.breaker.total} 源 · 非闭合 ${healthInfo.breaker.nonClosedCount} 源` +
          (healthInfo.breaker.topTripped?.length ? `（${healthInfo.breaker.topTripped.slice(0, 3).map(t => `${t.engine}:${t.state}`).join(', ')}）` : '')) : null,
        diagItems.length === 0
          ? h('div', { style: { color: 'var(--aw-text-3)' } }, '暂无记录')
          : diagItems.map((it, idx) => h('div', {
              key: idx,
              style: { padding: '6px 0', borderBottom: '1px solid var(--aw-border)' },
            },
              h('div', { style: { fontWeight: 600 } }, `[${it.mode}] ${it.query}`),
              h('div', { style: { color: 'var(--aw-text-3)' } }, `${it.durationMs}ms · 来源 ${it.cardCount} · 核验 ${it.verifiedCount ?? 0} · ${it.status}`)))) : null,
      popover === 'settings' ? h('div', { className: 'aw-popover', style: { width: '280px' } },
        h('div', { style: { fontWeight: 600, marginBottom: '10px' } }, '工作台偏好与能力'),
        h('label', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', cursor: 'pointer', marginBottom: '8px' } },
          h('span', null, '对话划词浮层（Argo 分析）'),
          h('input', { type: 'checkbox', checked: Boolean(pillOn), onChange: toggleSelectionPref })),
        h('label', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', cursor: 'pointer', marginBottom: '8px' } },
          h('span', null, '登录态专业搜索（argo-search）'),
          h('input', { type: 'checkbox', checked: Boolean((healthInfo?.argoSearch ?? healthInfo?.egoSearch)?.enabled), onChange: toggleArgoSearch })),
        h('div', { style: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', marginTop: '8px' } },
          h('span', null, '每日热点更新'),
          h('div', { style: { display: 'flex', alignItems: 'center', gap: '6px' } },
            h('select', {
              value: hotspotMeta.refreshTime || healthInfo?.hotspotSchedule?.refreshTime || DEFAULT_REFRESH_TIME,
              onChange: (e) => updateHotspotRefreshTime(e.target.value),
              style: { fontSize: '12px', padding: '2px 6px', borderRadius: '6px', border: '1px solid var(--aw-border)', background: 'var(--aw-sunken)', color: 'inherit' },
            }, REFRESH_TIME_OPTIONS.map(t => h('option', { key: t, value: t }, t))),
            h('button', { type: 'button', className: 'aw-pill-btn', disabled: hotspotBusy, onClick: refreshHotspotsNow, style: { fontSize: '11px', padding: '2px 8px' } }, hotspotBusy ? '刷新中…' : (hotspotNote || '刷新')))),
        h('button', {
          type: 'button',
          className: 'aw-icon-btn',
          style: { marginTop: '12px', width: '100%', justifyContent: 'center' },
          onClick: () => { window.localStorage.removeItem(STATE_KEY); setActiveQuery(''); setCards([]); setTurns([]); setGateResult(null); setView('home'); setPopover(null) },
        }, '清空当前工作台记录')) : null,
      h('div', { className: 'aw-main' },
        h('div', null,
          h('div', { className: 'aw-q-head' },
            h('h2', { className: 'aw-q-title' }, activeQuery),
            h('span', { className: 'aw-badge' }, `${currentDepthObj.label} · ${currentDomainObj.labelZh}`),
            evidenceSummary?.crossValidation ? h('span', {
              className: 'aw-badge',
              title: evidenceSummary.crossValidation.detail || '',
            }, `交叉验证：${evidenceSummary.crossValidation.corroboration_level || 'unknown'}${evidenceSummary.summary ? ` · 高可信 ${evidenceSummary.summary.high_credibility || 0}` : ''}`) : null,
            gateResult ? h('span', {
              className: 'aw-badge',
              title: (gateResult.warnings || []).map(w => (typeof w === 'string' ? w : (w?.detail || w?.id || ''))).filter(Boolean).join('；'),
              style: { background: gateResult.passed ? 'var(--aw-sunken)' : '#fef2f2', color: gateResult.passed ? 'var(--aw-text-2)' : '#b91c1c' },
            }, gateResult.passed ? '质量门禁通过' : '质量门禁未达标') : null),
            funnelInfo ? h('span', {
              className: 'aw-badge',
              title: ['routed', 'called', 'returned', 'deduped', 'serp_dropped', 'filtered', 'kept'].filter(k => k in funnelInfo).map(k => `${k} ${funnelInfo[k]}`).join(' → '),
            }, `漏斗：${['routed', 'called', 'returned', 'deduped', 'filtered', 'kept'].filter(k => k in funnelInfo).map(k => `${k} ${funnelInfo[k]}`).join(' → ')}`) : null,
            !loading && cards.length > 0 ? h('button', {
              type: 'button', className: 'aw-filter', onClick: () => { void exportResultMarkdown() },
            }, '导出 Markdown') : null,
            exportNote ? h('span', { style: { fontSize: '12px', color: 'var(--aw-text-3)' } }, exportNote) : null,
            searchWarnings.length && !cards.length ? h('div', { style: { fontSize: '12px', color: '#b91c1c', padding: '6px 10px', marginBottom: '10px', borderRadius: '8px', background: '#fef2f2' } },
              `未命中完整结果：${searchWarnings.slice(0, 3).map(w => typeof w === 'string' ? w : (w?.message || w?.detail || '警告')).join('；')}`) : null,
          clarifyInfo ? h('div', { style: { fontSize: '12px', color: 'var(--aw-text-2)', padding: '6px 10px', marginBottom: '10px', borderRadius: '8px', background: 'var(--aw-sunken)' } },
            clarifyInfo.explanation || '',
            Array.isArray(clarifyInfo.ambiguities) && clarifyInfo.ambiguities.length > 0
              ? ` · 歧义提示：${clarifyInfo.ambiguities.slice(0, 2).map(a => a.term || a).join(' / ')}`
              : '') : null,
          loading || stageText ? h('div', { className: 'aw-progress' },
            loading ? h('span', { className: 'aw-dot' }) : null,
            h('span', null, stageText || '处理中…')) : null,
          !loading && activeQuery ? h('div', { className: 'aw-view-tabs' },
            h('button', {
              type: 'button',
              className: `aw-filter ${leftTab === 'summary' ? 'active' : ''}`,
              onClick: () => setLeftTab('summary'),
            }, lang === 'en' ? 'Evidence Brief' : '证据摘要'),
            h('button', {
              type: 'button',
              className: `aw-filter ${leftTab === 'session' ? 'active' : ''}`,
              disabled: sessionBusy,
              onClick: () => openNativeSession(''),
            }, sessionBusy
              ? (lang === 'en' ? 'Opening Session…' : '正在接入原生会话…')
              : (nativeSession?.sessionId
                  ? (lang === 'en' ? 'DSH Session' : 'DSH 原生会话')
                  : (lang === 'en' ? 'Deep Dive in DSH Session ↗' : '在 DSH 原生会话中深挖 ↗'))),
            sessionError ? h('span', { style: { fontSize: '12px', color: '#dc2626' } }, sessionError) : null) : null,
          leftTab === 'session' && nativeSession?.reference && SessionProvider && renderSlot
            ? h('div', { className: 'aw-session-shell' },
                h('div', { className: 'aw-session-bar' },
                  h('span', null, `${lang === 'en' ? 'DSH Native Session' : 'DSH 原生会话'} · ${nativeSession.title || activeQuery}`),
                  h('button', {
                    type: 'button',
                    className: 'aw-filter',
                    onClick: () => {
                      ctx?.get?.('uiSession')?.selectSession?.(nativeSession.sessionId)
                      ctx?.get?.('layout')?.selectPanel?.('conversation')
                    },
                  }, lang === 'en' ? 'Full View ↗' : '全屏对话 ↗')),
                h('div', { className: 'aw-session-body' },
                  h(SessionProvider, { session: nativeSession.reference }, renderSlot('argo.session', {}))))
            : [
                ...turns.map((turn, idx) => h('div', { key: idx, className: 'aw-turn' },
                  turn.role === 'user'
                    ? h('div', { className: 'aw-turn-q' }, turn.text)
                    : h('div', { className: 'aw-md' }, mdReady ? renderMarkdownLazy(h, turn.text, cards, scrollToCard) : turn.text))),
                !loading && cards.length > 0 ? h('form', { key: 'followup', className: 'aw-followup', onSubmit: handleFollowup },
                  h('input', {
                    value: followup,
                    onChange: (e) => setFollowup(e.target.value),
                    placeholder: '基于当前检索证据继续追问细节…',
                  }),
                  h('button', { type: 'submit', className: 'aw-send', disabled: !followup.trim() }, '→')) : null,
              ]),
        h('div', null,
          h('div', { className: 'aw-right-head' },
            h('strong', { style: { fontSize: '13px' } }, '证据与原文出处'),
            h('div', { className: 'aw-filters' },
              h('button', {
                type: 'button',
                className: `aw-filter ${filter === 'all' ? 'active' : ''}`,
                onClick: () => setFilter('all'),
              }, `全部 (${cards.length})`),
              verifiedCount > 0 ? h('button', {
                type: 'button',
                className: `aw-filter ${filter === 'verified' ? 'active' : ''}`,
                onClick: () => setFilter('verified'),
              }, `已核验 (${verifiedCount})`) : null,
              sources.slice(0, 4).map(src => h('button', {
                key: src,
                type: 'button',
                className: `aw-filter ${filter === src ? 'active' : ''}`,
                onClick: () => setFilter(src),
              }, src)))),
          h('div', { className: 'aw-cards' },
            visibleCards.length === 0
              ? h('div', { style: { color: 'var(--aw-text-3)', fontSize: '13px', padding: '12px' } }, loading ? '正在拉取多源证据…' : '暂无匹配卡片')
              : visibleCards.map(c => h('div', {
                  key: c.id,
                  id: `aw-${c.id}`,
                  className: `aw-card ${flashId === c.id ? 'flash' : ''}`,
                },
                  h('div', { className: 'aw-card-top' },
                    h('span', { className: 'aw-card-src' },
                      h('span', { className: 'aw-idx' }, String(c.index)),
                      h('span', null, `${c.source}${c.domain ? ` · ${c.domain}` : ''}`)),
                    (() => {
                      const tier = c.evidenceTier || (c.verified ? 'verified' : 'unverified')
                      const tm = EVIDENCE_TIER_META[tier] || EVIDENCE_TIER_META.unverified
                      return h('span', {
                        className: 'aw-verified',
                        style: { background: tm.bg, color: tm.color },
                      }, lang === 'en' ? tm.en : tm.zh)
                    })()),
                  h('p', { className: 'aw-card-quote' }, (c.verifiedText || c.snippet || '暂无摘录').slice(0, 220)),
                  h('a', {
                    className: 'aw-card-link',
                    href: c.url,
                    target: '_blank',
                    rel: 'noopener noreferrer',
                  },
                    h('span', { style: { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } }, c.title),
                    h('span', { style: { flexShrink: 0 } }, '↗'))))))))
  }
  WorkbenchApp._requestSearch = requestSearch
  WorkbenchApp._resolveLang = resolveLang
  return WorkbenchApp
}
export function mountArgoWorkbench(ctx, react) {
  const h = react.createElement
  const { useState, useEffect } = react
  const WorkbenchApp = createWorkbenchApp(ctx, react)
  const requestSearch = WorkbenchApp._requestSearch
  const resolveLang = WorkbenchApp._resolveLang
  function SelectionPill() {
    const [hit, setHit] = useState(null)
    useEffect(() => {
      let timerId = null
      const checkSelection = () => {
        if (!readSwitch(ctx, 'selectionPill', true)) { setHit(null); return }
        const sel = window.getSelection?.(); const text = sel ? String(sel.toString() || '').trim() : ''
        if (text.length < 4 || text.length > 200) { setHit(null); return }
        const range = sel.rangeCount > 0 ? sel.getRangeAt(0) : null
        if (!range) { setHit(null); return }
        const anchor = sel.anchorNode; const anchorEl = anchor instanceof Element ? anchor : (anchor ? anchor.parentElement : null); if (anchorEl && typeof anchorEl.closest === 'function'
          && anchorEl.closest('input, textarea, [contenteditable=""], [contenteditable="true"], [contenteditable="plaintext-only"]')) { setHit(null); return }
        const rect = range.getBoundingClientRect()
        if (!rect || (rect.width === 0 && rect.height === 0)) { setHit(null); return }
        setHit({ text, top: Math.max(12, rect.top - 38), left: Math.min(window.innerWidth - 130, Math.max(12, rect.left)) })
      }
      const onUp = () => { if (timerId) clearTimeout(timerId); timerId = setTimeout(checkSelection, 20) }
      document.addEventListener('mouseup', onUp); document.addEventListener('keyup', onUp)
      return () => { if (timerId) clearTimeout(timerId); document.removeEventListener('mouseup', onUp); document.removeEventListener('keyup', onUp) }
    }, [])
    if (!hit) return null
    return h('button', {
      type: 'button',
      className: 'aw-sel-pill',
      style: { top: `${hit.top}px`, left: `${hit.left}px` },
      onMouseDown: (e) => {
        e.preventDefault(); const text = hit.text; setHit(null); requestSearch(text, 'general')
        try {
          const layout = ctx.get?.('layout'); if (typeof layout?.selectPanel === 'function') layout.selectPanel('argo-workbench')
          else throw new Error('宿主未提供 layout.selectPanel')
        } catch (err) {
          try {
            console.warn('[argo-dsh] 划词结果已缓存，但无法自动打开工作台：', err && err.message ? err.message : err)
          } catch {  }
        }
      },
    }, resolveLang() === 'en' ? 'Argo Analyze' : 'Argo 分析')
  }
  const offs = [
    ctx.slots.inject('main', () => ctx.slots.register({
      name: 'main',
      key: 'argo-workbench',
      children: { 'argo.session': { kind: 'single', scope: 'session' } },
    }, WorkbenchApp)),
    ctx.slots.inject('argo.session', () => ctx.slots.register(
      { name: 'argo.session' },
      ({ renderFactorySlot }) => renderFactorySlot('conversation.content', { variant: 'embedded', phase: 'active', hero: false }),
    )),
    ctx.slots.inject('shell.overlay', () => ctx.slots.register({ name: 'shell.overlay', id: 'argo-workbench-pill' }, SelectionPill)),
  ]
  let sidebarOff = null; let sidebarOn
  const syncSidebar = () => {
    const enabled = readSwitch(ctx, 'sidebarEntry', true); if (enabled === sidebarOn) return; sidebarOn = enabled
    if (enabled) {
      sidebarOff = ctx.slots.inject('sidebar.panellist', () => ctx.slots.register(
        { name: 'sidebar.panellist', id: 'argo-workbench', order: 5, label: () => (resolveLang() === 'en' ? 'Argo Search' : 'Argo 搜索') },
        ({ size = 20, active }) => h('svg', {
          width: size, height: size, viewBox: '0 0 24 24', fill: 'none',
          stroke: active ? '#ea580c' : 'currentColor', strokeWidth: 1.8,
          strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true,
        },
          h('circle', { cx: 11, cy: 11, r: 7 }),
          h('path', { d: 'M16.5 16.5 21 21' }),
          h('path', { d: 'M11 7.2 13.8 13.8 11 12.3 8.2 13.8 11 7.2Z', fill: '#ea580c', stroke: 'none' })),
      ))
    } else if (typeof sidebarOff === 'function') { sidebarOff(); sidebarOff = null }
  }
  syncSidebar(); const form = configForm(ctx); const unsubscribeSidebar = form && typeof form.subscribe === 'function' ? form.subscribe(syncSidebar) : undefined
  return () => { for (const off of offs) if (typeof off === 'function') off(); if (typeof sidebarOff === 'function') sidebarOff(); if (typeof unsubscribeSidebar === 'function') unsubscribeSidebar() }
}
