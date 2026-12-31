import test from 'node:test'
import assert from 'node:assert/strict'

import {
  analyzeTracksClifford,
  buildWorkerContextPacket,
  buildSynthesisBrief,
  cliffordGeometricProduct,
} from '../dsh/clifford-interaction.js'
import { buildFollowUpPlan } from '../dsh/wide-research-scheduler.js'
import { createWideResearchTool } from '../dsh/wide-research.js'

test('cliffordGeometricProduct satisfies coherence^2 + wedgeNorm^2 == 1', () => {
  const u = new Map([['alpha', 0.8], ['beta', 0.6]])
  const v = new Map([['alpha', 0.6], ['gamma', 0.8]])
  const gp = cliffordGeometricProduct(u, v)
  const sumSq = gp.coherence ** 2 + gp.wedgeNorm ** 2
  assert.ok(Math.abs(sumSq - 1) < 1e-3, `expected 1, got ${sumSq}`)
  assert.ok(gp.alignedTerms.includes('alpha'))
  assert.ok(gp.uOrthogonalTerms.includes('beta'))
  assert.ok(gp.vOrthogonalTerms.includes('gamma'))
})

test('analyzeTracksClifford detects semantic homogenization and cross-track numeric tension', () => {
  const outcomes = [
    {
      track: { id: 'track-a', title: '报告A', question: 'AI 芯片市场规模' },
      status: 'completed',
      result: {
        trackId: 'track-a',
        summary: 'AI 算力芯片市场规模达到 120亿美元',
        findings: ['市场规模 120亿美元'],
        sources: [{ key: 'S1', title: '报告A', url: 'https://a.example/1', claim: 'AI 算力芯片市场规模达到 120亿美元', excerpt: '' }],
        disagreements: [],
        gaps: [],
      },
    },
    {
      track: { id: 'track-b', title: '报告B', question: 'AI 芯片市场规模' },
      status: 'completed',
      result: {
        trackId: 'track-b',
        summary: 'AI 算力芯片市场规模达到 480亿美元',
        findings: ['市场规模 480亿美元'],
        sources: [{ key: 'S2', title: '报告B', url: 'https://b.example/2', claim: 'AI 算力芯片市场规模达到 480亿美元', excerpt: '' }],
        disagreements: [],
        gaps: [],
      },
    },
  ]

  const analysis = analyzeTracksClifford(outcomes, { question: 'AI 算力芯片市场规模' })
  assert.equal(analysis.trackCount, 2)
  assert.equal(analysis.wedgeTensions.length, 1)
  assert.equal(analysis.wedgeTensions[0].kind, 'numeric_conflict')

  const followUps = buildFollowUpPlan(outcomes, 2, analysis, 'AI 算力芯片市场规模')
  assert.ok(followUps.some(f => f.id.startsWith('wedge-reconcile-')))

  const packet = buildWorkerContextPacket(analysis, 'track-a')
  assert.ok(packet.includes('Clifford Geometric Context'))
  assert.ok(packet.includes('Wedge Tensions'))

  const brief = buildSynthesisBrief(analysis)
  assert.equal(brief.wedgeTensions.length, 1)
})

test('createWideResearchTool injects Clifford O(1) context into follow-up subagents and synthesis brief', async () => {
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
              { id: 't1', title: 'Track 1', question: 'CliffordNet latency bench A', rationale: 'Angle A', depends_on: [] },
              { id: 't2', title: 'Track 2', question: 'CliffordNet latency bench B', rationale: 'Angle B', depends_on: [] },
            ],
          }
        } else if (label === 'research:t1') {
          structured = {
            trackId: 't1',
            summary: 'CliffordNet inference latency 12ms',
            findings: ['CliffordNet inference latency 12ms on GPU'],
            sources: [{ title: 'Bench A', url: 'https://a.example/bench', sourceType: 'paper', claim: 'CliffordNet inference latency is 12ms', excerpt: 'latency 12ms', confidence: 'high', limitations: 'GPU only' }],
            disagreements: [],
            gaps: [],
          }
        } else if (label === 'research:t2') {
          structured = {
            trackId: 't2',
            summary: 'CliffordNet inference latency 180ms',
            findings: ['CliffordNet inference latency 180ms on CPU'],
            sources: [{ title: 'Bench B', url: 'https://b.example/bench', sourceType: 'blog', claim: 'CliffordNet inference latency is 180ms', excerpt: 'latency 180ms', confidence: 'high', limitations: 'CPU only' }],
            disagreements: [],
            gaps: [],
          }
        } else if (label.startsWith('research:wedge-reconcile-')) {
          structured = {
            trackId: label.replace('research:', ''),
            summary: 'Official benchmark reconciles 12ms GPU vs 180ms CPU',
            findings: ['12ms is GPU FP16, 180ms is CPU FP32'],
            sources: [{ title: 'Official Docs', url: 'https://official.example/docs', sourceType: 'docs', claim: '12ms GPU FP16 vs 180ms CPU FP32', excerpt: '12ms GPU FP16 vs 180ms CPU FP32', confidence: 'high', limitations: 'none' }],
            disagreements: [],
            gaps: [],
          }
        } else if (label === 'wide-research-synthesis') {
          structured = {
            executiveSummary: 'CliffordNet latency is 12ms on GPU [S1] and 180ms on CPU [S2].',
            answer: '### Latency\n- GPU FP16 achieves 12ms [S1][S3].\n- CPU FP32 takes 180ms [S2][S3].',
            caveats: ['GPU vs CPU hardware basis differs [S1][S2].'],
            unansweredQuestions: [],
          }
        }
        return {
          childId: `child-${capturedPrompts.length}`,
          result: Promise.resolve({ stopReason: 'completed', structured }),
          dispose: async () => {},
        }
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
  assert.ok(reconcileCall.promptText.includes('Clifford Geometric Context'), 'follow-up subagent must receive O(1) Clifford context packet')

  const synthCall = capturedPrompts.find(p => p.label === 'wide-research-synthesis')
  assert.ok(synthCall.promptText.includes('cliffordBrief'), 'synthesis prompt must include compact cliffordBrief')
  assert.ok(out.sources.some(s => s.url === 'https://official.example/docs'), 'reconciliation source must enter final ledger')
  assert.ok(out.quality_gate_results.warnings.some(w => w.id === 'cross_track_wedge_tension'))
})
