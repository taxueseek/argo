import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Config } from '../dsh/index.js'
import { DEFAULTS, DEFAULT_NATIVE_TOOLS } from '../dsh/runner.js'
import { NATIVE_TOOLS } from '../dsh/native-tools.mjs'

const CANONICAL_DEFAULT_NATIVE_TOOLS = [
  'argo_search', 'argo_fetch', 'argo_code', 'argo_evidence', 'argo_clarify', 'argo_crawl',
]
// 退役别名（2026-12-17 方案乙）：五个纯别名工具已退出模型可见面，不再进规格表；
// argo_local_search 仍在规格表内但不属于默认六件，保持同列断言。
const FACADE_ALIASES = [
  'argo_local_search', 'argo_social_search', 'argo_job',
  'argo_extract', 'argo_article', 'argo_pdf',
]
const RETIRED_ALIASES = FACADE_ALIASES.slice(1)

function plain(parsed, key) {
  const value = parsed[key]
  return value !== null && typeof value === 'object' && typeof value.get === 'function' ? value.get() : value
}

test('Defaults: native tools keep the canonical core six and exclude facade aliases', () => {
  assert.deepEqual([...DEFAULT_NATIVE_TOOLS], CANONICAL_DEFAULT_NATIVE_TOOLS)
  assert.deepEqual([...DEFAULTS.nativeTools], CANONICAL_DEFAULT_NATIVE_TOOLS)
  for (const name of DEFAULTS.nativeTools) {
    assert.ok(Object.hasOwn(NATIVE_TOOLS, name), `默认原生工具不在规格表: ${name}`)
  }
  for (const alias of FACADE_ALIASES) {
    assert.ok(!DEFAULTS.nativeTools.includes(alias), `${alias} 是门面别名，默认应由 argo_search / argo_fetch 覆盖`)
  }
  for (const retired of RETIRED_ALIASES) {
    assert.ok(!Object.hasOwn(NATIVE_TOOLS, retired), `${retired} 已退役，不应再进原生规格表`)
  }
  assert.ok(!DEFAULTS.nativeTools.includes('argo_research'), 'argo_research 不应进入原生默认集')
})

test('Config: volatile settings expose defaults and reject unknown native tools', (t) => {
  // 仓内单测没有 node_modules；schema 只在装进 DSH profile 后可用。
  if (Config === undefined) {
    t.skip('@deepseek-ai/schemastery not installed in this checkout')
    return
  }

  const parsed = Config({})
  assert.equal(plain(parsed, 'searchProviderEnabled'), true)
  assert.equal(plain(parsed, 'fetchProviderEnabled'), true)
  assert.equal(plain(parsed, 'nativeTimeoutMs'), 60000)
  assert.equal(plain(parsed, 'searchConcurrency'), 3)
  assert.deepEqual(plain(parsed, 'nativeTools'), CANONICAL_DEFAULT_NATIVE_TOOLS)
  // keyRefs 默认名单由 sync_backends.py 派生（issue #41 收口），不再是单条硬编码
  const keyRefs = plain(parsed, 'keyRefs')
  assert.ok(Array.isArray(keyRefs) && keyRefs.length > 1,
    'keyRefs 默认名单应由派生块供给全量 ref（issue #41）')
  assert.ok(keyRefs.includes('DEEPSEEK_API_KEY'), '派生名单丢了历史默认项')

  const source = parsed.nativeTools
  assert.equal(typeof source.get, 'function', 'nativeTools 必须是 volatile 引用，设置页才能热改')

  assert.throws(() => Config({ nativeTools: ['argo_nope'] }), /expected "argo_search"/)
  assert.throws(() => Config({ searchTimeoutMs: 'abc' }), /expected number/)
})
