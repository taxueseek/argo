import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Readable } from 'node:stream'
import { createIntelHub } from '../dsh/intel-hub.js'
import { createWorkbenchHandler } from '../dsh/workbench.js'

function mockReq(method, url, bodyObj = null, headers = {}) {
  const req = bodyObj !== null ? Readable.from([Buffer.from(JSON.stringify(bodyObj))]) : new EventEmitter()
  req.method = method
  req.url = url
  req.headers = { host: '127.0.0.1:8080', ...headers }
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

test('intel-hub: topic incremental URL dedup, digest with custom prompt, company dossier archive, and peer comparison', async () => {
  const baseDir = mkdtempSync(join(tmpdir(), 'argo-intel-hub-'))
  try {
    let runCount = 0
    const hub = createIntelHub({}, {}, () => ({}), {
      baseDir,
      envFn: async () => ({}),
      searchFn: async (query) => {
        runCount += 1
        if (query.includes('AlphaCorp')) {
          return { cards: [{ index: 1, title: 'Alpha 发布 v2', url: 'https://alpha.test/v2', source: 'web', snippet: '发布多模态引擎' }] }
        }
        if (query.includes('BetaCorp')) {
          return { cards: [{ index: 1, title: 'Beta 降价 50%', url: 'https://beta.test/price', source: 'web', snippet: 'API 全面降价' }] }
        }
        // 主题追踪：第 1 次返回 2 条，第 2 次返回 1 条重复 + 1 条新增
        if (runCount === 1) {
          return {
            cards: [
              { index: 1, title: '动态 A', url: 'https://news.test/a', source: 'news', snippet: 'A 内容' },
              { index: 2, title: '动态 B', url: 'https://news.test/b/', source: 'news', snippet: 'B 内容' },
            ],
          }
        }
        return {
          cards: [
            { index: 1, title: '动态 B', url: 'https://news.test/b', source: 'news', snippet: 'B 内容' },
            { index: 2, title: '动态 C', url: 'https://news.test/c', source: 'news', snippet: 'C 新增内容' },
          ],
        }
      },
      llmFn: async ({ messages }) => ({ ok: true, text: `合成结果：\n${messages[0].content[0].text.slice(0, 120)}` }),
    })

    // 1. 主题创建与两次运行验证 URL 增量去重
    const added = hub.addTopic({ title: 'AI 追踪', query: 'AI agent releases', requirements: '只看开源' })
    assert.equal(added.ok, true)
    const tid = added.item.id

    const r1 = await hub.runTopic(tid)
    assert.equal(r1.ok, true)
    assert.equal(r1.item.lastNewCount, 2)
    assert.equal(r1.item.lastCardCount, 2)

    const r2 = await hub.runTopic(tid)
    assert.equal(r2.ok, true)
    assert.equal(r2.item.lastNewCount, 1, '重复 URL（含尾斜杠）应被去重，仅计新增 1 条')
    assert.equal(r2.item.history.length, 2)

    // 2. 自定义汇总 Prompt + 生成汇总日报并落盘 Markdown
    const savedPrompt = hub.saveDigestPrompt('请按三点输出核心变化')
    assert.equal(savedPrompt.digestPrompt, '请按三点输出核心变化')
    const dg = await hub.generateDigest()
    assert.equal(dg.ok, true)
    assert.equal(dg.item.topicCount, 1)
    assert.ok(existsSync(dg.item.archivePath))
    assert.match(readFileSync(dg.item.archivePath, 'utf8'), /每日情报汇总/)

    // 3. 公司建档与增量升级 + Markdown 落盘
    const c1 = await hub.upsertCompany({ name: 'AlphaCorp', focus: '产品发布' })
    assert.equal(c1.item.revision, 1)
    assert.ok(existsSync(c1.item.archivePath))
    const c1v2 = await hub.upsertCompany({ name: 'AlphaCorp', focus: '产品发布' })
    assert.equal(c1v2.item.revision, 2)

    const c2 = await hub.upsertCompany({ name: 'BetaCorp', focus: '商业定价' })
    assert.equal(c2.item.revision, 1)

    // 4. 友商对比：不足 2 家必须失败，>=2 家生成归档报告
    await assert.rejects(() => hub.compareCompanies({ companyIds: [c1.item.id] }), /至少需要选择 2 家/)
    const cmp = await hub.compareCompanies({ companyIds: [c1.item.id, c2.item.id], dimensions: ['产品', '定价'] })
    assert.equal(cmp.ok, true)
    assert.equal(cmp.item.companyNames.length, 2)
    assert.ok(existsSync(cmp.item.archivePath))

    const ov = hub.getOverview({ hasLlm: true })
    assert.equal(ov.onboarding.doneCount, 4)
  } finally {
    rmSync(baseDir, { recursive: true, force: true })
  }
})

test('workbench /argo/api/intel/* routes enforce validation and serve /argo/workbench-intel.js with ETag', async () => {
  const baseDir = mkdtempSync(join(tmpdir(), 'argo-intel-route-'))
  const handler = createWorkbenchHandler({}, {}, () => ({}), {
    intelOptions: {
      baseDir,
      envFn: async () => ({}),
      searchFn: async () => ({ cards: [] }),
      llmFn: async () => ({ ok: true, text: 'ok' }),
    },
  })
  try {
    const js1 = mockRes()
    await handler(mockReq('GET', '/argo/workbench-intel.js'), js1)
    assert.equal(js1.statusCode, 200)
    assert.ok(js1.headers.etag)
    const js2 = mockRes()
    await handler(mockReq('GET', '/argo/workbench-intel.js', null, { 'if-none-match': js1.headers.etag }), js2)
    assert.equal(js2.statusCode, 304)

    const ov = mockRes()
    await handler(mockReq('GET', '/argo/api/intel/overview'), ov)
    assert.equal(ov.statusCode, 200)
    assert.equal(ov.json().onboarding.total, 4)

    // 空查询创建主题返回 400
    const badTopic = mockRes()
    await handler(mockReq('POST', '/argo/api/intel/topics', { title: '   ' }), badTopic)
    assert.equal(badTopic.statusCode, 400)

    // 无已运行主题生成汇总返回 400
    const badDigest = mockRes()
    await handler(mockReq('POST', '/argo/api/intel/digest', {}), badDigest)
    assert.equal(badDigest.statusCode, 400)
  } finally {
    handler.dispose()
    rmSync(baseDir, { recursive: true, force: true })
  }
})
