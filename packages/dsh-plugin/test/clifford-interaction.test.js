import test from 'node:test'
import assert from 'node:assert/strict'

import {
  analyzeTracksClifford,
  buildWorkerContextPacket,
  buildSynthesisBrief,
  cliffordGeometricProduct,
  cliffordGateWarnings,
} from '../dsh/clifford-interaction.js'
import { assignTeamRoles, rolePromptDirective } from '../dsh/clifford-team.js'
import { buildFollowUpPlan } from '../dsh/wide-research-scheduler.js'
import { createWideResearchTool } from '../dsh/wide-research.js'

test('cliffordGeometricProduct computes shifted antisymmetric wedge with directional torque', () => {
  const u = new Map([['alpha', 0.8], ['beta', 0.6], ['gamma', 0.1]])
  const v = new Map([['beta', 0.6], ['gamma', 0.8], ['delta', 0.3]])
  const gpUv = cliffordGeometricProduct(u, v)
  const gpVu = cliffordGeometricProduct(v, u)
  assert.ok(gpUv.wedgeNorm >= 0)
  assert.ok(Math.abs(gpUv.wedgeTorque + gpVu.wedgeTorque) < 1e-3)
  assert.ok(gpUv.alignedTerms.includes('beta'))
})

test('analyzeTracksClifford: zero false positives on cross-metric/year numbers, detects caliber-consistent conflicts', () => {
  const mk = (id, claim, title = 't') => ({
    track: { id, title }, status: 'completed',
    result: { trackId: id, summary: claim, findings: [claim], sources: [{ key: id, title, url: 'https://' + id + '.example/1', claim, excerpt: '' }], disagreements: [], gaps: [] },
  })
  // gross margin vs net margin: not a conflict
  assert.equal(analyzeTracksClifford([mk('gm', '公司 2025 年毛利率为 45%，高于行业均值', '毛利率'), mk('nm', '公司 2025 年净利率为 12%，费用率上升', '净利率')], { question: '财务' }).wedgeTensions.length, 0)
  // 2023 vs 2024 revenue: different period, not a conflict
  assert.equal(analyzeTracksClifford([mk('y23', '2023年储能电池业务营收为 52 亿元', '2023营收'), mk('y24', '2024年储能电池业务营收达到 68 亿元', '2024营收')], { question: '储能' }).wedgeTensions.length, 0)
  // true numeric conflict: 50亿美元 vs 3.5billion (50亿 vs 35亿美元, diff 30% >= 25%)
  const r = analyzeTracksClifford([mk('u1', '公司 2025 年营收为 50 亿美元，保持增长'), mk('u2', '据财报，公司 2025 年营收为 3.5 billion 美元，保持增长')], { question: '公司营收' })
  assert.equal(r.wedgeTensions.length, 1)
  assert.equal(r.wedgeTensions[0].kind, 'numeric_conflict')
})

test('analyzeTracksClifford: metric attribution stays in clause (shipment 120GWh vs 260GWh with growth suffix)', () => {
  const mk = (id, claim, title = 't') => ({
    track: { id, title }, status: 'completed',
    result: { trackId: id, summary: claim, findings: [claim], sources: [{ key: id, title, url: 'https://' + id + '.example/1', claim, excerpt: '' }], disagreements: [], gaps: [] },
  })
  // 120GWh 属于 shipment（后半句「同比增长」不能把它抢判成 growth_rate），260GWh 必须与它同桶才能检出冲突
  const r = analyzeTracksClifford([
    mk('s1', '2025年全球储能电池出货量为 120GWh，同比增长明显', '出货量A'),
    mk('s2', '2025年全球储能电池出货量达到 260GWh，行业高景气', '出货量B'),
  ], { question: '储能电池研究' })
  assert.equal(r.wedgeTensions.length, 1)
  assert.equal(r.wedgeTensions[0].kind, 'numeric_conflict')
  assert.equal(r.wedgeTensions[0].metric, 'shipment')
})

