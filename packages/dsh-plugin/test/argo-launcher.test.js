import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

const require = createRequire(import.meta.url)
const PKG_ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const REPO_ROOT = dirname(dirname(PKG_ROOT))
const LAUNCHER_PATH = join(REPO_ROOT, 'bin', 'argo.js')

test('bin/argo.js exports pure runtime resolver without side effects on require', () => {
  const launcher = require(LAUNCHER_PATH)
  assert.equal(typeof launcher.resolveRuntime, 'function')
  assert.equal(typeof launcher.exitCodeOf, 'function')
  assert.equal(typeof launcher.formatMissingRuntimeHelp, 'function')
})

test('resolveRuntime: ARGO_PYTHON / PYTHON env override wins with zero probes', () => {
  const { resolveRuntime } = require(LAUNCHER_PATH)
  let probes = 0
  const res = resolveRuntime({
    env: { ARGO_PYTHON: '/custom/python3.12' },
    existsSync: () => true,
    probe: () => { probes += 1; return { ok: true } },
  })
  assert.equal(res.command, '/custom/python3.12')
  assert.deepEqual(res.prefixArgs, [])
  assert.equal(res.source, 'env')
  assert.equal(probes, 0)
})

test('resolveRuntime: prefers local .venv over system PATH (POSIX and win32)', () => {
  const { resolveRuntime } = require(LAUNCHER_PATH)
  let probes = 0
  const posixPython = join('/repo', '.venv', 'bin', 'python')
  const posix = resolveRuntime({
    env: {},
    platform: 'darwin',
    repoRoot: '/repo',
    existsSync: (p) => p === posixPython,
    probe: () => { probes += 1; return { ok: true } },
  })
  assert.equal(posix.command, posixPython)
  assert.equal(posix.source, 'venv')
  assert.equal(probes, 0)

  const win = resolveRuntime({
    env: {},
    platform: 'win32',
    repoRoot: 'C:\\argo',
    existsSync: (p) => p.endsWith('Scripts\\python.exe') || p.endsWith('Scripts/python.exe'),
    probe: () => { probes += 1; return { ok: true } },
  })
  assert.equal(win.source, 'venv')
  assert.match(win.command, /python\.exe$/)
  assert.equal(probes, 0)
})

test('resolveRuntime: skips Windows Store stub / old Python and selects working py -3', () => {
  const { resolveRuntime } = require(LAUNCHER_PATH)
  const tried = []
  const res = resolveRuntime({
    env: {},
    platform: 'win32',
    repoRoot: 'C:\\argo',
    existsSync: () => false,
    probe: (cmd, args) => {
      tried.push([cmd, ...args.slice(0, 1)])
      if (cmd === 'python') return { ok: false, status: 9009 } // Windows Store stub
      if (cmd === 'py' && args[0] === '-3') return { ok: true, status: 0 }
      return { ok: false, status: 1 }
    },
  })
  assert.equal(res.command, 'py')
  assert.deepEqual(res.prefixArgs, ['-3'])
  assert.equal(res.source, 'path')
  assert.ok(tried.length >= 2)
})

test('resolveRuntime: falls back to uv run --with pyyaml when Python lacks PyYAML or is missing', () => {
  const { resolveRuntime } = require(LAUNCHER_PATH)
  const res = resolveRuntime({
    env: {},
    platform: 'darwin',
    repoRoot: '/repo',
    existsSync: () => false,
    probe: (cmd) => {
      if (cmd === 'python3') return { ok: false, status: 4 } // Python >=3.9 但缺 PyYAML
      if (cmd === 'python') return { ok: false, error: { code: 'ENOENT' } }
      if (cmd === 'uv') return { ok: true, status: 0 }
      return { ok: false }
    },
  })
  assert.equal(res.command, 'uv')
  assert.deepEqual(res.prefixArgs, ['run', '--no-project', '--with', 'pyyaml>=6.0', '--python', '>=3.9', 'python'])
  assert.equal(res.source, 'uv')
})

