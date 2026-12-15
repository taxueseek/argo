import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import {
  BUILTIN_DOMAIN_PACKS,
  buildDomainTracks,
  deleteUserDomainPack,
  getDomainPack,
  listDomainPacks,
  upsertUserDomainPack,
} from '../dsh/domain-packs.js'
import { createIntelHub } from '../dsh/intel-hub.js'
import { buildRadarHotspots } from '../dsh/workbench-suggestions.js'
import { annotateEvidenceTier } from '../dsh/workbench-search.js'
import { createWorkbenchHandler } from '../dsh/workbench.js'

function mockRes() {
  const chunks = []
  const headers = {}
  return {
    statusCode: 200,
    writableEnded: false,
    headersSent: false,
    headers,
    setHeader(k, v) { headers[k.toLowerCase()] = v },
    flushHeaders() { this.headersSent = true },
    write(c) { chunks.push(String(c)) },
    end(c) { if (c) chunks.push(String(c)); this.writableEnded = true },
    body() { return chunks.join('') },
    json() { return JSON.parse(chunks.join('')) },
  }
}

function mockReq(method, url, body = null) {
  const payload = body !== null ? Buffer.from(JSON.stringify(body), 'utf8') : null
  return {
    method,
    url,
    headers: { host: '127.0.0.1:3080', origin: 'http://127.0.0.1:3080' },
    socket: { remoteAddress: '127.0.0.1' },
    on() {},
    async *[Symbol.asyncIterator]() { if (payload) yield payload },
  }
}

test('domain-packs: built-in 5 MECE packs, sports tracks, layered user override & fail-fast validation', (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-dp-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))

  const builtins = listDomainPacks(dir)
  assert.deepEqual(builtins.map(p => p.id), ['general', 'academic', 'industry', 'tech', 'sports'])

  const sportsTracks = buildDomainTracks('sports', 'NBA 季后赛', 4, dir)
  assert.equal(sportsTracks.length, 4)
  assert.equal(sportsTracks[0].id, 'track-official-results')
  assert.match(sportsTracks[0].question, /NBA 季后赛/)
  assert.deepEqual(sportsTracks[3].depends_on, ['track-official-results', 'track-tactical-stats', 'track-roster-injury'])

  assert.throws(() => upsertUserDomainPack({ id: 'BAD ID!', labelZh: '非法' }, dir), /ID/)
  assert.throws(() => upsertUserDomainPack({ id: 'medical', labelZh: '' }, dir), /名称/)

  const added = upsertUserDomainPack({
    id: 'medical',
    labelZh: '临床医学',
    labelEn: 'Medical',
    keywords: ['临床试验', 'FDA'],
    entityKindZh: '药物/疗法',
  }, dir)
  assert.equal(added.ok, true)
  assert.equal(added.pack.layer, 'user')
  assert.equal(added.pack.overridesBuiltin, false)
  assert.equal(added.pack.entityKind.zh, '药物/疗法')
  assert.equal(listDomainPacks(dir).length, 6)

  // Override built-in without mutating BUILTIN_DOMAIN_PACKS
  upsertUserDomainPack({ id: 'sports', labelZh: '体育与电竞', keywords: ['LPL', 'NBA'] }, dir)
  assert.equal(getDomainPack('sports', dir).labelZh, '体育与电竞')
  assert.equal(getDomainPack('sports', dir).overridesBuiltin, true)
  assert.equal(BUILTIN_DOMAIN_PACKS.find(p => p.id === 'sports').labelZh, '体育赛事')

  // Deleting override restores built-in; deleting unoverridden built-in fails fast
  const restored = deleteUserDomainPack('sports', dir)
  assert.equal(restored.restoredBuiltin, true)
  assert.equal(getDomainPack('sports', dir).labelZh, '体育赛事')
  assert.throws(() => deleteUserDomainPack('sports', dir), /内置领域包不可删除/)
})

