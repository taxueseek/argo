import test from 'node:test'
import assert from 'node:assert/strict'
import { checkLoopbackAndOrigin, isLoopbackAddress, isLoopbackHost } from '../dsh/route-guard.js'
import { exactIndependentCount, scanCitations } from '../dsh/cite-check.js'
import { buildFollowUpPlan, quorumBoundedMap } from '../dsh/wide-research-scheduler.js'

function mulberry32(seed) {
  let a = seed >>> 0
  return () => {
    a |= 0
    a = (a + 0x6d2b79f5) | 0
    let t = Math.imul(a ^ (a >>> 15), 1 | a)
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

test('property: route-guard accepts IPv6 [::1] and all loopback Origin/Host pairs consistently', () => {
  const rng = mulberry32(20261204)
  const ipv6Cases = [
    { peer: '::1', host: '[::1]:3000', origin: 'http://[::1]:3000' },
    { peer: '::1', host: '[::1]:8080', origin: 'https://[::1]:8080' },
    { peer: '[::1]', host: '[::1]:3000', origin: 'http://[::1]:3000' },
    { peer: '::ffff:127.0.0.1', host: '127.0.0.1:3000', origin: 'http://127.0.0.1:3000' },
    { peer: '127.0.0.1', host: 'localhost:3000', origin: 'http://localhost:3000' },
  ]
  for (const c of ipv6Cases) {
    assert.equal(
      checkLoopbackAndOrigin({}, { socket: { remoteAddress: c.peer }, headers: { host: c.host, origin: c.origin } }),
      true,
      `expected loopback request to pass: ${JSON.stringify(c)}`,
    )
    assert.equal(isLoopbackAddress(new URL(c.origin).hostname), true, `hostname from ${c.origin} must be loopback`)
    assert.equal(isLoopbackHost(c.host), true, `host ${c.host} must be loopback`)
  }

  // Randomized 127.x.y.z loopback space
  for (let i = 0; i < 60; i += 1) {
    const b = Math.floor(rng() * 256)
    const c = Math.floor(rng() * 256)
    const d = Math.floor(rng() * 256)
    const port = 1024 + Math.floor(rng() * 60000)
    const ip = `127.${b}.${c}.${d}`
    assert.equal(isLoopbackAddress(ip), true)
    assert.equal(
      checkLoopbackAndOrigin({}, {
        socket: { remoteAddress: ip },
        headers: { host: `${ip}:${port}`, origin: `http://${ip}:${port}` },
      }),
      true,
    )
  }
})

test('property: route-guard rejects non-loopback peers and evil origins regardless of X-Forwarded-For', () => {
  const badPeers = ['10.0.0.1', '192.168.1.5', '8.8.8.8', '172.16.0.2', '127.256.0.1', '2001:db8::1']
  for (const peer of badPeers) {
    assert.equal(
      checkLoopbackAndOrigin({}, {
        socket: { remoteAddress: peer },
        headers: { host: '127.0.0.1:3000', 'x-forwarded-for': '127.0.0.1' },
      }),
      false,
      `non-loopback peer ${peer} must be rejected`,
    )
  }

  const badOrigins = [
    'http://127.0.0.1.evil.com',
    'http://localhost.evil.com:3000',
    'https://evil.example.com',
    'http://10.0.0.1:3000',
    'null',
  ]
  for (const origin of badOrigins) {
    assert.equal(
      checkLoopbackAndOrigin({}, {
        socket: { remoteAddress: '127.0.0.1' },
        headers: { host: '127.0.0.1:3000', origin },
      }),
      false,
      `evil origin ${origin} must be rejected`,
    )
  }
})

test('property: cite-check ignores citations inside code fences/inline code and exactIndependentCount is permutation-invariant', () => {
  const rng = mulberry32(99123)
  const sources = [
    { key: 'S1', claim: '2026年全球市场规模达到 120 亿元，同比增长 18.5%。', excerpt: '2026年全球市场规模达到 120 亿元，同比增长 18.5%。' },
    { key: 'S2', claim: '2026年全球市场规模达到 120 亿元，同比增长 18.5%。', excerpt: '2026年全球市场规模达到 120 亿元，同比增长 18.5%。' },
    { key: 'S3', claim: '海外业务收入 45 亿美元，毛利率 42.3%，研发费用占比 15%。', excerpt: '海外业务收入 45 亿美元，毛利率 42.3%，研发费用占比 15%。' },
    { key: 'S4', claim: '短摘要', excerpt: '' },
  ]

  // Code blocks containing fake citations [S99] must never trigger dangling
  const md = '正文数据 120 亿元 [S1]。\n```js\nconst fake = "[S99]";\n```\n行内 `[S88]` 不应算悬空。'
  const scan = scanCitations(md, sources)
  assert.equal(scan.dangling.size, 0)
  assert.equal(scan.markerCount, 1)
  assert.deepEqual(scan.numericMisses, [])

  // exactIndependentCount must be invariant to arbitrary permutations of sources
  const baseCount = exactIndependentCount(sources)
  assert.equal(baseCount, 3) // S1+S2 merged, S3 solo, S4 short solo
  for (let i = 0; i < 30; i += 1) {
    const shuffled = [...sources].sort(() => rng() - 0.5)
    assert.equal(exactIndependentCount(shuffled), baseCount)
  }
})

test('property: wide-research-scheduler prevents double follow-up per track and absorbs late straggler rejections', async () => {
  // 1. A track with both error and partial gaps must consume at most 1 follow-up slot
  const outcomes = [
    {
      track: { id: 't1', title: 'Track 1', question: 'Q1' },
      error: 'timeout',
      result: { gaps: ['missing Q1 revenue'] },
    },
    {
      track: { id: 't2', title: 'Track 2', question: 'Q2' },
      result: { gaps: ['missing Q2 margin'] },
    },
  ]
  const plan = buildFollowUpPlan(outcomes, 2)
  assert.equal(plan.length, 2)
  assert.deepEqual(plan.map(p => p.id), ['t1-followup', 't2-gap'])

  // 2. Late rejection from a straggler mapper after cutoff must not trigger unhandledRejection
  let unhandled = 0
  const onUnhandled = () => { unhandled += 1 }
  process.on('unhandledRejection', onUnhandled)
  try {
    const items = [{ id: 'fast' }, { id: 'slow' }]
    const res = await quorumBoundedMap(
      items,
      2,
      (item) => {
        if (item.id === 'fast') return Promise.resolve({ track: item, status: 'ok' })
        return new Promise((_, reject) => {
          setTimeout(() => reject(new Error('late boom after cutoff')), 40)
        })
      },
      { quorumRatio: 0.5, graceMs: 10 },
    )
    assert.equal(res[0].status, 'ok')
    assert.equal(res[1].status, 'cancelled_straggler')
    await new Promise(r => setTimeout(r, 70))
    assert.equal(unhandled, 0, 'late straggler rejection must be absorbed')
  } finally {
    process.off('unhandledRejection', onUnhandled)
  }
})