test('resolveRuntime: returns structured missing_yaml / missing_python diagnostics when uv is absent', () => {
  const { resolveRuntime, formatMissingRuntimeHelp } = require(LAUNCHER_PATH)
  const noYaml = resolveRuntime({
    env: {},
    platform: 'darwin',
    repoRoot: '/repo',
    existsSync: () => false,
    probe: (cmd) => {
      if (cmd === 'python3') return { ok: false, status: 4 }
      return { ok: false, error: { code: 'ENOENT' } }
    },
  })
  assert.equal(noYaml.ok, false)
  assert.equal(noYaml.reason, 'missing_yaml')
  assert.equal(noYaml.detectedPython, 'python3')
  const helpYaml = formatMissingRuntimeHelp(noYaml, 'darwin')
  assert.match(helpYaml, /pyyaml/i)
  assert.match(helpYaml, /uv/)

  const noPy = resolveRuntime({
    env: {},
    platform: 'win32',
    repoRoot: 'C:\\argo',
    existsSync: () => false,
    probe: () => ({ ok: false, error: { code: 'ENOENT' } }),
  })
  assert.equal(noPy.ok, false)
  assert.equal(noPy.reason, 'missing_python')
  const helpWin = formatMissingRuntimeHelp(noPy, 'win32')
  assert.match(helpWin, /Python 3\.9\+/)
  assert.match(helpWin, /uv/)
})

test('dsh-plugin wires zero-build checkJs tsconfig into npm run typecheck', () => {
  const pkg = require(join(PKG_ROOT, 'package.json'))
  const tsconfig = require(join(PKG_ROOT, 'tsconfig.json'))
  assert.equal(tsconfig.compilerOptions.allowJs, true)
  assert.equal(tsconfig.compilerOptions.checkJs, true)
  assert.equal(tsconfig.compilerOptions.noEmit, true)
  assert.match(pkg.scripts.typecheck, /tsc\s+-p\s+tsconfig\.json\s+--noEmit/)
})

test('resolveRuntime: scores candidates and picks Python 3.12 fast over system Python 3.9 core', () => {
  const { resolveRuntime } = require(LAUNCHER_PATH)
  const probed = []
  const res = resolveRuntime({
    env: {},
    platform: 'darwin',
    repoRoot: '/repo',
    existsSync: () => false,
    probe: (cmd) => {
      probed.push(cmd)
      if (cmd === 'python3.12') {
        return {
          ok: true,
          status: 0,
          stdout: JSON.stringify({ v: [3, 12], fast: ['curl_cffi', 'rapidfuzz'], exe: '/opt/homebrew/bin/python3.12' }),
        }
      }
      if (cmd === 'python3') {
        return {
          ok: true,
          status: 0,
          stdout: JSON.stringify({ v: [3, 9], fast: [], exe: '/usr/bin/python3' }),
        }
      }
      return { ok: false, error: { code: 'ENOENT' } }
    },
  })
  assert.equal(res.ok, true)
  assert.equal(res.command, '/opt/homebrew/bin/python3.12')
  assert.equal(res.pyVersion, '3.12')
  assert.equal(res.tier, 'fast')
  assert.deepEqual(res.fastPackages, ['curl_cffi', 'rapidfuzz'])
  assert.equal(res.score, 65)
  // 命中满血档后早停，不再探测后续低版本 python3 / python
  assert.equal(probed.includes('python3'), false)
})