test('intel-hub: incremental change-only noise reduction, supersedes chain, blocker runLogs & pin protection', async (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-intel-planb-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))

  let round = 0
  let llmCalls = 0
  const searchFn = async () => {
    round += 1
    if (round <= 2) {
      return { cards: [{ index: 1, title: '掘金伤病更新', url: 'https://sports.example/1', source: 'web', snippet: '约基奇出战成疑' }] }
    }
    if (round === 3) {
      return { cards: [{ index: 1, title: '掘金官方宣布复出', url: 'https://sports.example/2', source: 'web', snippet: '约基奇确认首发出战' }] }
    }
    throw new Error('upstream_rate_limited')
  }
  const llmFn = async () => {
    llmCalls += 1
    return { ok: true, text: `第 ${llmCalls} 版追踪结论 [1]` }
  }

  const hub = createIntelHub({}, {}, () => undefined, { baseDir: dir, searchFn, llmFn, envFn: async () => ({}) })
  const added = hub.addTopic({ title: 'NBA 掘金', query: '掘金 伤病', template: 'sports', keywords: ['掘金', '约基奇'] })
  assert.equal(added.item.domain, 'sports')
  assert.equal(added.item.notifyOnChangeOnly, true)

  // Run 1: initial run -> changed, LLM called once
  const r1 = await hub.runTopic(added.item.id)
  assert.equal(r1.changeStatus, 'changed')
  assert.equal(llmCalls, 1)
  const h1Id = r1.item.history[0].id
  assert.equal(r1.item.history[0].supersedes, null)

  // Run 2: same URLs -> unchanged, LLM skipped (noise reduction), runLogs records unchanged
  const r2 = await hub.runTopic(added.item.id)
  assert.equal(r2.changeStatus, 'unchanged')
  assert.equal(llmCalls, 1)
  assert.equal(r2.item.lastSummary, '第 1 版追踪结论 [1]')

  // Run 3: new URL -> changed, LLM called, supersedes points to h1Id
  const r3 = await hub.runTopic(added.item.id)
  assert.equal(r3.changeStatus, 'changed')
  assert.equal(llmCalls, 2)
  assert.equal(r3.item.history[0].supersedes, h1Id)

  // Run 4: failure -> failed + blocker logged
  const r4 = await hub.runTopic(added.item.id)
  assert.equal(r4.ok, false)
  assert.equal(r4.changeStatus, 'failed')
  assert.equal(r4.item.lastBlocker, 'upstream_rate_limited')

  const ov = hub.getOverview({})
  assert.equal(ov.runLogs.length, 4)
  assert.equal(ov.runLogs[0].status, 'failed')
  assert.equal(ov.runLogs[0].blocker, 'upstream_rate_limited')
  assert.equal(ov.runLogs[2].status, 'unchanged')

  // Generalized entity vault (sports) + pin protection + logical archive
  round = 0
  const co = await hub.upsertCompany({ name: '丹佛掘金', domain: 'sports' })
  assert.equal(co.item.domain, 'sports')
  assert.equal(co.item.entityKind, '球队/球员')
  hub.setCompanyFlags(co.item.id, { pinned: true, archived: true })
  assert.throws(() => hub.deleteCompany(co.item.id), (err) => err.code === 'ENTITY_PROTECTED')
  hub.setCompanyFlags(co.item.id, { pinned: false })
  const afterDel = hub.deleteCompany(co.item.id)
  assert.equal(afterDel.companies.length, 0)

  // Unified morning digest with hotspots
  const dig = await hub.generateDigest({ hotspots: ['NBA 季后赛对阵出炉'] })
  assert.equal(dig.ok, true)
  assert.ok(dig.item.content.length > 0)
})

test('radar hotspots classify domains, prioritize matched user topics, and annotateEvidenceTier sets 3 tiers', () => {
  const radar = buildRadarHotspots({
    lang: 'zh',
    domain: 'sports',
    topics: [{ id: 't1', title: '掘金', query: 'NBA 掘金', keywords: ['掘金'], enabled: true }],
    domainPacks: BUILTIN_DOMAIN_PACKS,
    hotspotStore: {
      refreshTime: '08:30',
      zh: ['某品牌财报营收超预期', 'NBA 掘金季后赛伤病最新消息', '英超阿森纳绝杀战报'],
      en: [],
    },
  })
  assert.equal(radar.ok, true)
  assert.equal(radar.items.length, 2)
  assert.equal(radar.items[0].title, 'NBA 掘金季后赛伤病最新消息')
  assert.equal(radar.items[0].domain, 'sports')
  assert.equal(radar.items[0].matchedTopics[0].id, 't1')

  const tiered = annotateEvidenceTier([
    { url: 'https://a.com/1', domain: 'a.com', verified: true, credibility: 0.9, snippet: 'full' },
    { url: 'https://b.com/2', domain: 'b.com', verified: false, credibility: 0.6, snippet: 'corroborated' },
    { url: 'https://c.com/3', domain: 'c.com', verified: false, credibility: 0.2, snippet: 'weak' },
  ])
  assert.deepEqual(tiered.map(c => c.evidenceTier), ['verified', 'inferred', 'unverified'])
})

test('workbench HTTP API exposes /argo/api/domain-packs and /argo/api/radar/hotspots', async (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'argo-wb-planb-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const prevState = process.env.ARGO_STATE_DIR
  process.env.ARGO_STATE_DIR = dir
  t.after(() => { if (prevState === undefined) delete process.env.ARGO_STATE_DIR; else process.env.ARGO_STATE_DIR = prevState })

  const handler = createWorkbenchHandler({ get: () => null }, {}, () => undefined, { intelOptions: { baseDir: join(dir, 'intel') } })
  t.after(() => handler.dispose?.())

  const rGet = mockRes()
  await handler(mockReq('GET', '/argo/api/domain-packs'), rGet)
  assert.equal(rGet.statusCode, 200)
  assert.equal(rGet.json().packs.some(p => p.id === 'sports'), true)

  const rPost = mockRes()
  await handler(mockReq('POST', '/argo/api/domain-packs', { id: 'esports', labelZh: '电子竞技', keywords: ['英雄联盟', 'DOTA2'] }), rPost)
  assert.equal(rPost.statusCode, 200)
  assert.equal(rPost.json().pack.id, 'esports')

  const rRadar = mockRes()
  await handler(mockReq('GET', '/argo/api/radar/hotspots?lang=zh&domain=all'), rRadar)
  assert.equal(rRadar.statusCode, 200)
  assert.equal(rRadar.json().ok, true)
})

test('workbench-client: Cordis strict proxy throwing on direct ctx.locale access does not crash resolveLang', async () => {
  const { createWorkbenchApp } = await import('../dsh/workbench-client.js')
  const strictCtx = new Proxy({
    get(key) {
      if (key === 'locale') return { getSnapshot: () => ({ active: 'zh' }), subscribe: () => () => {} }
      return undefined
    },
  }, {
    get(target, prop) {
      if (prop === 'locale' || prop === 'configForms') {
        throw new Error(`cannot get property "${String(prop)}" without inject`)
      }
      return target[prop]
    },
  })
  const reactStub = { createElement: () => null, useState: (i) => [typeof i === 'function' ? i() : i, () => {}], useEffect: () => {}, useRef: (v) => ({ current: v }) }
  const App = createWorkbenchApp(strictCtx, reactStub)
  assert.equal(App._resolveLang(), 'zh')
})

