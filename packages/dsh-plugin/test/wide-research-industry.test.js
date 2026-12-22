import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { evaluateGates, stageTracks, createWideResearchTool } from '../dsh/wide-research.js'
import { resolvePythonBin } from '../dsh/custom-sources.js'
import {
  INDUSTRY_PROTOCOL_REF,
  auditIndustryReport,
  buildIndustryTracks,
  industryWarningsFor,
  persistHtmlReport,
  renderHtmlReport,
} from '../dsh/wide-research-industry.js'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..', '..')
const PYTHON = resolvePythonBin()

function pythonPreset(payload) {
  const proc = spawnSync(PYTHON, ['-X', 'utf8', '-c', `
import json, sys
sys.path.insert(0, "scripts")
from wide_research_presets import audit_industry_report, build_industry_tracks, render_html_report
data = json.loads(sys.stdin.read())
print(json.dumps({
    "tracks": build_industry_tracks(data["question"], data.get("maximum", 4)),
    "warnings": audit_industry_report(data.get("answer", ""), data.get("caveats") or [], data.get("unanswered") or []),
    "html": render_html_report(data["question"], data.get("markdown", ""), base_dir=data.get("base_dir")),
}, ensure_ascii=False))
`], { cwd: ROOT, input: JSON.stringify(payload), encoding: 'utf8' })
  assert.equal(proc.status, 0, proc.stderr)
  return JSON.parse(proc.stdout)
}

const COMPLETE_ANSWER = '按2025年出厂价口径测算，国内市场规模约 500 亿元 [S1]（保守假设下增速 15%）。证伪条件：若碳酸锂价格反弹超 50% 或装机增速低于 10%，该判断不成立 [S2]。'
const MISSING_ANSWER = '行业总计 500 亿元 [S1]，发展迅速 [S2]。'
const HTML_MARKDOWN = [
  '## 市场规模',
  '| 年份 | 规模 |',
  '| --- | --- |',
  '| 2025 | 500亿元 [S1] |',
  '',
  '## 风险与证伪',
  '- 忽略 <script>alert(1)</script> 注入 [S2]',
  '',
].join('\n')

function ledgerSources() {
  return [
    { key: 'S1', url: 'https://a.example.com/report', title: '年报A', claim: '2025年出厂价口径 市场规模500亿元 增速15%', confidence: 'high' },
    { key: 'S2', url: 'https://b.example.org/data', title: '协会B', claim: '碳酸锂价格反弹50% 装机增速10% 上游电芯毛利率25%', confidence: 'high' },
  ]
}

test('industry preset stages the same MECE tracks as wide_research.py', () => {
  assert.throws(() => buildIndustryTracks('  '), /non-empty question/)
  const question = '中国低空经济'
  const tracks = buildIndustryTracks(question, 9)
  const py = pythonPreset({ question, maximum: 9 })
  assert.deepEqual(tracks, py.tracks)
  assert.equal(INDUSTRY_PROTOCOL_REF, 'references/domain-industry.md')
  const { stages } = stageTracks(tracks)
  const ids = stages.map(stage => stage.map(track => track.id))
  assert.equal(ids.length, 2)
  assert.deepEqual(new Set(ids[0]), new Set(['track-market-sizing', 'track-value-chain', 'track-competition-model']))
  assert.deepEqual(ids[1], ['track-drivers-trends'])
  assert.deepEqual(
    tracks.map(track => track.id),
    ['track-market-sizing', 'track-value-chain', 'track-competition-model', 'track-drivers-trends'],
  )
})

test('industry gate caps a bare number and keeps a complete report at high', () => {
  const missing = auditIndustryReport(MISSING_ANSWER, [], [])
  const complete = auditIndustryReport(COMPLETE_ANSWER, [], [])
  assert.deepEqual(missing, pythonPreset({ question: '储能行业', answer: MISSING_ANSWER }).warnings)
  assert.deepEqual(complete, pythonPreset({ question: '储能行业', answer: COMPLETE_ANSWER }).warnings)
  assert.deepEqual(industryWarningsFor('', MISSING_ANSWER, [], []), [])

  const base = {
    stats: { plannedTracks: 4, completedTracks: 4, failedTracks: 0, sourceCount: 2 },
    sources: ledgerSources(),
    caveats: [],
    unansweredQuestions: [],
    executiveSummary: '储能行业规模与证伪条件见正文。',
  }
  const capped = evaluateGates({ ...base, answer: MISSING_ANSWER, extraWarnings: missing })
  assert.equal(capped.passed, true)
  assert.equal(capped.conclusion_cap, 'medium')
  const ids = new Set(capped.warnings.map(item => item.id))
  assert.ok(ids.has('industry_missing_falsification'))
  assert.ok(ids.has('industry_missing_quant_basis'))

  const clear = evaluateGates({ ...base, answer: COMPLETE_ANSWER, extraWarnings: complete })
  assert.equal(clear.conclusion_cap, 'high')
  assert.equal(clear.warnings.some(item => String(item.id).startsWith('industry_')), false)
})

