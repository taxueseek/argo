// topic-merge.test.js — 方案一（主题单真源）回归门：
// 1. 旧 watches 迁移进 topics（去重、留痕重命名）；
// 2. 主题 nextRunAt 调度（建主题即排期、运行后顺延、暂停不跑、恢复重排）；
// 3. 垂直模板只预填字段（mode/domain/dimensions），不新增实体；
// 4. /watches 兼容层只读写主题，返回旧形状；
// 5. 主题运行走自身 mode/domain，增量去重不变。
import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Readable } from 'node:stream'
import { createIntelHub, TOPIC_TEMPLATES } from '../dsh/intel-hub.js'
import { createWorkbenchHandler } from '../dsh/workbench.js'
import { buildSearchCliArgs } from '../dsh/workbench-search.js'

function mockReq(method, url, bodyObj = null) {
  const req = bodyObj !== null ? Readable.from([Buffer.from(JSON.stringify(bodyObj))]) : new EventEmitter()
  req.method = method
  req.url = url
  req.headers = { host: '127.0.0.1:8080' }
  return req
}

function mockRes() {
  const headers = {}
  let chunks = ''
  return {
    statusCode: 200,
    writableEnded: false,
    destroyed: false,
    headersSent: false,
    setHeader(k, v) { headers[k.toLowerCase()] = v },
    end(data = '') { chunks += String(data); this.writableEnded = true },
    json() { return JSON.parse(chunks || '{}') },
    text() { return chunks },
    headers,
  }
}

test('topic merge: legacy watches migrate once with dedup, nextRunAt scheduling, toggle', async () => {
  const baseDir = mkdtempSync(join(tmpdir(), 'argo-topic-merge-'))
  try {
    const hub = createIntelHub({}, {}, () => ({}), {
      baseDir,
      envFn: async () => ({}),
      searchFn: async () => ({ cards: [{ index: 1, title: 'X', url: 'https://x.test/1', source: 'web', snippet: 's' }] }),
      llmFn: async () => ({ ok: true, text: '摘要' }),
    })

    // 旧 watches 批量迁移：同查询加同模式只迁一次
    const legacy = [
      { id: 'w_old1', query: 'AI agent', mode: 'hotspot', intervalMinutes: 1440, enabled: true, lastSummary: '旧摘要', lastCards: [{ url: 'https://old.test/a' }] },
      { id: 'w_old2', query: 'AI agent', mode: 'hotspot', intervalMinutes: 1440, enabled: true },
      { id: 'w_old3', query: '新能源', mode: 'research', intervalMinutes: 10080, enabled: false },
      { id: 'w_old4', query: '  ', mode: 'general', intervalMinutes: 1440 },
    ]
    const mig = hub.migrateLegacyWatches(legacy)
    assert.equal(mig.topics.length, 2, '空查询跳过、同键重复只迁一条')
    const ai = mig.topics.find(t => t.query === 'AI agent')
    assert.equal(ai.mode, 'hotspot')
    assert.equal(ai.lastSummary, '旧摘要', '迁移保留上次摘要')
    assert.ok(ai.nextRunAt, '迁移后有调度时间')
    assert.deepEqual(ai.seenUrls, ['https://old.test/a'], '迁移保留去重基线')
    const ev = mig.topics.find(t => t.query === '新能源')
    assert.equal(ev.enabled, false, '迁移保留暂停状态')

    // 二次迁移幂等：已存在的键不再重复迁入
    const mig2 = hub.migrateLegacyWatches(legacy)
    assert.equal(mig2.topics.length, 2, '重复迁移幂等')

    // 新建主题即排期；手动运行后顺延；暂停后到期也不跑；恢复重排
    const added = hub.addTopic({ title: '学术追踪', query: 'diffusion models', template: 'academic' })
    assert.equal(added.item.template, 'academic')
    assert.equal(added.item.mode, 'academic')
    assert.equal(added.item.domain, 'academic')
    assert.ok(Array.isArray(added.item.dimensions) && added.item.dimensions.length >= 2, '模板预填维度')
    assert.ok(Date.parse(added.item.nextRunAt) > Date.now(), '新建即排期（未来）')
    assert.equal(added.item.intervalMinutes, 10080, '学术模板默认周更')

    const ran = await hub.runTopic(added.item.id)
    assert.equal(ran.ok, true)
    assert.ok(Date.parse(ran.item.nextRunAt) > Date.now(), '运行后顺延下次')

    const off = hub.setTopicEnabled(added.item.id, false)
    assert.equal(off.item.enabled, false)
    assert.equal(hub.listDueTopics(Date.now() + 365 * 86400000).some(t => t.id === added.item.id), false, '暂停永不到期')
    const on = hub.setTopicEnabled(added.item.id, true)
    assert.ok(Date.parse(on.item.nextRunAt) > Date.now(), '恢复后重新排期')
  } finally {
    rmSync(baseDir, { recursive: true, force: true })
  }
})