test('resolveRuntime: discovers known Homebrew prefix when PATH lacks high-version Python', () => {
  const { resolveRuntime } = require(LAUNCHER_PATH)
  const brewPy = join('/opt/homebrew/bin', 'python3.13')
  const res = resolveRuntime({
    env: { HOME: '/Users/tester' },
    platform: 'darwin',
    repoRoot: '/repo',
    existsSync: (p) => p === brewPy,
    probe: (cmd) => {
      if (cmd === brewPy) {
        return { ok: true, status: 0, stdout: JSON.stringify({ v: [3, 13], fast: ['curl_cffi'], exe: brewPy }) }
      }
      if (cmd === 'python3') {
        return { ok: true, status: 0, stdout: JSON.stringify({ v: [3, 9], fast: [], exe: '/usr/bin/python3' }) }
      }
      return { ok: false, error: { code: 'ENOENT' } }
    },
  })
  assert.equal(res.ok, true)
  assert.equal(res.command, brewPy)
  assert.equal(res.pyVersion, '3.13')
  assert.equal(res.tier, 'fast')
})

test('resolveRuntime: uses persistent cache with zero probes and invalidates on version/mtime/TTL change', () => {
  const { resolveRuntime } = require(LAUNCHER_PATH)
  const files = new Map()
  let mtimeMs = 1000
  let probes = 0
  const cachePath = '/cache/.argo_js_runtime.json'

  const makeOpts = (overrides = {}) => ({
    env: {},
    platform: 'linux',
    repoRoot: '/repo',
    pkgVersion: '2.23.0',
    cachePath,
    now: 50000,
    existsSync: (p) => p === '/usr/bin/python3.12' || files.has(p),
    statSync: () => ({ mtimeMs }),
    readFileSync: (p) => files.get(p),
    writeFileSync: (p, data) => files.set(p, data),
    mkdirSync: () => {},
    renameSync: (from, to) => { files.set(to, files.get(from)); files.delete(from) },
    probe: (cmd) => {
      probes += 1
      if (cmd === 'python3.12') {
        return { ok: true, status: 0, stdout: JSON.stringify({ v: [3, 12], fast: ['curl_cffi', 'rapidfuzz'], exe: '/usr/bin/python3.12' }) }
      }
      return { ok: false, error: { code: 'ENOENT' } }
    },
    ...overrides,
  })

  // 首次：探测并写缓存
  const first = resolveRuntime(makeOpts())
  assert.equal(first.ok, true)
  assert.equal(first.cacheHit, false)
  assert.ok(probes >= 1)
  const probesAfterFirst = probes

  // 二次：命中缓存，零子进程探测
  const second = resolveRuntime(makeOpts())
  assert.equal(second.ok, true)
  assert.equal(second.source, 'cache')
  assert.equal(second.cacheHit, true)
  assert.equal(second.command, '/usr/bin/python3.12')
  assert.equal(probes, probesAfterFirst)

  // 解释器 mtime 变更：缓存失效并重新探测
  mtimeMs = 2000
  const afterMtime = resolveRuntime(makeOpts())
  assert.equal(afterMtime.cacheHit, false)
  assert.ok(probes > probesAfterFirst)
  const probesAfterMtime = probes

  // 包版本升级：缓存失效
  const afterUpgrade = resolveRuntime(makeOpts({ pkgVersion: '2.24.0' }))
  assert.equal(afterUpgrade.cacheHit, false)
  assert.ok(probes > probesAfterMtime)
})

test('resolveRuntime: shared runtime cache skips probes until 24h TTL', () => {
  const { resolveRuntime } = require(LAUNCHER_PATH)
  const files = new Map()
  const sharedPath = join('/cache', '.argo_runtime.json')
  const exe = '/usr/bin/python3.12'
  const savedAt = 50_000
  files.set(sharedPath, JSON.stringify({
    schemaVersion: 1,
    exe,
    prefixArgs: [],
    version: [3, 12],
    fast: ['curl_cffi', 'rapidfuzz'],
    score: 65,
    source: 'py',
    writer: 'py',
    savedAt,
    mtimeMs: 1000,
    pkgVersion: '',
  }))
  let probes = 0
  const base = {
    env: { ARGO_STATE_DIR: '/cache' },
    platform: 'linux',
    repoRoot: '/repo',
    pkgVersion: '2.25.0',
    cachePath: '/cache/.argo_js_runtime.json',
    now: savedAt + 1000,
    existsSync: (p) => p === exe || files.has(p),
    statSync: () => ({ mtimeMs: 1000 }),
    readFileSync: (p) => files.get(p),
    writeFileSync: () => {},
    mkdirSync: () => {},
    renameSync: () => {},
    probe: () => { probes += 1; return { ok: false, error: { code: 'ENOENT' } } },
  }
  const hit = resolveRuntime(base)
  assert.equal(hit.ok, true)
  assert.equal(hit.cacheHit, true)
  assert.equal(hit.command, exe)
  assert.equal(probes, 0)

  const stale = resolveRuntime({ ...base, now: savedAt + (24 * 60 * 60 * 1000) + 1 })
  assert.notEqual(stale.command, exe)
  assert.ok(probes >= 1)
})

