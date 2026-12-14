// contracts.test.js — 客户端与宿主之间的「同一件事别写两遍」门禁。
//
// 为什么需要它：DSH 客户端插件的行为失效大多是静默的。
//   - 注册到宿主没有声明的槽位：inject 的回调永不执行，不报错、不打日志，按钮直接不出现
//     （外部反馈 issue #60：划词浮层写进了不存在的 `global`）；
//   - 槽位 kind 与 option 名不匹配：list 槽位给 key，宿主直接抛，条目挂不上；
//   - 客户端 import 的模块路径与 Host 实际挂的路由不一致：加载失败被 catch 吞掉，
//     整个工作台（含侧栏入口）一起消失；
//   - 同一个默认值在服务端与客户端各写一份：改了一边忘了另一边，行为悄悄分叉。
//
// 这几类都属于「两处真源」，用静态门禁钉住，比每次靠人肉核对便宜。

import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { dirname, join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const PKG_ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const DSH_DIR = join(PKG_ROOT, 'dsh')
const HOST_SLOTS = JSON.parse(readFileSync(join(PKG_ROOT, '../../contracts/host-slots.json'), 'utf8'))

// 槽位契约单一真源：kind 决定注册时给 id（list/hoc）还是 key（keyed）。
const SLOTS_IN_USE = new Map(HOST_SLOTS.slots.map((slot) => [slot.name, slot]))

const OPTION_BY_KIND = { list: 'id', keyed: 'key' }

function clientFiles() {
  return readdirSync(DSH_DIR)
    .filter((name) => name.endsWith('.js') || name.endsWith('.mjs'))
    .sort()
    .map((name) => join(DSH_DIR, name))
}

function extractBalancedBraceBody(text, openBraceIndex) {
  let depth = 0
  for (let i = openBraceIndex; i < text.length; i++) {
    const ch = text[i]
    if (ch === '{') depth += 1
    else if (ch === '}') {
      depth -= 1
      if (depth === 0) return text.slice(openBraceIndex + 1, i)
    }
  }
  return ''
}

/** 抠出每一处槽位调用：形式（inject/register）、槽位名、options 文本、位置。 */
function slotCalls(file) {
  const text = readFileSync(file, 'utf8')
  const rel = relative(PKG_ROOT, file)
  const lineOf = (index) => text.slice(0, index).split('\n').length
  const calls = []
  for (const m of text.matchAll(/\.slots\.inject\(\s*['"]([^'"]+)['"]/g)) {
    calls.push({ where: `${rel}:${lineOf(m.index)}`, form: 'inject', name: m[1], options: '' })
  }
  for (const m of text.matchAll(/\.slots\.register\(\s*\{/g)) {
    const body = extractBalancedBraceBody(text, m.index + m[0].length - 1)
    const named = /name:\s*['"]([^'"]+)['"]/.exec(body)
    if (named === null) continue
    calls.push({ where: `${rel}:${lineOf(m.index)}`, form: 'register', name: named[1], options: body })
  }
  return calls
}

/** 提取插件在父槽位 `children: { '<child>': { kind: 'single', ... } }` 中自声明的私有子槽位。 */
function declaredChildSlots() {
  const children = new Map()
  for (const file of clientFiles()) {
    const text = readFileSync(file, 'utf8')
    for (const m of text.matchAll(/children:\s*\{/g)) {
      const body = extractBalancedBraceBody(text, m.index + m[0].length - 1)
      for (const entry of body.matchAll(/['"]([^'"]+)['"]\s*:\s*\{([^{}]*)\}/g)) {
        const kindMatch = /kind:\s*['"]([^'"]+)['"]/.exec(entry[2])
        children.set(entry[1], { name: entry[1], kind: kindMatch ? kindMatch[1] : 'single', child: true })
      }
    }
  }
  return children
}

function allCalls() {
  return clientFiles().flatMap(slotCalls)
}

test('槽位名必须在官方目录里：自造槽位不报错，只会静默不渲染（issue #60）', () => {
  const childSlots = declaredChildSlots()
  const offenders = allCalls()
    .filter((call) => !SLOTS_IN_USE.has(call.name) && !childSlots.has(call.name))
    .map((call) => `${call.where}  ${call.form}(${JSON.stringify(call.name)})`)

  assert.deepEqual(offenders, [],
    '这些槽位不在官方声明目录中，inject 的回调永远不会执行。'
    + `先核对宿主包的槽位声明再登记进 SLOTS_IN_USE：\n  ${offenders.join('\n  ')}`)
})

test('注册 option 与槽位 kind 对齐：list 给 id、keyed 给 key', () => {
  const offenders = []
  for (const call of allCalls()) {
    if (call.form !== 'register') continue
    const slot = SLOTS_IN_USE.get(call.name)
    if (slot === undefined) continue // 私有 single 子槽位或未登记槽位（由上一条用例报告）
    const wanted = OPTION_BY_KIND[slot.kind]
    if (!wanted) continue
    const wrong = slot.kind === 'list' ? 'key' : 'id'
    if (!new RegExp(`\\b${wanted}:`).test(call.options)) {
      offenders.push(`${call.where}  ${call.name}（${slot.kind} 需要 options.${wanted}）`)
    } else if (new RegExp(`\\b${wrong}:`).test(call.options)) {
      offenders.push(`${call.where}  ${call.name}（${slot.kind} 不接受 options.${wrong}）`)
    }
  }
  assert.deepEqual(offenders, [], `宿主对 option 名是硬契约，给错直接抛或条目挂不上：\n  ${offenders.join('\n  ')}`)
})

test('每个 inject 的槽位都真的注册了条目', () => {
  const calls = allCalls()
  const injected = new Set(calls.filter((c) => c.form === 'inject').map((c) => c.name))
  const registered = new Set(calls.filter((c) => c.form === 'register').map((c) => c.name))
  const dangling = [...injected].filter((name) => !registered.has(name))
  assert.deepEqual(dangling, [], `订阅了槽位却没有注册条目，等于白等：${dangling.join(', ')}`)
})

test('划词浮层固定在 shell.overlay 且用 id（issue #60 回归）', () => {
  const pill = allCalls().find((call) => call.form === 'register' && /argo-workbench-pill/.test(call.options))
  assert.ok(pill, '找不到划词浮层的槽位注册')
  assert.equal(pill.name, 'shell.overlay', '划词浮层必须挂 shell.overlay，而不是自造的 global')
  assert.match(pill.options, /\bid:\s*['"]argo-workbench-pill['"]/, 'shell.overlay 是 list 槽位，必须给 id')
  assert.doesNotMatch(pill.options, /\bkey:\s*['"]argo-workbench-pill['"]/, 'list 槽位给 key 会被宿主拒绝')
})

test('客户端 import 的模块路径与 Host 实际挂的路由同源', () => {
  const served = new Set(
    [...readFileSync(join(DSH_DIR, 'workbench.js'), 'utf8')
      .matchAll(/path === ['"](\/argo\/[\w.-]+)['"]/g)].map((m) => m[1]),
  )
  const imported = []
  for (const file of clientFiles()) {
    const text = readFileSync(file, 'utf8')
    for (const m of text.matchAll(/(?:from\s+|import\(\s*)['"](\/argo\/[\w.-]+)['"]/g)) imported.push(m[1])
  }

  const unserved = imported.filter((path) => !served.has(path))
  assert.deepEqual(unserved, [], `客户端要加载的模块没有对应路由，加载失败会被吞掉：\n  ${unserved.join('\n  ')}`)
})

test('工作台入口不静态导入 md/intel，侧栏注册不被附属模块链阻塞', () => {
  const wb = readFileSync(join(DSH_DIR, 'workbench-client.js'), 'utf8')
  assert.doesNotMatch(wb, /^import\s.+\bfrom\s+['"][^'"]+['"]/m, 'workbench-client.js 顶层不得有静态导入：侧栏/划词注册必须先于 md 与 intel 视图送达')
  assert.match(wb, /import\(\s*['"]\/argo\/workbench-md\.js['"]\s*\)/, 'markdown 与样式应改为按需动态导入')
  assert.match(wb, /import\(\s*['"]\/argo\/workbench-intel\.js['"]\s*\)/, '情报追踪视图应改为按需动态导入')
})

test('热点刷新默认时刻在服务端与客户端只允许一个值', () => {
  const read = (file, re) => {
    const m = re.exec(readFileSync(join(DSH_DIR, file), 'utf8'))
    assert.ok(m, `${file} 里找不到默认刷新时刻`)
    return m[1]
  }
  const server = read('workbench-suggestions.js', /const DEFAULT_REFRESH_TIME = ['"]([^'"]+)['"]/)
  const client = read('workbench-client.js', /const DEFAULT_REFRESH_TIME = ['"]([^'"]+)['"]/)
  assert.equal(client, server, '客户端默认刷新时刻与服务端分叉，会导致首页显示与实际轮询时间不一致')
})

test('界面开关由配置驱动：侧栏按 sidebarEntry 注册，划词按 selectionPill 判断并订阅同步', () => {
  const wb = readFileSync(join(DSH_DIR, 'workbench-client.js'), 'utf8')
  assert.doesNotMatch(wb, /argo-workbench:prefs\.v1/, '划词开关不应再落 localStorage，统一走宿主配置')
  assert.match(wb, /readSwitch\(ctx,\s*'selectionPill',\s*true\)/, '划词浮层必须读宿主配置 selectionPill')
  assert.match(wb, /form\.subscribe\(\(\)\s*=>\s*setPillOn\(readSwitch\(ctx,\s*'selectionPill',\s*true\)\)\)/,
    '工作台设置页的划词开关必须订阅配置变化，防止与宿主设置页分叉')
  assert.match(wb, /const syncSidebar = \(\) => \{[\s\S]*readSwitch\(ctx,\s*'sidebarEntry',\s*true\)[\s\S]*sidebar\.panellist/,
    '侧栏图标必须由 syncSidebar 按 sidebarEntry 决定注册与注销，不能退回无条件注册')
  assert.match(wb, /form\.subscribe\(syncSidebar\)/, '侧栏开关必须订阅配置变化以实现热切换')
})