test('topic merge: /watches compat layer reads/writes topics with legacy shape and templates', async () => {
  const baseDir = mkdtempSync(join(tmpdir(), 'argo-topic-route-'))
  const legacyFile = join(baseDir, 'legacy-watches.json')
  writeFileSync(legacyFile, JSON.stringify([
    { id: 'w_leg', query: '半导体设备', mode: 'research', intervalMinutes: 4320, enabled: true, nextRunAt: new Date(Date.now() + 3600000).toISOString(), lastSummary: '迁移摘要', lastCards: [] },
  ]), 'utf8')
  const prevLegacy = process.env.ARGO_LEGACY_WATCHES_FILE
  process.env.ARGO_LEGACY_WATCHES_FILE = legacyFile
  const handler = createWorkbenchHandler({}, {}, () => ({}), {
    intelOptions: {
      baseDir: join(baseDir, 'intel'),
      envFn: async () => ({}),
      searchFn: async () => ({ cards: [{ index: 1, title: 'T', url: 'https://t.test/1', source: 'web', snippet: 's' }] }),
      llmFn: async () => ({ ok: true, text: '摘要' }),
    },
  })
  try {
    const list = mockRes()
    await handler(mockReq('GET', '/argo/api/watches'), list)
    assert.equal(list.statusCode, 200)
    const body = list.json()
    assert.equal(body.items.length, 1, '旧 watches 已迁入主题')
    assert.equal(body.items[0].query, '半导体设备')
    assert.ok(body.items[0].nextRunAt, '兼容形状带 nextRunAt')
    assert.ok(body.templates && body.templates.academic, '列表附模板目录')
    assert.equal(existsSync(legacyFile), false, '旧文件迁移后重命名留痕')
    assert.ok(readdirSync(baseDir).some(f => f.includes('migrated-')), '留痕文件存在')

    const created = mockRes()
    await handler(mockReq('POST', '/argo/api/watches', { query: '推理芯片', mode: 'research', domain: 'finance', intervalMinutes: 1440 }), created)
    assert.equal(created.statusCode, 200)
    const c = created.json()
    assert.equal(c.item.domain, 'finance', '域限定透传到主题')
    assert.equal(c.items.length, 2)

    const run = mockRes()
    await handler(mockReq('POST', '/argo/api/watches/run', { id: c.item.id }), run)
    assert.equal(run.statusCode, 200)
    assert.equal(run.json().item.lastStatus, 'ok')
    assert.ok(run.json().item.nextRunAt, '运行后顺延')

    const missing = mockRes()
    await handler(mockReq('POST', '/argo/api/watches/run', { id: 'nope' }), missing)
    assert.equal(missing.statusCode, 404)

    const tpl = mockRes()
    await handler(mockReq('GET', '/argo/api/intel/templates'), tpl)
    assert.equal(tpl.json().templates.media.domain, 'video')
  } finally {
    handler.dispose()
    if (prevLegacy === undefined) delete process.env.ARGO_LEGACY_WATCHES_FILE
    else process.env.ARGO_LEGACY_WATCHES_FILE = prevLegacy
    rmSync(baseDir, { recursive: true, force: true })
  }
})

test('topic merge: buildSearchCliArgs carries domain only when set', () => {
  const withDomain = buildSearchCliArgs('q', 'academic', true, { domain: 'academic' })
  assert.ok(withDomain.includes('--domain') && withDomain.includes('academic'))
  const without = buildSearchCliArgs('q', 'hotspot', false)
  assert.ok(!without.includes('--domain'), '无域时不下推（路由自动选源）')
  assert.ok(TOPIC_TEMPLATES.company.dimensions.length >= 3)
})
