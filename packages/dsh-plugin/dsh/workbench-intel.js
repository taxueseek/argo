import { renderMarkdown } from '/argo/workbench-md.js'

const SUB_TABS = [
  { id: 'topics', zh: '热点与关注雷达', en: 'Radar' },
  { id: 'digest', zh: '每日晨报', en: 'Morning Digest' },
  { id: 'companies', zh: '领域档案库', en: 'Entity Vault' },
  { id: 'compare', zh: '横向对比', en: 'Comparison' },
]

function fmtTime(iso) {
  if (!iso) return '尚未运行'
  try {
    const d = new Date(iso)
    return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  } catch { return iso }
}

async function apiJson(url, opts = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.message || data.error || `HTTP ${res.status}`)
  return data
}

export function createIntelWorkbenchView(react) {
  const h = react.createElement
  const { useState, useEffect } = react

  return function IntelWorkbenchView({ lang = 'zh', onBack, onStartSearch, onOpenNativeSession }) {
    const isEn = lang === 'en'
    const [subTab, setSubTab] = useState('topics')
    const [data, setData] = useState(null)
    const [domainPacks, setDomainPacks] = useState([])
    const [radarHotspots, setRadarHotspots] = useState([])
    const [radarDomain, setRadarDomain] = useState('all')
    const [showRunLogs, setShowRunLogs] = useState(false)
    const [busy, setBusy] = useState('')
    const [notice, setNotice] = useState('')
    const [error, setError] = useState('')
    const [hideGuide, setHideGuide] = useState(false)

    // Topic form
    const [topicTitle, setTopicTitle] = useState('')
    const [topicQuery, setTopicQuery] = useState('')
    const [topicReq, setTopicReq] = useState('')
    const [topicInterval, setTopicInterval] = useState(1440)
    const [topicTemplate, setTopicTemplate] = useState('')
    const [topicMode, setTopicMode] = useState('')
    const [activeTopicId, setActiveTopicId] = useState('')

    // Digest state
    const [promptOpen, setPromptOpen] = useState(false)
    const [promptDraft, setPromptDraft] = useState('')
    const [activeDigestId, setActiveDigestId] = useState('')

    // Entity Vault state
    const [coName, setCoName] = useState('')
    const [coFocus, setCoFocus] = useState('')
    const [coDomain, setCoDomain] = useState('industry')
    const [showArchived, setShowArchived] = useState(false)
    const [activeCompanyId, setActiveCompanyId] = useState('')

    // Comparison state
    const [selectedCompanyIds, setSelectedCompanyIds] = useState([])
    const [compareDims, setCompareDims] = useState('产品与技术演进、商业化与定价策略、关键客户与生态合作、融资财报与风险')
    const [compareExtra, setCompareExtra] = useState('')
    const [activeCompareId, setActiveCompareId] = useState('')

    const loadRadarHotspots = async (targetDomain = radarDomain) => {
      try {
        const res = await apiJson(`/argo/api/radar/hotspots?lang=${encodeURIComponent(lang)}&domain=${encodeURIComponent(targetDomain)}`)
        if (Array.isArray(res?.items)) setRadarHotspots(res.items)
      } catch {}
    }

    const loadOverview = async () => {
      try {
        const [ov, dp] = await Promise.all([
          apiJson('/argo/api/intel/overview'),
          apiJson('/argo/api/domain-packs').catch(() => ({ packs: [] })),
        ])
        setData(ov)
        if (Array.isArray(dp?.packs)) setDomainPacks(dp.packs)
        setPromptDraft(prev => prev || ov.digestPrompt || '')
        if (!activeTopicId && ov.topics?.length) setActiveTopicId(ov.topics[0].id)
        if (!activeDigestId && ov.digests?.length) setActiveDigestId(ov.digests[0].id)
        if (!activeCompanyId && ov.companies?.length) setActiveCompanyId(ov.companies[0].id)
        if (!activeCompareId && ov.comparisons?.length) setActiveCompareId(ov.comparisons[0].id)
      } catch (err) {
        setError(err?.message || '无法加载情报追踪数据')
      }
    }

    useEffect(() => { void loadOverview(); void loadRadarHotspots(radarDomain) }, [])
    useEffect(() => { void loadRadarHotspots(radarDomain) }, [radarDomain, lang])

    const runAction = async (tag, fn, okMsg = '') => {
      setBusy(tag); setError(''); setNotice('')
      try {
        await fn()
        if (okMsg) setNotice(okMsg)
      } catch (err) {
        setError(err?.message || '操作失败')
      } finally {
        setBusy('')
      }
    }

    const handleAddTopic = (e) => {
      e.preventDefault()
      if (!topicTitle.trim() && !topicQuery.trim()) return
      void runAction('add-topic', async () => {
        const res = await apiJson('/argo/api/intel/topics', {
          method: 'POST',
          body: JSON.stringify({
            title: topicTitle, query: topicQuery || topicTitle, requirements: topicReq,
            intervalMinutes: topicInterval, template: topicTemplate || undefined, mode: topicMode || undefined,
          }),
        })
        setTopicTitle(''); setTopicQuery(''); setTopicReq('')
        setActiveTopicId(res.item?.id || '')
        await loadOverview()
      }, isEn ? 'Topic added' : '已添加追踪主题')
    }

    const handleToggleTopic = (id, enabled) => {
      void runAction(`tog-${id}`, async () => {
        await apiJson('/argo/api/intel/topics/toggle', { method: 'POST', body: JSON.stringify({ id, enabled }) })
        await loadOverview()
      })
    }

    const handleRunTopic = (id) => {
      void runAction(`run-${id}`, async () => {
        await apiJson('/argo/api/intel/topics/run', { method: 'POST', body: JSON.stringify({ id }) })
        setActiveTopicId(id)
        await loadOverview()
      }, isEn ? 'Topic updated' : '已完成本期追踪与增量去重')
    }

    const handleRetryFailed = () => {
      void runAction('retry-all', async () => {
        const res = await apiJson('/argo/api/intel/topics/run', { method: 'POST', body: JSON.stringify({ retryFailed: true }) })
        await loadOverview()
        setNotice(isEn ? `Retried ${res.retried} topics` : `已重试 ${res.retried} 个待更新/失败主题`)
      })
    }

    const handleDeleteTopic = (id) => {
      void runAction(`del-${id}`, async () => {
        await apiJson(`/argo/api/intel/topics?id=${encodeURIComponent(id)}`, { method: 'DELETE' })
        if (activeTopicId === id) setActiveTopicId('')
        await loadOverview()
      })
    }

    const handleSavePrompt = () => {
      void runAction('save-prompt', async () => {
        await apiJson('/argo/api/intel/digest/prompt', { method: 'POST', body: JSON.stringify({ prompt: promptDraft }) })
        setPromptOpen(false)
        await loadOverview()
      }, isEn ? 'Digest prompt saved' : '汇总 Prompt 已保存')
    }

    const handleGenerateDigest = () => {
      void runAction('gen-digest', async () => {
        const res = await apiJson('/argo/api/intel/digest', { method: 'POST', body: JSON.stringify({ customPrompt: promptDraft }) })
        setActiveDigestId(res.item?.id || '')
        await loadOverview()
      }, isEn ? 'Daily digest generated' : '已生成最新汇总日报并归档到本地')
    }

    const handleQuickFollowHotspot = (item) => {
      void runAction(`follow-${item.id}`, async () => {
        await apiJson('/argo/api/intel/topics', {
          method: 'POST',
          body: JSON.stringify({
            title: item.title.slice(0, 48),
            query: item.title,
            domain: item.domain && item.domain !== 'general' ? item.domain : undefined,
            template: ['academic', 'industry', 'tech', 'sports'].includes(item.domain) ? item.domain : undefined,
            intervalMinutes: 1440,
          }),
        })
        await loadOverview()
        await loadRadarHotspots(radarDomain)
      }, isEn ? 'Added to continuous radar' : `已将「${item.title.slice(0, 20)}」加入持续追踪`)
    }

    const handleUpsertCompany = (e, overrideName = '', overrideFocus = '', overrideDomain = '') => {
      if (e) e.preventDefault()
      const name = (overrideName || coName).trim()
      if (!name) return
      const targetDomain = overrideDomain || coDomain || 'industry'
      void runAction(`co-${name}`, async () => {
        const res = await apiJson('/argo/api/intel/companies', {
          method: 'POST',
          body: JSON.stringify({ name, focus: overrideFocus || coFocus, domain: targetDomain }),
        })
        try {
          const ov = await apiJson('/argo/api/intel/overview')
          const exists = (ov.topics || []).some(t => String(t.query || '').includes(name))
          if (!exists) {
            await apiJson('/argo/api/intel/topics', {
              method: 'POST',
              body: JSON.stringify({ title: name, query: `${name} 最新动态`, domain: targetDomain, requirements: overrideFocus || coFocus || '' }),
            })
          }
        } catch { /* 主题同步失败不阻断档案 */ }
        if (!overrideName) { setCoName(''); setCoFocus('') }
        setActiveCompanyId(res.item?.id || '')
        await loadOverview()
      }, isEn ? `Updated ${name}` : `已完成「${name}」档案建档/增量更新`)
    }

    const handleCompanyFlag = (id, patch) => {
      void runAction(`flag-${id}`, async () => {
        await apiJson('/argo/api/intel/companies/flags', { method: 'POST', body: JSON.stringify({ id, ...patch }) })
        await loadOverview()
      })
    }

    const handleDeleteCompany = (id) => {
      void runAction(`del-co-${id}`, async () => {
        await apiJson(`/argo/api/intel/companies?id=${encodeURIComponent(id)}`, { method: 'DELETE' })
        setSelectedCompanyIds(prev => prev.filter(x => x !== id))
        if (activeCompanyId === id) setActiveCompanyId('')
        await loadOverview()
      })
    }

    const handleCompare = () => {
      if (selectedCompanyIds.length < 2) {
        setError(isEn ? 'Select at least 2 companies' : '请至少勾选 2 家已建档公司')
        return
      }
      const dims = compareDims.split(/[、,，\n]+/).map(s => s.trim()).filter(Boolean)
      void runAction('compare', async () => {
        const res = await apiJson('/argo/api/intel/compare', {
          method: 'POST',
          body: JSON.stringify({ companyIds: selectedCompanyIds, dimensions: dims, customPrompt: compareExtra }),
        })
        setActiveCompareId(res.item?.id || '')
        await loadOverview()
      }, isEn ? 'Comparison report ready' : '友商横向对比报告已生成')
    }

    const topics = data?.topics || []
    const digests = data?.digests || []
    const companies = data?.companies || []
    const comparisons = data?.comparisons || []
    const onboarding = data?.onboarding

    const boxStyle = { background: 'var(--aw-layer)', border: '1px solid var(--aw-border)', borderRadius: '14px', padding: '14px', marginBottom: '12px' }
    const inputStyle = { padding: '7px 10px', borderRadius: '8px', border: '1px solid var(--aw-border)', background: 'var(--aw-sunken)', color: 'var(--aw-text)', fontSize: '12px', outline: 'none' }

    const activeTopic = topics.find(t => t.id === activeTopicId) || topics[0] || null
    const activeDigest = digests.find(d => d.id === activeDigestId) || digests[0] || null
    const activeCompany = companies.find(c => c.id === activeCompanyId) || companies[0] || null
    const activeCompare = comparisons.find(c => c.id === activeCompareId) || comparisons[0] || null

    return h('div', { className: 'aw-root' },
      h('div', { className: 'aw-topbar' },
        h('button', { type: 'button', className: 'aw-icon-btn', onClick: onBack }, isEn ? '← Search' : '← 搜索工作台'),
        h('strong', { style: { fontSize: '14px', marginRight: '6px' } }, isEn ? 'Argo Intelligence' : 'Argo 情报追踪'),
        SUB_TABS.map(t => h('button', {
          key: t.id,
          type: 'button',
          className: `aw-mode-btn ${subTab === t.id ? 'active' : ''}`,
          onClick: () => setSubTab(t.id),
        }, isEn ? t.en : t.zh)),
        h('span', { style: { flex: 1 } }),
        h('span', { style: { fontSize: '11px', color: 'var(--aw-text-3)' } },
          isEn ? 'Local-first Markdown vault · Zero external lock-in' : '本地优先 Markdown 档案库 · 零外部平台强绑定'),
        h('button', { type: 'button', className: 'aw-icon-btn', disabled: Boolean(busy), onClick: () => void loadOverview() }, isEn ? 'Refresh' : '刷新')),

      h('div', { style: { maxWidth: '1180px', width: '100%', margin: '0 auto', padding: '16px 20px' } },
        onboarding && !hideGuide && onboarding.doneCount < onboarding.total
          ? h('div', { style: { ...boxStyle, display: 'flex', flexDirection: 'column', gap: '8px' } },
              h('div', { style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center' } },
                h('strong', { style: { fontSize: '13px' } }, `${isEn ? 'Quick Start' : '开始使用 Argo 情报追踪'} ${onboarding.doneCount} / ${onboarding.total}`),
                h('button', { type: 'button', className: 'aw-filter', onClick: () => setHideGuide(true) }, '×')),
              h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '12px', fontSize: '12px', color: 'var(--aw-text-2)' } },
                onboarding.steps.map(s => h('span', { key: s.id, style: { opacity: s.done ? 1 : 0.72, fontWeight: s.done ? 600 : 400 } },
                  `${s.done ? '✓' : '○'} ${s.label}`))))
          : null,

        notice ? h('div', { style: { padding: '8px 12px', borderRadius: '10px', marginBottom: '10px', background: 'var(--aw-brand-soft)', color: 'var(--aw-brand)', fontSize: '12px' } }, notice) : null,
        error ? h('div', { style: { padding: '8px 12px', borderRadius: '10px', marginBottom: '10px', background: '#fef2f2', color: '#b91c1c', fontSize: '12px' } }, error) : null,

        // 1. 热点与关注雷达
        subTab === 'topics' ? h('div', null,
          h('div', { style: boxStyle },
            h('div', { style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px', marginBottom: '10px' } },
              h('div', { style: { display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' } },
                h('strong', { style: { fontSize: '13px' } }, isEn ? 'Scheduled Hotspot Radar' : '定期热点雷达（按领域包过滤 · 命中关注词置顶）'),
                ['all', ...domainPacks.map(p => p.id)].map(pid => {
                  const p = domainPacks.find(x => x.id === pid)
                  const lbl = pid === 'all' ? (isEn ? 'All' : '全部') : (isEn ? p?.labelEn : p?.labelZh) || pid
                  return h('button', {
                    key: pid, type: 'button',
                    className: `aw-filter ${radarDomain === pid ? 'active' : ''}`,
                    onClick: () => setRadarDomain(pid),
                  }, lbl)
                })),
              h('button', { type: 'button', className: 'aw-filter', onClick: () => setShowRunLogs(v => !v) },
                showRunLogs ? '收起运行记录' : `运行记录 (${(data?.runLogs || []).length})`)),
            radarHotspots.length === 0
              ? h('div', { style: { fontSize: '12px', color: 'var(--aw-text-3)' } }, '当前领域暂无匹配热点，可切回「全部」或在首页点「刷新热点」。')
              : h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '8px' } },
                  radarHotspots.slice(0, 12).map(it => h('div', {
                    key: it.id,
                    style: {
                      display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '5px 10px', borderRadius: '10px', fontSize: '12px',
                      border: `1px solid ${it.matchedTopics?.length ? 'var(--aw-brand)' : 'var(--aw-border)'}`,
                      background: it.matchedTopics?.length ? 'var(--aw-brand-soft)' : 'var(--aw-sunken)',
                    },
                  },
                    h('span', { style: { fontSize: '11px', opacity: 0.72 } }, `[${it.domain}]`),
                    h('span', { style: { maxWidth: '240px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }, title: it.title }, it.title),
                    it.matchedTopics?.length ? h('span', { style: { fontSize: '10px', color: 'var(--aw-brand)', fontWeight: 600 } }, `命中:${it.matchedTopics[0].title.slice(0, 8)}`) : null,
                    onStartSearch ? h('button', {
                      type: 'button', className: 'aw-filter',
                      onClick: () => onStartSearch(it.title, { depth: 'wide', domain: it.domain || 'general', scope: 'web' }),
                    }, '广研') : null,
                    h('button', {
                      type: 'button', className: 'aw-filter active', disabled: Boolean(busy),
                      onClick: () => handleQuickFollowHotspot(it),
                    }, '+关注')))),
            showRunLogs ? h('div', { style: { marginTop: '10px', paddingTop: '10px', borderTop: '1px solid var(--aw-border)', fontSize: '12px' } },
              (data?.runLogs || []).length === 0
                ? h('div', { style: { color: 'var(--aw-text-3)' } }, '暂无定时运行记录。')
                : (data?.runLogs || []).slice(0, 10).map((lg, i) => h('div', { key: i, style: { display: 'flex', gap: '8px', marginTop: '4px', color: lg.status === 'failed' ? '#b91c1c' : 'var(--aw-text-2)' } },
                    h('span', null, fmtTime(lg.runAt)),
                    h('strong', null, lg.topicTitle),
                    h('span', null, `[${lg.status === 'changed' ? '有更新' : (lg.status === 'unchanged' ? '无变化' : '失败阻塞')}]`),
                    h('span', null, lg.blocker ? `原因：${lg.blocker}` : `新增 ${lg.newCount} / ${lg.cardCount} · ${lg.durationMs}ms`)))) : null),

          h('form', { onSubmit: handleAddTopic, style: { ...boxStyle, display: 'flex', flexWrap: 'wrap', gap: '8px', alignItems: 'center' } },
            h('input', { style: { ...inputStyle, flex: '1 1 160px' }, placeholder: '关注主题（如：NBA 伤病 / AI Agent）', value: topicTitle, onChange: e => setTopicTitle(e.target.value) }),
            h('input', { style: { ...inputStyle, flex: '2 1 220px' }, placeholder: '检索词或关键词（留空与主题同名）', value: topicQuery, onChange: e => setTopicQuery(e.target.value) }),
            h('input', { style: { ...inputStyle, flex: '2 1 200px' }, placeholder: '定制关注点（仅在有新变化时出简报）', value: topicReq, onChange: e => setTopicReq(e.target.value) }),
            h('select', { style: inputStyle, value: topicTemplate, onChange: e => setTopicTemplate(e.target.value), title: '选择领域包模板' },
              h('option', { value: '' }, '通用领域'),
              h('option', { value: 'academic' }, '科研学术'),
              h('option', { value: 'industry' }, '商业行研'),
              h('option', { value: 'tech' }, '科技工程'),
              h('option', { value: 'sports' }, '体育赛事'),
              h('option', { value: 'finance' }, '财经追踪'),
              h('option', { value: 'media' }, '影音追踪'),
              h('option', { value: 'social' }, '社媒舆情')),
            h('select', { style: inputStyle, value: topicMode, onChange: e => setTopicMode(e.target.value), title: '留空为自动（热点）' },
              h('option', { value: '' }, '自动模式'),
              h('option', { value: 'hotspot' }, '热点分析'),
              h('option', { value: 'academic' }, '学术文献'),
              h('option', { value: 'research' }, '深度研究'),
              h('option', { value: 'verify' }, '真假核验'),
              h('option', { value: 'compare' }, '选型对比')),
            h('select', { style: inputStyle, value: topicInterval, onChange: e => setTopicInterval(Number(e.target.value)) },
              h('option', { value: 1440 }, '每日一次'),
              h('option', { value: 10080 }, '每周一次'),
              h('option', { value: 360 }, '每 6 小时')),
            h('button', { type: 'submit', className: 'aw-mode-btn active', disabled: Boolean(busy) }, busy === 'add-topic' ? '添加中…' : '启动主题追踪'),
            h('button', { type: 'button', className: 'aw-icon-btn', disabled: Boolean(busy) || topics.length === 0, onClick: handleRetryFailed },
              busy === 'retry-all' ? '重试中…' : '待更/失败一键重试')),

          h('div', { style: { display: 'grid', gridTemplateColumns: '320px 1fr', gap: '14px', alignItems: 'start' } },
            h('div', { style: boxStyle },
              h('div', { style: { fontWeight: 600, fontSize: '13px', marginBottom: '8px' } }, `已追踪主题 (${topics.length})`),
              topics.length === 0
                ? h('div', { style: { fontSize: '12px', color: 'var(--aw-text-3)', padding: '12px 0' } }, '暂无主题，在上方输入关键词即可开始每日增量追踪。')
                : topics.map(t => h('div', {
                    key: t.id,
                    onClick: () => setActiveTopicId(t.id),
                    style: {
                      padding: '10px', borderRadius: '10px', marginBottom: '8px', cursor: 'pointer',
                      border: `1px solid ${activeTopic?.id === t.id ? 'var(--aw-brand)' : 'var(--aw-border)'}`,
                      background: activeTopic?.id === t.id ? 'var(--aw-brand-soft)' : 'var(--aw-sunken)',
                    },
                  },
                    h('div', { style: { fontWeight: 600, fontSize: '13px' } }, t.title),
                    h('div', { style: { fontSize: '11px', color: 'var(--aw-text-3)', marginTop: '3px' } },
                      `${t.domain || 'general'} · ${fmtTime(t.lastRunAt)} · ${t.changeStatus === 'unchanged' ? '无变化' : (t.changeStatus === 'failed' ? '失败阻塞' : `新增 ${t.lastNewCount || 0}`)} / 来源 ${t.lastCardCount || 0}${t.enabled === false ? ' · 已暂停' : ''}`),
                    h('div', { style: { display: 'flex', gap: '6px', marginTop: '6px' } },
                      h('button', { type: 'button', className: 'aw-filter active', disabled: Boolean(busy), onClick: (ev) => { ev.stopPropagation(); handleRunTopic(t.id) } },
                        busy === `run-${t.id}` ? '追踪中…' : '立即追踪'),
                      h('button', { type: 'button', className: 'aw-filter', disabled: Boolean(busy), onClick: (ev) => { ev.stopPropagation(); handleToggleTopic(t.id, t.enabled === false) } },
                        t.enabled === false ? '恢复定时' : '暂停定时'),
                      h('button', { type: 'button', className: 'aw-filter', disabled: Boolean(busy), onClick: (ev) => { ev.stopPropagation(); handleDeleteTopic(t.id) } }, '删除'))))),

            h('div', { style: boxStyle },
              !activeTopic
                ? h('div', { style: { fontSize: '13px', color: 'var(--aw-text-3)', padding: '20px 0' } }, '选择左侧主题查看本期增量快报与历史追踪记录。')
                : [
                    h('div', { key: 'h', style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '10px', gap: '8px', flexWrap: 'wrap' } },
                      h('div', null,
                        h('strong', { style: { fontSize: '15px' } }, activeTopic.title),
                        h('div', { style: { fontSize: '12px', color: 'var(--aw-text-3)' } },
                          `检索词：${activeTopic.query}${activeTopic.domain ? ` · 域：${activeTopic.domain}` : ''}${activeTopic.dimensions?.length ? ` · 维度：${activeTopic.dimensions.join('、')}` : ''}${activeTopic.requirements ? ` · 要求：${activeTopic.requirements}` : ''} · 下次运行：${fmtTime(activeTopic.nextRunAt)}`)),
                      onOpenNativeSession && activeTopic.lastSummary
                        ? h('button', {
                            type: 'button', className: 'aw-mode-btn active',
                            onClick: () => onOpenNativeSession({ query: activeTopic.title, mode: activeTopic.mode || 'hotspot', answer: activeTopic.lastSummary, cards: activeTopic.lastCards || [] }),
                          }, '在 DSH 原生会话深挖 ↗')
                        : null),
                    activeTopic.lastSummary
                      ? h('div', { key: 'md', className: 'aw-md' }, renderMarkdown(h, activeTopic.lastSummary, activeTopic.lastCards || [], () => {}))
                      : h('div', { key: 'empty', style: { fontSize: '12px', color: 'var(--aw-text-3)' } }, '尚未运行，点击左侧「立即追踪」拉取首期增量情报。'),
                    (activeTopic.history?.length || 0) > 1
                      ? h('div', { key: 'hist', style: { marginTop: '14px', paddingTop: '10px', borderTop: '1px solid var(--aw-border)', fontSize: '12px', color: 'var(--aw-text-2)' } },
                          h('strong', null, `历史运行记录 (${activeTopic.history.length})`),
                          activeTopic.history.slice(0, 5).map((hi, idx) => h('div', { key: idx, style: { marginTop: '4px' } },
                            `${fmtTime(hi.runAt)} · 新增 ${hi.newCount} / 共 ${hi.cardCount} 条 · ${hi.durationMs}ms`)))
                      : null,
                  ]))) : null,

        // 2. 日报汇总
        subTab === 'digest' ? h('div', null,
          h('div', { style: { ...boxStyle, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '10px' } },
            h('div', null,
              h('strong', { style: { fontSize: '14px' } }, '每日情报汇总'),
              h('div', { style: { fontSize: '12px', color: 'var(--aw-text-3)' } }, '将所有已运行主题的最新增量快报合并为一份结构化总览，自动落盘 Markdown。')),
            h('div', { style: { display: 'flex', gap: '8px' } },
              h('button', { type: 'button', className: 'aw-icon-btn', onClick: () => setPromptOpen(v => !v) }, promptOpen ? '收起 Prompt' : '设置汇总 Prompt'),
              h('button', { type: 'button', className: 'aw-mode-btn active', disabled: Boolean(busy), onClick: handleGenerateDigest },
                busy === 'gen-digest' ? '汇总生成中…' : '生成汇总'))),
          promptOpen ? h('div', { style: boxStyle },
            h('textarea', {
              style: { ...inputStyle, width: '100%', minHeight: '100px', fontFamily: 'inherit', boxSizing: 'border-box' },
              value: promptDraft,
              onChange: e => setPromptDraft(e.target.value),
            }),
            h('div', { style: { marginTop: '8px', display: 'flex', gap: '8px' } },
              h('button', { type: 'button', className: 'aw-mode-btn active', disabled: Boolean(busy), onClick: handleSavePrompt }, '保存汇总 Prompt'))) : null,
          h('div', { style: { display: 'grid', gridTemplateColumns: '260px 1fr', gap: '14px', alignItems: 'start' } },
            h('div', { style: boxStyle },
              h('div', { style: { fontWeight: 600, fontSize: '13px', marginBottom: '8px' } }, `历史汇总日报 (${digests.length})`),
              digests.length === 0
                ? h('div', { style: { fontSize: '12px', color: 'var(--aw-text-3)' } }, '暂无汇总日报，先运行主题后点右上角「生成汇总」。')
                : digests.map(d => h('div', {
                    key: d.id,
                    onClick: () => setActiveDigestId(d.id),
                    style: {
                      padding: '8px 10px', borderRadius: '8px', marginBottom: '6px', cursor: 'pointer', fontSize: '12px',
                      border: `1px solid ${activeDigest?.id === d.id ? 'var(--aw-brand)' : 'var(--aw-border)'}`,
                      background: activeDigest?.id === d.id ? 'var(--aw-brand-soft)' : 'var(--aw-sunken)',
                    },
                  },
                    h('div', { style: { fontWeight: 600 } }, fmtTime(d.createdAt)),
                    h('div', { style: { color: 'var(--aw-text-3)', marginTop: '2px' } }, `覆盖 ${d.topicCount} 个主题`)))),
            h('div', { style: boxStyle },
              !activeDigest
                ? h('div', { style: { fontSize: '13px', color: 'var(--aw-text-3)', padding: '20px 0' } }, '汇总日报正文将显示在此处。')
                : [
                    h('div', { key: 'm', style: { fontSize: '11px', color: 'var(--aw-text-3)', marginBottom: '8px' } },
                      `生成于 ${fmtTime(activeDigest.createdAt)} · 归档：${activeDigest.archivePath || ''}`),
                    h('div', { key: 'c', className: 'aw-md' }, renderMarkdown(h, activeDigest.content || '', [], () => {})),
                  ]))) : null,

        // 3. 领域档案库（泛化实体：公司 / 球队球员 / 论文方法 / 技术产品，支持置顶防误删与逻辑归档）
        subTab === 'companies' ? h('div', null,
          h('div', { style: { ...boxStyle, fontSize: '12px', color: 'var(--aw-text-2)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' } },
            h('span', null, '按所选垂直领域包自动生成结构化档案维度，并同步建立一条定时增量关注；置顶保护的档案不可误删。'),
            h('label', { style: { display: 'inline-flex', alignItems: 'center', gap: '5px', cursor: 'pointer' } },
              h('input', { type: 'checkbox', checked: showArchived, onChange: e => setShowArchived(e.target.checked) }),
              h('span', null, '显示已归档'))),
          h('form', { onSubmit: handleUpsertCompany, style: { ...boxStyle, display: 'flex', flexWrap: 'wrap', gap: '8px', alignItems: 'center' } },
            h('select', { style: inputStyle, value: coDomain, onChange: e => setCoDomain(e.target.value), title: '选择实体所属领域包' },
              (domainPacks.length ? domainPacks : [{ id: 'industry', labelZh: '商业行研' }, { id: 'sports', labelZh: '体育赛事' }, { id: 'academic', labelZh: '科研学术' }, { id: 'tech', labelZh: '科技工程' }]).map(p =>
                h('option', { key: p.id, value: p.id }, `${p.labelZh}（${p.entityKind?.zh || '档案'}）`))),
            h('input', { style: { ...inputStyle, flex: '1 1 180px' }, placeholder: '实体名称（如：DeepSeek / 掘金队 / DeepSeek-R1）', value: coName, onChange: e => setCoName(e.target.value) }),
            h('input', { style: { ...inputStyle, flex: '2 1 240px' }, placeholder: '重点关注方向（可选）', value: coFocus, onChange: e => setCoFocus(e.target.value) }),
            h('button', { type: 'submit', className: 'aw-mode-btn active', disabled: Boolean(busy) || !coName.trim() },
              busy.startsWith('co-') ? '建档/取证中…' : '建档 / 增量更新')),
          h('div', { style: { display: 'grid', gridTemplateColumns: '300px 1fr', gap: '14px', alignItems: 'start' } },
            h('div', { style: boxStyle },
              h('div', { style: { fontWeight: 600, fontSize: '13px', marginBottom: '8px' } }, `领域档案库 (${companies.filter(c => showArchived || !c.archived).length})`),
              companies.filter(c => showArchived || !c.archived).length === 0
                ? h('div', { style: { fontSize: '12px', color: 'var(--aw-text-3)' } }, '尚未建档。输入名称即可多源取证并生成本地 Markdown 档案。')
                : companies.filter(c => showArchived || !c.archived).map(c => h('div', {
                    key: c.id,
                    onClick: () => setActiveCompanyId(c.id),
                    style: {
                      padding: '10px', borderRadius: '10px', marginBottom: '8px', cursor: 'pointer', opacity: c.archived ? 0.6 : 1,
                      border: `1px solid ${activeCompany?.id === c.id ? 'var(--aw-brand)' : 'var(--aw-border)'}`,
                      background: activeCompany?.id === c.id ? 'var(--aw-brand-soft)' : 'var(--aw-sunken)',
                    },
                  },
                    h('div', { style: { fontWeight: 600, fontSize: '13px' } }, `${c.pinned ? '[置顶] ' : ''}${c.name} (v${c.revision || 1})`),
                    h('div', { style: { fontSize: '11px', color: 'var(--aw-text-3)', marginTop: '3px' } },
                      `${c.entityKind || '档案'} · ${fmtTime(c.updatedAt)} · 来源 ${c.cardCount || 0}${c.archived ? ' · 已归档' : ''}`),
                    h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: '5px', marginTop: '6px' } },
                      h('button', { type: 'button', className: 'aw-filter active', disabled: Boolean(busy), onClick: (ev) => { ev.stopPropagation(); handleUpsertCompany(null, c.name, c.focus, c.domain) } }, '刷新'),
                      h('button', { type: 'button', className: 'aw-filter', disabled: Boolean(busy), onClick: (ev) => { ev.stopPropagation(); handleCompanyFlag(c.id, { pinned: !c.pinned }) } }, c.pinned ? '取消置顶' : '置顶保护'),
                      h('button', { type: 'button', className: 'aw-filter', disabled: Boolean(busy), onClick: (ev) => { ev.stopPropagation(); handleCompanyFlag(c.id, { archived: !c.archived }) } }, c.archived ? '恢复' : '归档'),
                      h('button', { type: 'button', className: 'aw-filter', disabled: Boolean(busy) || c.pinned, title: c.pinned ? '置顶保护中不可删' : '永久删除', onClick: (ev) => { ev.stopPropagation(); handleDeleteCompany(c.id) } }, '删除'))))),
            h('div', { style: boxStyle },
              !activeCompany
                ? h('div', { style: { fontSize: '13px', color: 'var(--aw-text-3)', padding: '20px 0' } }, '选择左侧公司查看结构化全量信息档案与来源账本。')
                : [
                    h('div', { key: 'h', style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '10px', gap: '8px', flexWrap: 'wrap' } },
                      h('div', null,
                        h('strong', { style: { fontSize: '15px' } }, `${activeCompany.name} · 全量信息档案`),
                        h('div', { style: { fontSize: '11px', color: 'var(--aw-text-3)' } },
                          `v${activeCompany.revision || 1} · 更新于 ${fmtTime(activeCompany.updatedAt)} · 归档：${activeCompany.archivePath || ''}`)),
                      onOpenNativeSession
                        ? h('button', {
                            type: 'button', className: 'aw-mode-btn active',
                            onClick: () => onOpenNativeSession({ query: `${activeCompany.name} 公司深度分析`, mode: 'research', answer: activeCompany.summary, cards: activeCompany.cards || [] }),
                          }, '在 DSH 原生会话深挖 ↗')
                        : null),
                    h('div', { key: 'md', className: 'aw-md' }, renderMarkdown(h, activeCompany.summary || '', activeCompany.cards || [], () => {})),
                  ]))) : null,

        // 4. 友商分析
        subTab === 'compare' ? h('div', null,
          h('div', { style: boxStyle },
            h('div', { style: { fontWeight: 600, fontSize: '13px', marginBottom: '8px' } },
              `勾选参与横向对比的公司（至少 2 家，已选 ${selectedCompanyIds.length} 家）`),
            companies.length < 2
              ? h('div', { style: { fontSize: '12px', color: 'var(--aw-text-3)' } }, '请先在「公司信息库」至少为 2 家公司建档，再发起基于实证档案的友商横向对比。')
              : [
                  h('div', { key: 'cks', style: { display: 'flex', flexWrap: 'wrap', gap: '8px', marginBottom: '10px' } },
                    companies.map(c => {
                      const checked = selectedCompanyIds.includes(c.id)
                      return h('label', {
                        key: c.id,
                        style: {
                          display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '5px 10px', borderRadius: '999px', cursor: 'pointer', fontSize: '12px',
                          border: `1px solid ${checked ? 'var(--aw-brand)' : 'var(--aw-border)'}`,
                          background: checked ? 'var(--aw-brand-soft)' : 'var(--aw-sunken)',
                        },
                      },
                        h('input', {
                          type: 'checkbox', checked,
                          onChange: () => setSelectedCompanyIds(prev => checked ? prev.filter(x => x !== c.id) : [...prev, c.id]),
                        }),
                        h('span', null, c.name))
                    })),
                  h('div', { key: 'ctrl', style: { display: 'flex', flexWrap: 'wrap', gap: '8px', alignItems: 'center' } },
                    h('input', { style: { ...inputStyle, flex: '2 1 280px' }, value: compareDims, onChange: e => setCompareDims(e.target.value), placeholder: '对比维度（用顿号或逗号分隔）' }),
                    h('input', { style: { ...inputStyle, flex: '1 1 200px' }, value: compareExtra, onChange: e => setCompareExtra(e.target.value), placeholder: '补充分析要求（可选）' }),
                    h('button', { type: 'button', className: 'aw-mode-btn active', disabled: Boolean(busy) || selectedCompanyIds.length < 2, onClick: handleCompare },
                      busy === 'compare' ? '生成对比报告中…' : '生成友商对比')),
                ]),
          h('div', { style: { display: 'grid', gridTemplateColumns: '260px 1fr', gap: '14px', alignItems: 'start' } },
            h('div', { style: boxStyle },
              h('div', { style: { fontWeight: 600, fontSize: '13px', marginBottom: '8px' } }, `历史友商报告 (${comparisons.length})`),
              comparisons.length === 0
                ? h('div', { style: { fontSize: '12px', color: 'var(--aw-text-3)' } }, '暂无友商对比报告。')
                : comparisons.map(r => h('div', {
                    key: r.id,
                    onClick: () => setActiveCompareId(r.id),
                    style: {
                      padding: '8px 10px', borderRadius: '8px', marginBottom: '6px', cursor: 'pointer', fontSize: '12px',
                      border: `1px solid ${activeCompare?.id === r.id ? 'var(--aw-brand)' : 'var(--aw-border)'}`,
                      background: activeCompare?.id === r.id ? 'var(--aw-brand-soft)' : 'var(--aw-sunken)',
                    },
                  },
                    h('div', { style: { fontWeight: 600 } }, r.title),
                    h('div', { style: { color: 'var(--aw-text-3)', marginTop: '2px' } }, fmtTime(r.createdAt))))),
            h('div', { style: boxStyle },
              !activeCompare
                ? h('div', { style: { fontSize: '13px', color: 'var(--aw-text-3)', padding: '20px 0' } }, '选择或生成友商对比报告后在此查看。')
                : [
                    h('div', { key: 'h', style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '10px', gap: '8px', flexWrap: 'wrap' } },
                      h('div', null,
                        h('strong', { style: { fontSize: '15px' } }, activeCompare.title),
                        h('div', { style: { fontSize: '11px', color: 'var(--aw-text-3)' } },
                          `${fmtTime(activeCompare.createdAt)} · 归档：${activeCompare.archivePath || ''}`)),
                      onOpenNativeSession
                        ? h('button', {
                            type: 'button', className: 'aw-mode-btn active',
                            onClick: () => onOpenNativeSession({ query: `友商对比：${activeCompare.title}`, mode: 'compare', answer: activeCompare.content, cards: [] }),
                          }, '在 DSH 原生会话深挖 ↗')
                        : null),
                    h('div', { key: 'c', className: 'aw-md' }, renderMarkdown(h, activeCompare.content || '', [], () => {})),
                  ]))) : null))
  }
}