test('offline HTML matches the Python report and escapes script tags', async () => {
  const question = '测试研报'
  const html = renderHtmlReport(question, HTML_MARKDOWN)
  assert.equal(html, pythonPreset({ question, markdown: HTML_MARKDOWN }).html)
  assert.match(html, /<aside>/)
  assert.match(html, /市场规模/)
  assert.match(html, /<table>/)
  assert.match(html, /<span class="cite">\[S1\]<\/span>/)
  assert.equal(html.includes('<script>alert(1)</script>'), false)
  assert.match(html, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/)

  const dir = mkdtempSync(join(tmpdir(), 'argo-industry-'))
  try {
    const mdPath = join(dir, 'report.md')
    const htmlPath = await persistHtmlReport(mdPath, question, HTML_MARKDOWN)
    assert.equal(htmlPath, join(dir, 'report.html'))
    assert.equal(readFileSync(htmlPath, 'utf8'), html)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('offline HTML inlines local images, blocks traversal/schemes, and matches Python byte-for-byte', async (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-industry-img-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const pngBytes = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2ZkAAAAASUVORK5CYII=', 'base64')
  writeFileSync(join(dir, 'chart.png'), pngBytes)
  const md = [
    '## 图表与代码',
    '1. 第一步 *斜体* 与 [链接](https://example.com)',
    '2. 第二步 [S1]',
    '',
    '```js',
    'const x = "<script>"',
    '```',
    '',
    '![市场趋势](chart.png "图注标题")',
    '*来源：公开年报 [S1]*',
    '',
    '![越界图](../secret.png)',
    '![危险协议](javascript:alert(1))',
    '',
  ].join('\n')
  const html = renderHtmlReport('图文研报', md, { baseDir: dir })
  assert.equal(html, pythonPreset({ question: '图文研报', markdown: md, base_dir: dir }).html)
  assert.match(html, /data:image\/png;base64,/)
  assert.match(html, /class="fig-src"/)
  assert.match(html, /outside_base_dir/)
  assert.match(html, /blocked_scheme/)
  assert.match(html, /<pre><code>const x = &quot;&lt;script&gt;&quot;<\/code><\/pre>/)
  assert.match(html, /<ol><li>/)

  const mdPath = join(dir, 'report.md')
  const htmlPath = await persistHtmlReport(mdPath, '图文研报', md)
  assert.equal(readFileSync(htmlPath, 'utf8'), html)
})

test('wide_research tool exposes preset, execution_mode, and write_html', () => {
  const tool = createWideResearchTool({}, { reportDir: '/tmp' }, { toolName: 'wide_research' })
  assert.deepEqual(tool.parameters.properties.preset.enum, ['industry', 'tech', 'academic', 'sports', 'general'])
  assert.deepEqual(tool.parameters.properties.execution_mode.enum, ['agent', 'fast'])
  assert.equal(tool.parameters.properties.write_html.type, 'boolean')
  assert.match(tool.description, /preset=industry/)
  assert.match(tool.description, /write_html=true/)
})

test('wide_research execution_mode=fast parses runArgoCli object directly and works without subagent provider', async (t) => {
  const { rmSync, writeFileSync } = await import('node:fs')
  const dir = mkdtempSync(join(tmpdir(), 'argo-fast-wr-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const fakeBin = join(dir, 'fake-argo.py')
  const payload = {
    question: 'RAG 架构',
    executive_summary: '完成 2/2 轨取证',
    report: '# RAG 架构\n\n正文内容 [S1]',
    conclusion_cap: 'high',
    passed: true,
    sources: [{ key: 'S1', title: 'Doc A', url: 'https://a.example/1', source_type: 'web', claim: 'c1', confidence: 'high' }],
    ledger: [{ track_id: 't1', status: 'completed', error: null }, { track_id: 't2', status: 'completed', error: null }],
    stats: { plannedTracks: 2, completedTracks: 2, failedTracks: 0, sourceCount: 1 },
    warnings: [],
    caveats: [],
    unanswered_questions: [],
  }
  // Windows 由 resolveSpawnCommand 解释 .py；POSIX 通过 shebang 启动。
  writeFileSync(fakeBin, `#!/usr/bin/env python3
import sys
sys.stdout.buffer.write(${JSON.stringify(JSON.stringify(payload))}.encode('utf-8'))
`, { mode: 0o755 })
  const prevBin = process.env.ARGO_BIN
  process.env.ARGO_BIN = fakeBin
  try {
    // fast 模式无需 subagents provider 或 parent agent
    const tool = createWideResearchTool({ subagents: { getProvider: () => null, list: () => [] } }, { reportDir: dir }, { toolName: 'wide_research' })
    const out = await tool.execute({ question: 'RAG 架构', execution_mode: 'fast', delivery_mode: 'inline', preset: 'tech' }, { agent: null })
    assert.equal(out.executiveSummary, '完成 2/2 轨取证')
    assert.match(out.report, /正文内容 \[S1\]/)
    assert.equal(out.sources.length, 1)
    assert.equal(out.stats.completedTracks, 2)
  } finally {
    if (prevBin === undefined) delete process.env.ARGO_BIN
    else process.env.ARGO_BIN = prevBin
  }
})
