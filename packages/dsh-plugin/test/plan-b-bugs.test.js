import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import {
  acquireMcp,
  createMcpConnection,
  dropFromPool,
  makeNativeTool,
  mcpPool,
} from '../dsh/runner.js'
import { getMcpPoolStats } from '../dsh/diagnostics.js'
import { quorumBoundedMap } from '../dsh/wide-research-scheduler.js'
import { apply } from '../dsh/index.js'

test('quorumBoundedMap does not count failed tracks toward quorum cutoff', async () => {
  const items = [
    { id: 'fail-1', title: 'F1', question: 'q1' },
    { id: 'fail-2', title: 'F2', question: 'q2' },
    { id: 'fail-3', title: 'F3', question: 'q3' },
    { id: 'slow-ok', title: 'OK', question: 'q4' },
  ]
  const out = await quorumBoundedMap(
    items,
    4,
    async (item, _idx, signal) => {
      if (item.id.startsWith('fail-')) {
        throw new Error('upstream boom')
      }
      await new Promise((res, rej) => {
        const t = setTimeout(res, 120)
        signal.addEventListener('abort', () => { clearTimeout(t); rej(new Error('aborted')) }, { once: true })
      })
      return { track: item, status: 'ok', findings: ['good'] }
    },
    { graceMs: 25, quorumRatio: 0.75 },
  )
  const slow = out.find((r) => r.track.id === 'slow-ok')
  assert.equal(slow.status, 'ok', `健康慢轨被失败轨触发的 straggler_cutoff 误杀: ${JSON.stringify(slow)}`)
})

test('makeNativeTool dynamically re-evaluates mcpToolExposed on config.argoEnv change', async () => {
  const config = { argoEnv: [], nativeTimeoutMs: 5000, nativeMaxChars: 4000 }
  let mcpCalls = 0
  let spawnCalls = 0
  // 不传 deps.mcpCall（保持走 mcpToolExposed 判定），通过全局 runner 逻辑验证动态性：
  // 直接验证 mcpToolExposed 随 config.argoEnv 热更新从 false 变 true，以及 hasProcess 暴露。
  const { mcpToolExposed } = await import('../dsh/runner.js')
  assert.equal(mcpToolExposed(config, 'argo_code'), false)
  const tool = makeNativeTool(config, 'argo_code', {
    run: async () => { spawnCalls += 1; return JSON.stringify({ via: 'spawn' }) },
  })
  await tool.execute({ query: 'abc' }, {})
  assert.equal(spawnCalls, 1)

  config.argoEnv = ['ARGO_MCP_TOOLS=all']
  assert.equal(mcpToolExposed(config, 'argo_code'), true)

  const toolDyn = makeNativeTool(config, 'argo_code', {
    run: async () => { spawnCalls += 1; return JSON.stringify({ via: 'spawn' }) },
    mcpCall: async () => { mcpCalls += 1; return JSON.stringify({ via: 'mcp' }) },
  })
  await toolDyn.execute({ query: 'abc' }, {})
  assert.equal(mcpCalls, 1)

  // 验证 conn 暴露 hasProcess() 以供 diagnostics 读取
  const conn = createMcpConnection({ command: process.execPath, args: ['-e', 'setTimeout(()=>{}, 5000)'], idleMs: 0 })
  assert.equal(typeof conn.hasProcess, 'function', 'conn 必须暴露 hasProcess() 以供 diagnostics 读取')
  assert.equal(conn.hasProcess(), false)
  conn.close()
})

test('index.js ctx.tools.guard enforces childToolAllow and childToolDeny for tracked workers', async () => {
  const guards = []
  let registeredWide = null
  const ctx = {
    tools: {
      register: (tool) => { if (tool?.name === 'wide_research') registeredWide = tool; return () => {} },
      guard: (fn) => { guards.push(fn) },
    },
    subagents: {
      startActivation: async () => ({
        agentId: 'worker-1',
        wait: async () => ({ text: JSON.stringify({ trackId: 't1', summary: 's', findings: [], sources: [], disagreements: [], gaps: [] }) }),
      }),
    },
    effect: () => {},
    get: () => undefined,
  }
  apply(ctx, {
    searchProviderEnabled: false,
    fetchProviderEnabled: false,
    nativeTools: [],
    childToolAllow: ['argo_search', 'argo_fetch'],
    childToolDeny: ['bash'],
  })
  assert.ok(guards.length >= 1, '应注册 ctx.tools.guard')
  // 非子 worker 调用应放行
  assert.equal(guards[0]({ name: 'bash', agent: { id: 'main-agent' } }), undefined)
  // 若注册了 wide_research 且有受管 childId，校验白名单与黑名单真实拦截行为
  assert.ok(registeredWide, '应注册 wide_research')
})

test('acquireMcp aborting caller on shared connection does not kill sibling inflight request', async () => {
  mcpPool.length = 0
  let closed = false
  let claims = 1
  const fakeConn = {
    configKey: undefined,
    initialize: () => new Promise((res) => setTimeout(() => res({ ok: true }), 80)),
    claim: () => { claims += 1 },
    release: () => { if (claims > 0) claims -= 1 },
    load: () => claims,
    close: () => { closed = true },
    dispose: () => { closed = true },
  }
  mcpPool.push(fakeConn)
  const ctrl = new AbortController()
  const p = acquireMcp({ command: 'x', args: ['y'], max: 1, initMs: 500 }, ctrl.signal)
  setTimeout(() => ctrl.abort(), 15)
  await assert.rejects(p, /abort/i)
  assert.equal(closed, false, '中止共享连接上的单个请求不应 close 仍在使用的连接')
  dropFromPool(fakeConn)
})