test('resolveRuntime: discovers bundled platform uv and respects ARGO_PROFILE=fast', () => {
  const { resolveRuntime, UV_FAST_PREFIX_ARGS } = require(LAUNCHER_PATH)
  const bundledUv = join('/repo', 'node_modules', '@taxueseek', 'uv-darwin-arm64', 'bin', 'uv')
  const res = resolveRuntime({
    env: { ARGO_PROFILE: 'fast' },
    platform: 'darwin',
    arch: 'arm64',
    repoRoot: '/repo',
    existsSync: (p) => p === bundledUv,
    probe: (cmd) => {
      if (cmd === bundledUv) return { ok: true, status: 0 }
      return { ok: false, error: { code: 'ENOENT' } }
    },
  })
  assert.equal(res.ok, true)
  assert.equal(res.command, bundledUv)
  assert.equal(res.source, 'uv-bundled')
  assert.equal(res.tier, 'fast')
  assert.deepEqual(res.prefixArgs, UV_FAST_PREFIX_ARGS)
})

test('ensureManagedUvVenv: falls back from preferred 3.14 fast to 3.12 fast, and to core when offline', () => {
  const { ensureManagedUvVenv } = require(LAUNCHER_PATH)

  // 场景 1：3.14 暂缺 fast 轮子 → 自动回落 3.12 fast 成功
  let currentPy = null
  const r1 = ensureManagedUvVenv('uv', {
    env: { ARGO_STATE_DIR: '/tmp/argo-test-managed-venv-1', ARGO_PROFILE: 'fast' },
    platform: 'darwin',
    preferredPython: '3.14',
    existsSync: (p) => Boolean(currentPy) && p.endsWith(join('uv-venv', 'bin', 'python')),
    mkdirSync: () => {},
    rmSync: () => { currentPy = null },
    runSync: (_cmd, args) => {
      if (args[0] === 'venv') {
        currentPy = args[3]
        return { status: 0 }
      }
      if (args.includes('pyyaml>=6.0')) return { status: 0 }
      if (args.includes('curl_cffi>=0.7.0')) {
        return { status: currentPy === '3.12' ? 0 : 1 }
      }
      return { status: 1 }
    },
  })
  assert.ok(r1)
  assert.equal(r1.pyVersion, '3.12')
  assert.equal(r1.tier, 'fast')
  assert.equal(r1.created, true)

  // 场景 2：所有版本 fast 均离线失败 → 回落 core 档
  currentPy = null
  const r2 = ensureManagedUvVenv('uv', {
    env: { ARGO_STATE_DIR: '/tmp/argo-test-managed-venv-2', ARGO_PROFILE: 'fast' },
    platform: 'darwin',
    preferredPython: '3.14',
    existsSync: (p) => Boolean(currentPy) && p.endsWith(join('uv-venv', 'bin', 'python')),
    mkdirSync: () => {},
    rmSync: () => { currentPy = null },
    runSync: (_cmd, args) => {
      if (args[0] === 'venv') {
        currentPy = args[3]
        return { status: 0 }
      }
      if (args.includes('pyyaml>=6.0')) return { status: 0 }
      if (args.includes('curl_cffi>=0.7.0')) return { status: 1 }
      return { status: 1 }
    },
  })
  assert.ok(r2)
  assert.equal(r2.tier, 'core')
  assert.equal(r2.created, true)
  assert.equal(r2.command, join('/tmp/argo-test-managed-venv-2', 'uv-venv', 'bin', 'python'))
})