test('analyzeTracksClifford detects semantic homogenization and builds clean followups + reconciliation closure', () => {
  const body = '新能源储能电池市场规模持续扩张 磷酸铁锂电芯成本下降 头部厂商产能利用率提升'
  const homog = [1, 2, 3].map(i => ({
    track: { id: 'h' + i, title: '报告' + i }, status: 'completed',
    result: { trackId: 'h' + i, summary: body, findings: [body], sources: [{ title: '储能', url: 'https://m' + i + '.example/1', claim: body }], disagreements: [], gaps: [] },
  }))
  const hAna = analyzeTracksClifford(homog, { question: '储能市场' })
  assert.equal(hAna.semanticHomogenized, true)
  assert.ok(cliffordGateWarnings(hAna).some(w => w.id === 'semantic_track_homogenization'))

  const t1 = { track: { id: 'a', title: 'A' }, status: 'completed', result: { trackId: 'a', summary: 'AI 芯片市场规模 2026 达到 120亿美元', findings: ['市场规模 120亿美元'], sources: [{ title: 'A', url: 'https://a.example/1', claim: '2026年 AI 芯片市场规模达到 120亿美元' }] } }
  const t2 = { track: { id: 'b', title: 'B' }, status: 'completed', result: { trackId: 'b', summary: 'AI 芯片市场规模 2026 达到 480亿美元', findings: ['市场规模 480亿美元'], sources: [{ title: 'B', url: 'https://b.example/2', claim: '2026年 AI 芯片市场规模达到 480亿美元' }] } }
  const ana = analyzeTracksClifford([t1, t2], { question: 'AI 芯片市场规模' })
  assert.equal(ana.wedgeTensions.length, 1)
  const fups = buildFollowUpPlan([t1, t2], 2, ana, 'AI 芯片市场规模')
  assert.ok(fups.some(f => f.id.startsWith('wedge-reconcile-')) && fups.some(f => f.role === 'quant_auditor'))
  const pkt = buildWorkerContextPacket(ana, 'a', { role: 'quant_auditor', sources: t1.result.sources })
  assert.ok(pkt.includes('Clifford Geometric Context') && pkt.includes('Wedge Tensions'))
})

test('assignTeamRoles binds distinct specialist roles and directives', () => {
  const tracks = assignTeamRoles([
    { id: 't1', title: '官方一手定义与出处', rationale: 'official filings' },
    { id: 't2', title: '成本与市场规模数据测算', rationale: 'quant' },
    { id: 't3', title: '质疑反例与证伪风险', rationale: 'falsification' },
    { id: 't4', title: '英文国际视角对照', rationale: 'international' },
  ])
  assert.deepEqual(tracks.map(t => t.role), ['primary_retriever', 'quant_auditor', 'falsifier', 'cross_lingual'])
  assert.ok(tracks.every(t => t.role_directive && rolePromptDirective(t.role).includes('Role=')))
})

test('createWideResearchTool dispatches role-based subagents, injects Clifford context, and reconciles explained tensions', async () => {
  const capturedPrompts = []
  const ctx = {
    subagents: {
      getProvider: () => ({ capabilities: { outputSchema: true, depthLimit: true } }),
      list: () => ['mock'],
      startActivation: async ({ label, request }) => {
        const promptText = request.prompt[0].text
        capturedPrompts.push({ label, promptText })
        let structured
        if (label === 'wide-research-plan') {
          structured = {
            tracks: [
              { id: 't1', title: 'Track 1 量化数据测算', question: 'CliffordNet latency bench A', rationale: 'quant_auditor role', depends_on: [] },
              { id: 't2', title: 'Track 2 官方一手检索', question: 'CliffordNet latency bench B', rationale: 'primary_retriever role', depends_on: [] },
            ],
          }
        } else if (label === 'research:t1') {
          structured = {
            trackId: 't1', summary: 'CliffordNet inference latency 12ms',
            findings: ['CliffordNet inference latency 12ms on GPU'],
            sources: [{ title: 'Bench A', url: 'https://a.example/bench', sourceType: 'paper', claim: 'CliffordNet inference latency is 12ms', excerpt: 'latency 12ms', confidence: 'high', limitations: 'GPU only' }],
            disagreements: [], gaps: [],
          }
        } else if (label === 'research:t2') {
          structured = {
            trackId: 't2', summary: 'CliffordNet inference latency 180ms',
            findings: ['CliffordNet inference latency 180ms on CPU'],
            sources: [{ title: 'Bench B', url: 'https://b.example/bench', sourceType: 'blog', claim: 'CliffordNet inference latency is 180ms', excerpt: 'latency 180ms', confidence: 'high', limitations: 'CPU only' }],
            disagreements: [], gaps: [],
          }
        } else if (label.startsWith('research:wedge-reconcile-')) {
          structured = {
            trackId: label.replace('research:', ''), summary: 'Official benchmark reconciles 12ms GPU vs 180ms CPU',
            findings: ['12ms is GPU FP16, 180ms is CPU FP32'],
            sources: [{ title: 'Official Docs', url: 'https://official.example/docs', sourceType: 'docs', claim: 'Official docs explain 12ms GPU FP16 vs 180ms CPU FP32 precision condition scope', excerpt: '12ms GPU FP16 vs 180ms CPU FP32 precision scope', confidence: 'high', limitations: 'none' }],
            disagreements: [], gaps: [],
          }
        } else if (label === 'wide-research-synthesis') {
          structured = {
            executiveSummary: 'CliffordNet latency is 12ms on GPU [S1] and 180ms on CPU [S2].',
            answer: '### Latency\n- GPU FP16 achieves 12ms [S1][S3].\n- CPU FP32 takes 180ms [S2][S3].',
            caveats: [], unansweredQuestions: [],
          }
        }
        return { childId: 'child-' + capturedPrompts.length, result: Promise.resolve({ stopReason: 'completed', structured }), dispose: async () => {} }
      },
    },
  }

  const tool = createWideResearchTool(ctx, { reportDir: '' }, {
    toolName: 'wide_research',
    providerName: 'mock',
    buildChildToolFilters: () => ({ allow: [], deny: ['wide_research'] }),
  })

  const out = await tool.execute(
    { question: 'CliffordNet inference latency benchmark', execution_mode: 'agent', delivery_mode: 'inline' },
    { agent: { id: 'root' }, signal: new AbortController().signal },
  )

  const reconcileCall = capturedPrompts.find(p => p.label.startsWith('research:wedge-reconcile-'))
  assert.ok(reconcileCall, 'expected Clifford wedge reconciliation follow-up subagent to be dispatched')
  assert.ok(reconcileCall.promptText.includes('Clifford Geometric Context'), 'follow-up subagent must receive Clifford context packet')
  assert.ok(reconcileCall.promptText.includes('Role=quant_auditor'), 'reconcile subagent must carry quant_auditor role directive')

  const synthCall = capturedPrompts.find(p => p.label === 'wide-research-synthesis')
  assert.ok(synthCall.promptText.includes('cliffordBrief'), 'synthesis prompt must include compact cliffordBrief')
  assert.ok(out.sources.some(s => s.url === 'https://official.example/docs'), 'reconciliation source must enter final ledger')
  // v2 closure: 官方口径说明解释了 12ms (FP16 GPU) vs 180ms (FP32 CPU) -> 张力已消解，不再误封顶 medium
  assert.ok(!out.quality_gate_results.warnings.some(w => w.id === 'cross_track_wedge_tension'), 'reconciled tension should not stay capped')
})

test('ARGO_CLIFFORD_TEAM=0 disables role directives in dispatched worker prompts', async () => {
  process.env.ARGO_CLIFFORD_TEAM = '0'
  process.env.ARGO_CLIFFORD_INTERACTION = '0'
  try {
    const prompts = []
    const ctx = {
      subagents: {
        getProvider: () => ({ capabilities: { outputSchema: true, depthLimit: true } }),
        list: () => ['mock'],
        startActivation: async ({ label, request }) => {
          prompts.push({ label, text: request.prompt[0].text })
          const structured = label === 'wide-research-plan'
            ? { tracks: [{ id: 't1', title: 'A', question: 'q1', rationale: 'r1' }, { id: 't2', title: 'B', question: 'q2', rationale: 'r2' }] }
            : label === 'wide-research-synthesis'
              ? { executiveSummary: 's', answer: 'a', caveats: [], unansweredQuestions: [] }
              : { trackId: label.slice(9), summary: label, findings: [label + ' unique fact'], sources: [{ title: 'S', url: 'https://s.example/' + label, sourceType: 'web', claim: label, excerpt: '', confidence: 'medium', limitations: '' }], disagreements: [], gaps: [] }
          return { childId: label, result: Promise.resolve({ stopReason: 'completed', structured }), dispose: async () => {} }
        },
      },
    }
    const tool = createWideResearchTool(ctx, { reportDir: '' }, {
      toolName: 'wide_research', providerName: 'mock', buildChildToolFilters: () => ({ allow: [], deny: ['wide_research'] }),
    })
    const out = await tool.execute(
      { question: 'legacy check', execution_mode: 'agent', delivery_mode: 'inline' },
      { agent: { id: 'root' }, signal: new AbortController().signal },
    )
    const workerPrompts = prompts.filter(p => p.label.startsWith('research:'))
    assert.ok(workerPrompts.length >= 2)
    assert.ok(workerPrompts.every(p => !p.text.includes('Role=')))
    assert.equal(out.stats.plannedTracks, 2)
  } finally {
    delete process.env.ARGO_CLIFFORD_TEAM
    delete process.env.ARGO_CLIFFORD_INTERACTION
  }
})