test('ensureManagedUvVenv: injected mkdir failure stops before cleanup or subprocesses', (t) => {
  const { ensureManagedUvVenv } = require(LAUNCHER_PATH)
  t.mock.method(require('node:fs'), 'mkdirSync', () => {
    assert.fail('bootstrap must use the injected filesystem')
  })
  const stateDir = join('/tmp', 'argo-test-managed-readonly')
  const directories = []
  let removals = 0
  let runs = 0
  const result = ensureManagedUvVenv('uv', {
    env: { ARGO_STATE_DIR: stateDir },
    existsSync: () => false,
    preferredPython: '3.14',
    mkdirSync: (p, options) => {
      directories.push([p, options])
      throw Object.assign(new Error('read-only test filesystem'), { code: 'EACCES' })
    },
    rmSync: () => { removals += 1 },
    runSync: () => { runs += 1; return { status: 1 } },
  })
  assert.equal(result, null)
  assert.deepEqual(directories, [[stateDir, { recursive: true }]])
  assert.equal(removals, 0)
  assert.equal(runs, 0)
})

test('upgradeToManagedIfBetter: upgrades bare system Python to managed fast uv-venv and cools down on offline failure', () => {
  const { upgradeToManagedIfBetter } = require(LAUNCHER_PATH)
  const bareSystem = {
    ok: true,
    command: '/usr/bin/python3',
    prefixArgs: [],
    source: 'path',
    pyVersion: '3.9',
    tier: 'core',
    fastPackages: [],
    score: 5,
  }

  // 场景 1：自带 uv 可建出 fast 档 → 优先切到自带 uv-venv
  const upgraded = upgradeToManagedIfBetter(bareSystem, {
    env: { ARGO_STATE_DIR: '/tmp/argo-upgrade-1' },
    platform: 'darwin',
    arch: 'arm64',
    existsSync: () => false,
    probe: (cmd) => (cmd === 'uv' ? { ok: true, status: 0 } : { ok: false }),
    ensureManagedUvVenv: () => ({ command: '/tmp/argo-upgrade-1/uv-venv/bin/python', pyVersion: '3.14', tier: 'fast', created: true }),
  })
  assert.equal(upgraded.source, 'uv-venv')
  assert.equal(upgraded.tier, 'fast')
  assert.equal(upgraded.pyVersion, '3.14')

  // 场景 2：离线导致升级失败 → 写冷却标记并无缝回落系统 3.9 兼容版本，二次调用零重试
  const files = new Map()
  let ensureCalls = 0
  const fallbackOpts = {
    env: { ARGO_STATE_DIR: '/tmp/argo-upgrade-2' },
    platform: 'darwin',
    arch: 'arm64',
    now: 100000,
    existsSync: (p) => files.has(p),
    readFileSync: (p) => files.get(p),
    writeFileSync: (p, data) => files.set(p, data),
    mkdirSync: () => {},
    probe: (cmd) => (cmd === 'uv' ? { ok: true, status: 0 } : { ok: false }),
    ensureManagedUvVenv: () => { ensureCalls += 1; return null },
  }
  const firstFallback = upgradeToManagedIfBetter(bareSystem, fallbackOpts)
  assert.equal(firstFallback.command, '/usr/bin/python3')
  assert.equal(firstFallback.tier, 'core')
  assert.equal(ensureCalls, 1)

  const secondFallback = upgradeToManagedIfBetter(bareSystem, { ...fallbackOpts, now: 100500 })
  assert.equal(secondFallback.command, '/usr/bin/python3')
  assert.equal(ensureCalls, 1) // 冷却期内不再重复尝试
})
