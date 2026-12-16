#!/usr/bin/env node
const { spawn, spawnSync } = require('child_process');
const path = require('path');
const fs = require('fs');
const os = require('os');
const REPO_ROOT = path.join(__dirname, '..');
const CACHE_SCHEMA_VERSION = 2;
const CACHE_TTL_MS = 24 * 60 * 60 * 1000;
const BOOTSTRAP_COOLDOWN_MS = 24 * 60 * 60 * 1000;
const OPTIMAL_SCORE = 65;
function getPreferredPythonVersion(repoRoot = REPO_ROOT, readFileSync = fs.readFileSync) {
  try {
    const raw = readFileSync(path.join(repoRoot, '.python-version'), 'utf8').trim(); const m = raw.match(/^(\d+\.\d+)/); if (m) return m[1];
  } catch (_) {
  }
  return '3.12';
}
const PY_PROBE_CODE =
  'import sys, json, importlib.util as u\n' +
  'if sys.version_info < (3, 9): raise SystemExit(3)\n' +
  'try:\n' +
  '    import yaml\n' +
  'except Exception:\n' +
  '    raise SystemExit(4)\n' +
  'fast = [m for m in ("curl_cffi", "rapidfuzz", "selectolax", "trafilatura") if u.find_spec(m) is not None]\n' +
  'print(json.dumps({"v": [sys.version_info[0], sys.version_info[1]], "fast": fast, "exe": sys.executable}))\n';
const UV_PREFIX_ARGS = ['run', '--no-project', '--with', 'pyyaml>=6.0', '--python', '>=3.9', 'python'];
const UV_FAST_PREFIX_ARGS = ['run', '--no-project', '--with', 'pyyaml>=6.0', '--with', 'curl_cffi>=0.7.0', '--with', 'rapidfuzz>=3.0.0', '--with', 'selectolax>=0.3.20', '--with', 'numpy; sys_platform == "darwin"', '--with', 'trafilatura; python_version >= "3.10"', '--python', '>=3.11', 'python',];
function getPackageVersion(repoRoot = REPO_ROOT, readFileSync = fs.readFileSync) {
  try {
    const pkg = JSON.parse(readFileSync(path.join(repoRoot, 'package.json'), 'utf8')); return pkg.version || 'unknown';
  } catch (_) { return 'unknown'; }
}
function getDefaultCacheRoot(env = process.env, platform = process.platform) {
  if (env.ARGO_STATE_DIR && env.ARGO_STATE_DIR.trim()) { return env.ARGO_STATE_DIR.trim(); }
  if (platform === 'win32') { const base = env.LOCALAPPDATA || os.homedir(); return path.join(base, 'unified-search'); }
  const xdg = (env.XDG_CACHE_HOME || '').trim(); if (xdg) return path.join(xdg, 'unified-search'); return path.join(os.homedir(), '.cache', 'unified-search');
}
function getRuntimeCachePath(env = process.env, platform = process.platform) { return path.join(getDefaultCacheRoot(env, platform), '.argo_js_runtime.json'); }
function getSharedRuntimeCachePath(env = process.env, platform = process.platform) { return path.join(getDefaultCacheRoot(env, platform), '.argo_runtime.json'); }
function getManagedVenvPythonPath(env = process.env, platform = process.platform) {
  const root = path.join(getDefaultCacheRoot(env, platform), 'uv-venv'); return platform === 'win32'
    ? path.join(root, 'Scripts', 'python.exe')
    : path.join(root, 'bin', 'python');
}
function getKnownPrefixes(platform = process.platform, env = process.env) { if (platform === 'win32') return []; const home = env.HOME || os.homedir(); return ['/opt/homebrew/bin', '/usr/local/bin', '/opt/local/bin', path.join(home, '.local', 'bin'),]; }
function exitCodeOf(code, signal) {
  if (code !== null && code !== undefined) return code;
  const num = (os.constants.signals || {})[signal];
  return typeof num === 'number' ? 128 + num : 128;
}
function defaultProbe(cmd, args, env) {
  try {
    const res = spawnSync(cmd, args, {env, stdio: ['ignore', 'pipe', 'ignore'], encoding: 'utf8', timeout: 4000, windowsHide: true,});
    if (res.error) return { ok: false, error: res.error };
    return { ok: res.status === 0, status: res.status, stdout: res.stdout || '' };
  } catch (error) {
    return { ok: false, error };
  }
}
function parseProbePayload(stdout) {
  if (!stdout || typeof stdout !== 'string') return null; const lines = stdout.trim().split(/\r?\n/);
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    const line = lines[i].trim();
    if (!line.startsWith('{')) continue;
    try {
      const parsed = JSON.parse(line);
      if (parsed && Array.isArray(parsed.v) && parsed.v.length >= 2) {
        return {v: [Number(parsed.v[0]) || 0, Number(parsed.v[1]) || 0], fast: Array.isArray(parsed.fast) ? parsed.fast : [], exe: typeof parsed.exe === 'string' ? parsed.exe : '',};
      }
    } catch (_) {
    }
  }
  return null;
}
function scorePythonProbe(info, extraBonus = 0) {
  if (!info || !Array.isArray(info.v)) return 10 + extraBonus; const [maj, min] = info.v; let score = 5; if (maj > 3 || (maj === 3 && min >= 12)) score = 30;
  else if (maj === 3 && min === 11) score = 25;
  else if (maj === 3 && min === 10) score = 15;
  const fast = Array.isArray(info.fast) ? info.fast : []; if (fast.includes('curl_cffi')) score += 20; if (fast.includes('rapidfuzz')) score += 15; if (fast.includes('selectolax')) score += 10; return score + extraBonus;
}
function tierOfProbe(info) { const fast = info && Array.isArray(info.fast) ? info.fast : []; return fast.length > 0 ? 'fast' : 'core'; }
function readValidCache(options) {
  const {env, platform, pkgVersion, cachePath, existsSync, statSync, readFileSync, now,} = options;
  if (env.ARGO_NO_RUNTIME_CACHE === '1' || !cachePath) return null; if (!existsSync(cachePath)) return null;
  try {
    const raw = JSON.parse(readFileSync(cachePath, 'utf8')); if (!raw || raw.schemaVersion !== CACHE_SCHEMA_VERSION) return null; if (raw.pkgVersion !== pkgVersion || raw.platform !== platform) return null;
    if (typeof raw.command !== 'string' || !raw.command) return null; if (now - (raw.savedAt || 0) > CACHE_TTL_MS) return null;
    if (path.isAbsolute(raw.command)) {
      if (!existsSync(raw.command)) return null;
      if (typeof raw.mtimeMs === 'number') { const st = statSync(raw.command); if (!st || st.mtimeMs !== raw.mtimeMs) return null; }
    }
    return {
      ok: true,
      command: raw.command,
      prefixArgs: Array.isArray(raw.prefixArgs) ? raw.prefixArgs : [],
      source: 'cache',
      cachedSource: raw.source || 'path',
      pyVersion: raw.pyVersion || null,
      tier: raw.tier || 'core',
      fastPackages: Array.isArray(raw.fastPackages) ? raw.fastPackages : [],
      score: typeof raw.score === 'number' ? raw.score : 10,
      cacheHit: true,
    };
  } catch (_) { return null; }
}
function readSharedCache(options) {
  const { env, platform, pkgVersion, existsSync, statSync, readFileSync, now, } = options;
  if (env.ARGO_NO_RUNTIME_CACHE === '1') return null;
  const sharedPath = getSharedRuntimeCachePath(env, platform);
  if (!existsSync(sharedPath)) return null;
  try {
    const raw = JSON.parse(readFileSync(sharedPath, 'utf8'));
    if (!raw || raw.schemaVersion !== 1) return null;
    // 与 JS 自身缓存同一 24h。无 savedAt 或过期则重新探测，避免慢解释器被永久钉死。
    if (typeof now !== 'number' || typeof raw.savedAt !== 'number' || (now - raw.savedAt) > CACHE_TTL_MS) return null;
    // pkgVersion 为空=Python 写方记录，放行版本门禁（结构版本与 TTL 已把关）。
    if (raw.pkgVersion && raw.pkgVersion !== pkgVersion) return null;
    if (raw.platform && raw.platform !== platform) return null;
    const cmd = typeof raw.exe === 'string' ? raw.exe : '';
    const prefixArgs = Array.isArray(raw.prefixArgs) ? raw.prefixArgs : [];
    if (!cmd && prefixArgs.length === 0) return null;
    if (path.isAbsolute(cmd)) {
      if (!existsSync(cmd)) return null;
      if (typeof raw.mtimeMs === 'number' && statSync) {
        const st = statSync(cmd);
        if (!st || st.mtimeMs !== raw.mtimeMs) return null;
      }
    }
    return {
      ok: true,
      command: cmd,
      prefixArgs,
      source: 'cache',
      cachedSource: raw.source || 'path',
      pyVersion: Array.isArray(raw.version) && raw.version.length >= 2 ? `${raw.version[0]}.${raw.version[1]}` : null,
      tier: Array.isArray(raw.fast) && raw.fast.length > 0 ? 'fast' : 'core',
      fastPackages: Array.isArray(raw.fast) ? raw.fast : [],
      score: typeof raw.score === 'number' ? raw.score : 10,
      cacheHit: true,
    };
  } catch (_) { return null; }
}
function writeSharedCache(record, options) {
  const { env, platform, statSync, writeFileSync, mkdirSync, renameSync, now, } = options;
  if (env.ARGO_NO_RUNTIME_CACHE === '1') return;
  try {
    const sharedPath = getSharedRuntimeCachePath(env, platform);
    const isAbs = path.isAbsolute(record.command || '');
    const payload = {
      schemaVersion: 1,
      exe: isAbs ? record.command : '',
      prefixArgs: isAbs ? [] : (Array.isArray(record.prefixArgs) ? record.prefixArgs : []),
      version: record.pyVersion ? record.pyVersion.split('.').map((n) => Number(n) || 0) : [],
      fast: Array.isArray(record.fastPackages) ? record.fastPackages : [],
      score: typeof record.score === 'number' ? record.score : 10,
      source: record.source || 'path',
      writer: 'js',
      platform,
      savedAt: now,
      mtimeMs: 0,
      pkgVersion: record.pkgVersion || '',
    };
    if (isAbs && statSync) {
      try {
        const st = statSync(record.command);
        if (st && typeof st.mtimeMs === 'number') payload.mtimeMs = st.mtimeMs;
      } catch (_) {
      }
    }
    const dir = path.dirname(sharedPath);
    if (mkdirSync) mkdirSync(dir, { recursive: true });
    const tmp = `${sharedPath}.tmp.${process.pid}`;
    writeFileSync(tmp, JSON.stringify(payload), 'utf8');
    if (renameSync) renameSync(tmp, sharedPath);
  } catch (_) {
  }
}
function writeRuntimeCache(cachePath, record, options) {
  const { env, statSync, writeFileSync, mkdirSync, renameSync } = options;
  if (env.ARGO_NO_RUNTIME_CACHE === '1' || !cachePath) return;
  try {
    const payload = { ...record, schemaVersion: CACHE_SCHEMA_VERSION, savedAt: options.now };
    if (path.isAbsolute(record.command) && statSync) {
      try {
        const st = statSync(record.command); if (st && typeof st.mtimeMs === 'number') payload.mtimeMs = st.mtimeMs;
      } catch (_) {
      }
    }
    const dir = path.dirname(cachePath);
    if (mkdirSync) mkdirSync(dir, { recursive: true });
    const tmp = `${cachePath}.tmp.${process.pid}`;
    writeFileSync(tmp, JSON.stringify(payload), 'utf8'); if (renameSync) renameSync(tmp, cachePath);
  } catch (_) {
  }
}
function findUvCommand(options) {
  const { env, platform, arch, repoRoot, existsSync, probe } = options;
  const exeName = platform === 'win32' ? 'uv.exe' : 'uv';
  const bundledPkg = path.join(repoRoot, 'node_modules', '@taxueseek', `uv-${platform}-${arch}`, 'bin', exeName);
  if (existsSync(bundledPkg)) {
    const r = probe(bundledPkg, ['--version']);
    if (r && r.ok) return { command: bundledPkg, source: 'uv-bundled' };
  }
  const cachedUv = path.join(getDefaultCacheRoot(env, platform), 'bin', exeName);
  if (existsSync(cachedUv)) {
    const r = probe(cachedUv, ['--version']);
    if (r && r.ok) return { command: cachedUv, source: 'uv-cached' };
  }
  const pathUv = probe('uv', ['--version']);
  if (pathUv && pathUv.ok) return { command: 'uv', source: 'uv' };
  if (platform !== 'win32') {
    const home = env.HOME || os.homedir(); const uvPrefixes = [path.join(home, '.local', 'bin', 'uv'), path.join(home, '.cargo', 'bin', 'uv'), '/opt/homebrew/bin/uv', '/usr/local/bin/uv',];
    for (const p of uvPrefixes) {
      if (!existsSync(p)) continue; const r = probe(p, ['--version']);
      if (r && r.ok) return { command: p, source: 'uv' };
    }
  }
  return null;
}
function ensureManagedUvVenv(uvCmd, options = {}) {
  const env = options.env || process.env; const platform = options.platform || process.platform; const repoRoot = options.repoRoot || REPO_ROOT; const existsSync = options.existsSync || fs.existsSync;
  const readFileSync = options.readFileSync || fs.readFileSync;
  const mkdirSync = options.mkdirSync || fs.mkdirSync;
  const rmSync = options.rmSync || ((p) => fs.rmSync(p, { recursive: true, force: true }));
  const runSync = options.runSync || ((cmd, args, timeout) => spawnSync(cmd, args, {env, stdio: ['ignore', 'ignore', 'pipe'], encoding: 'utf8', timeout, windowsHide: true,}));
  if (env.ARGO_NO_MANAGED_VENV === '1') return null; const venvDir = path.join(getDefaultCacheRoot(env, platform), 'uv-venv'); const venvPy = getManagedVenvPythonPath(env, platform);
  if (existsSync(venvPy)) {
    return { command: venvPy, tier: 'fast', created: false };
  }
  const profile = (env.ARGO_PROFILE || 'fast').toLowerCase(); const venvTimeout = Number(env.ARGO_UV_BOOTSTRAP_TIMEOUT_MS) || 45000; const fastTimeout = Number(env.ARGO_UV_FAST_TIMEOUT_MS) || 25000;
  try {mkdirSync(path.dirname(venvDir), {recursive: true});} catch (_) {return null;}
  const preferred = options.preferredPython || getPreferredPythonVersion(repoRoot, readFileSync); const pyChain = [];
  for (const v of [preferred, '3.12', '>=3.9']) { if (v && !pyChain.includes(v)) pyChain.push(v); }
  const tryCreateVenv = (pySpec) => {
    try { rmSync(venvDir); } catch (_) {  }
    const mk = runSync(uvCmd, ['venv', venvDir, '--python', pySpec, '--quiet'], venvTimeout); if (!mk || mk.status !== 0 || !existsSync(venvPy)) return false;
    const coreInstall = runSync(uvCmd, ['pip', 'install', '--python', venvPy, '--quiet', 'pyyaml>=6.0'], venvTimeout,); return Boolean(coreInstall && coreInstall.status === 0);
  };
  if (profile !== 'core') {
    let lastCoreOkVer = null;
    for (const pySpec of pyChain) {
      if (!tryCreateVenv(pySpec)) continue; lastCoreOkVer = pySpec; const fastInstall = runSync(uvCmd, ['pip', 'install', '--python', venvPy, '--quiet', 'curl_cffi>=0.7.0', 'rapidfuzz>=3.0.0', 'selectolax>=0.3.20', 'numpy; sys_platform == "darwin"', 'trafilatura; python_version >= "3.10"'], fastTimeout,);
      if (fastInstall && fastInstall.status === 0) {
        return { command: venvPy, pyVersion: pySpec, tier: 'fast', created: true };
      }
      if (pySpec === '>=3.9') {
        return { command: venvPy, pyVersion: pySpec, tier: 'core', created: true };
      }
    }
    if (lastCoreOkVer && existsSync(venvPy)) {
      return { command: venvPy, pyVersion: lastCoreOkVer, tier: 'core', created: true };
    }
    return null;
  }
  for (const pySpec of pyChain) {
    if (tryCreateVenv(pySpec)) {
      return { command: venvPy, pyVersion: pySpec, tier: 'core', created: true };
    }
  }
  return null;
}
function getBootstrapCooldownPath(env = process.env, platform = process.platform) { return path.join(getDefaultCacheRoot(env, platform), '.argo_uv_bootstrap_failed'); }
function isInBootstrapCooldown(options) {
  const { env, platform, existsSync, readFileSync, now } = options;
  const cooldownPath = getBootstrapCooldownPath(env, platform); if (!existsSync(cooldownPath)) return false;
  try {
    const ts = Number(readFileSync(cooldownPath, 'utf8').trim()); return Number.isFinite(ts) && (now - ts) < BOOTSTRAP_COOLDOWN_MS;
  } catch (_) { return false; }
}
function markBootstrapFailed(options) {
  const { env, platform, writeFileSync, mkdirSync, now } = options;
  try {
    const p = getBootstrapCooldownPath(env, platform);
    mkdirSync(path.dirname(p), { recursive: true });
    writeFileSync(p, String(now), 'utf8');
  } catch (_) {
  }
}
function upgradeToManagedIfBetter(runtime, options = {}) {
  const env = options.env || process.env; const platform = options.platform || process.platform; const arch = options.arch || process.arch; const repoRoot = options.repoRoot || REPO_ROOT;
  const existsSync = options.existsSync || fs.existsSync; const readFileSync = options.readFileSync || fs.readFileSync; const writeFileSync = options.writeFileSync || fs.writeFileSync;
  const mkdirSync = options.mkdirSync || fs.mkdirSync; const now = typeof options.now === 'number' ? options.now : Date.now(); const probe = options.probe || ((cmd, args) => defaultProbe(cmd, args, env));
  const ensureFn = options.ensureManagedUvVenv || ensureManagedUvVenv; if (!runtime || !runtime.ok) return runtime; if (env.ARGO_NO_MANAGED_VENV === '1') return runtime;
  if (runtime.source === 'env' || runtime.source === 'venv' || runtime.source === 'uv-venv') { return runtime; }
  if (runtime.tier === 'fast' && !(runtime.source && runtime.source.startsWith('uv'))) { return runtime; }
  if (isInBootstrapCooldown({ env, platform, existsSync, readFileSync, now })) { return runtime; }
  let uvCmd = null;
  if (runtime.source && runtime.source.startsWith('uv')) {
    uvCmd = runtime.command;
  } else {
    const found = findUvCommand({ env, platform, arch, repoRoot, existsSync, probe });
    if (found) uvCmd = found.command;
  }
  if (!uvCmd) return runtime; const managed = ensureFn(uvCmd, options);
  if (managed && (runtime.source.startsWith('uv') || managed.tier === 'fast')) {
    return {
      ok: true,
      command: managed.command,
      prefixArgs: [],
      source: 'uv-venv',
      pyVersion: managed.pyVersion || null,
      tier: managed.tier,
      fastPackages: managed.tier === 'fast' ? ['curl_cffi', 'rapidfuzz', 'selectolax', 'trafilatura'] : [],
      score: managed.tier === 'fast' ? 95 : 25,
      cacheHit: false,
    };
  }
  markBootstrapFailed({ env, platform, writeFileSync, mkdirSync, now });
  return runtime;
}
function resolveRuntime(options = {}) {
  const env = options.env || process.env; const platform = options.platform || process.platform; const arch = options.arch || process.arch; const repoRoot = options.repoRoot || REPO_ROOT;
  const existsSync = options.existsSync || fs.existsSync; const statSync = options.statSync || fs.statSync; const readFileSync = options.readFileSync || fs.readFileSync;
  const writeFileSync = options.writeFileSync || fs.writeFileSync; const mkdirSync = options.mkdirSync || fs.mkdirSync; const renameSync = options.renameSync || fs.renameSync;
  const now = typeof options.now === 'number' ? options.now : Date.now(); const probe = options.probe || ((cmd, args) => defaultProbe(cmd, args, env));
  const useCache = options.useCache !== undefined ? options.useCache : !options.probe; const pkgVersion = options.pkgVersion || getPackageVersion(repoRoot, readFileSync); const cachePath = options.cachePath !== undefined
    ? options.cachePath
    : (useCache ? getRuntimeCachePath(env, platform) : null);
  if (env.ARGO_PYTHON) {
    return { ok: true, command: env.ARGO_PYTHON, prefixArgs: [], source: 'env', tier: 'unknown', cacheHit: false };
  }
  if (env.PYTHON) {
    return { ok: true, command: env.PYTHON, prefixArgs: [], source: 'env', tier: 'unknown', cacheHit: false };
  }
  const venvPython = platform === 'win32'
    ? path.join(repoRoot, '.venv', 'Scripts', 'python.exe')
    : path.join(repoRoot, '.venv', 'bin', 'python');
  if (existsSync(venvPython)) {
    return { ok: true, command: venvPython, prefixArgs: [], source: 'venv', tier: 'venv', cacheHit: false };
  }
  if (cachePath) {
    const shared = readSharedCache({env, platform, pkgVersion, existsSync, statSync, readFileSync, now,});
    if (shared) return shared;
    const cached = readValidCache({env, platform, pkgVersion, cachePath, existsSync, statSync, readFileSync, now,});
    if (cached) return cached;
  }
  const candidates = []; const seen = new Set();
  const pushCand = (command, prefixArgs, bonus = 0, source = 'path') => {
    const key = `${command}\0${prefixArgs.join('\0')}`;
    if (seen.has(key)) return; seen.add(key);
    candidates.push({ command, prefixArgs, bonus, source });
  };
  const managedVenvPy = getManagedVenvPythonPath(env, platform);
  if (existsSync(managedVenvPy)) {pushCand(managedVenvPy, [], 20, 'uv-venv');}
  if (platform === 'win32') {
    pushCand('python', []); pushCand('py', ['-3']); pushCand('python3', []);
  } else {
    const versionedNames = ['python3.14', 'python3.13', 'python3.12', 'python3.11', 'python3.10']; const prefixes = getKnownPrefixes(platform, env);
    for (const name of versionedNames) {
      pushCand(name, []);
      for (const prefix of prefixes) { const absPath = path.join(prefix, name); if (existsSync(absPath)) pushCand(absPath, []); }
    }
    pushCand('python3', []); pushCand('python', []);
  }
  let best = null; let missingYamlCmd = null; let oldPythonCmd = null;
  for (const cand of candidates) {
    const r = probe(cand.command, [...cand.prefixArgs, '-c', PY_PROBE_CODE]);
    if (r && r.ok) {
      const info = parseProbePayload(r.stdout); const score = scorePythonProbe(info, cand.bonus); const resolvedCmd = (info && info.exe && path.isAbsolute(info.exe) && cand.prefixArgs.length === 0)
        ? info.exe
        : cand.command;
      const entry = {
        ok: true,
        command: resolvedCmd,
        prefixArgs: cand.prefixArgs,
        source: cand.source,
        pyVersion: info ? `${info.v[0]}.${info.v[1]}` : null,
        tier: tierOfProbe(info),
        fastPackages: info ? info.fast : [],
        score,
        cacheHit: false,
      };
      if (!best || entry.score > best.score) {best = entry;}
      if (entry.score >= OPTIMAL_SCORE || !info) {break;}
    } else if (r && r.status === 4 && !missingYamlCmd) {
      missingYamlCmd = [cand.command, ...cand.prefixArgs].join(' ');
    } else if (r && r.status === 3 && !oldPythonCmd) { oldPythonCmd = [cand.command, ...cand.prefixArgs].join(' '); }
  }
  if (best) {
    if (cachePath) {
      writeRuntimeCache(cachePath, {
        pkgVersion,
        platform,
        command: best.command,
        prefixArgs: best.prefixArgs,
        source: best.source,
        pyVersion: best.pyVersion,
        tier: best.tier,
        fastPackages: best.fastPackages,
        score: best.score,
      }, { env, statSync, writeFileSync, mkdirSync, renameSync, now });
      writeSharedCache({
        pkgVersion,
        command: best.command,
        prefixArgs: best.prefixArgs,
        source: best.source,
        pyVersion: best.pyVersion,
        fastPackages: best.fastPackages,
        score: best.score,
      }, { env, platform, statSync, writeFileSync, mkdirSync, renameSync, now });
    }
    return best;
  }
  const uvFound = findUvCommand({ env, platform, arch, repoRoot, existsSync, probe });
  if (uvFound) {
    const wantFast = (env.ARGO_PROFILE || '').toLowerCase() === 'fast';
    return {
      ok: true,
      command: uvFound.command,
      prefixArgs: wantFast ? [...UV_FAST_PREFIX_ARGS] : [...UV_PREFIX_ARGS],
      source: uvFound.source,
      pyVersion: null,
      tier: wantFast ? 'fast' : 'core',
      fastPackages: wantFast ? ['curl_cffi', 'rapidfuzz', 'selectolax', 'trafilatura'] : [],
      score: wantFast ? 50 : 10,
      cacheHit: false,
    };
  }
  if (missingYamlCmd) {
    return { ok: false, reason: 'missing_yaml', detectedPython: missingYamlCmd };
  }
  if (oldPythonCmd) {
    return { ok: false, reason: 'python_too_old', detectedPython: oldPythonCmd };
  }
  return { ok: false, reason: 'missing_python' };
}
function formatMissingRuntimeHelp(result, platform = process.platform) {
  const uvInstall = platform === 'win32'
    ? 'powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'
    : 'curl -LsSf https://astral.sh/uv/install.sh | sh';
  if (result && result.reason === 'missing_yaml') {
    const py = result.detectedPython || (platform === 'win32' ? 'python' : 'python3');
    return [
      `argo-search: 检测到 ${py}，但缺少依赖 PyYAML。`,
      `一键修复（任选其一）：`,
      `  1) ${py} -m pip install pyyaml`,
      `  2) 安装 uv 后自动零配置运行（含 Python 3.12 与 fast 加速档）：${uvInstall}`,
    ].join('\n');
  }
  if (result && result.reason === 'python_too_old') {
    return [
      `argo-search: 检测到 ${result.detectedPython} 版本低于 3.9（需要 Python 3.9+ 与 PyYAML）。`,
      `推荐安装 uv 自动管理兼容运行时：`,
      `  ${uvInstall}`,
    ].join('\n');
  }
  return [
    'argo-search: 未检测到可用的 Python 3.9+ 运行时（已跳过无效或未安装解释器）。',
    '推荐方式（装完即用，自动补齐 Python 3.12、PyYAML 与 fast 加速包）：',
    `  ${uvInstall}`,
    '或手动安装 Python 3.9+ 后执行：pip install pyyaml',
  ].join('\n');
}
function main() {
  const SCRIPT = path.join(REPO_ROOT, 'scripts', 'mcp_server.py');
  if (!fs.existsSync(SCRIPT)) {
    console.error(`argo-search: 找不到 MCP 入口 ${SCRIPT}`);
    process.exit(1);
  }
  const env = { ...process.env, PYTHONUTF8: process.env.PYTHONUTF8 || '1' };
  const argv = process.argv.slice(2);
  if (argv[0] === '-v' || argv[0] === '--version') {console.log(getPackageVersion(REPO_ROOT)); process.exit(0);}
  if (argv[0] === '-h' || argv[0] === '--help') {
    console.log(`Argo Search — 专为 Agent 打造的统一搜索与证据核验工具
用法:
  argo-search                         启动 MCP Stdio 服务（默认）
  argo-search mcp                     显式启动 MCP Stdio 服务
  argo-search call <tool> [json-args] CLI 单发调用指定 MCP 工具
  argo-search runtime [--json]        诊断当前命中的 Python 运行时、加速档与缓存状态
  argo-search -v, --version           查看当前版本
  argo-search -h, --help              查看本帮助信息
环境变量:
  ARGO_PYTHON / PYTHON                显式指定解释器路径（最高优先级）
  ARGO_PROFILE=fast|core              控制 uv 托管环境档位（默认 fast，离线自动退回 core）; ARGO_NO_RUNTIME_CACHE=1             禁用运行时解析缓存
`);
    process.exit(0);
  }
  const t0 = Date.now();
  let runtime = resolveRuntime({ env });
  const elapsedMs = Date.now() - t0;
  if (argv[0] === 'runtime') {
    const asJson = argv.includes('--json');
    const report = { ...runtime, elapsedMs, platform: process.platform, arch: process.arch };
    if (asJson) {
      console.log(JSON.stringify(report, null, 2));
    } else if (runtime.ok) {
      console.log(
        `runtime: ${runtime.command} ${runtime.prefixArgs.join(' ')}`.trim()
        + `\nsource:  ${runtime.source}${runtime.cacheHit ? ` (cached:${runtime.cachedSource})` : ''}`
        + `\npython:  ${runtime.pyVersion || 'unknown'} | tier: ${runtime.tier || 'core'}`
        + (runtime.fastPackages && runtime.fastPackages.length ? ` (${runtime.fastPackages.join(', ')})` : '')
        + `\nelapsed: ${elapsedMs}ms`,
      );
    } else { console.error(formatMissingRuntimeHelp(runtime)); }
    process.exit(runtime.ok ? 0 : 1);
  }
  if (!runtime.ok) {console.error(formatMissingRuntimeHelp(runtime)); process.exit(1);}
  const upgraded = upgradeToManagedIfBetter(runtime, { env });
  if (upgraded !== runtime && upgraded.source === 'uv-venv') {
    runtime = upgraded;
    writeRuntimeCache(getRuntimeCachePath(env, process.platform), {
      pkgVersion: getPackageVersion(REPO_ROOT),
      platform: process.platform,
      command: runtime.command,
      prefixArgs: runtime.prefixArgs,
      source: runtime.source,
      pyVersion: runtime.pyVersion,
      tier: runtime.tier,
      fastPackages: runtime.fastPackages,
      score: runtime.score,
    }, {
      env,
      statSync: fs.statSync,
      writeFileSync: fs.writeFileSync,
      mkdirSync: fs.mkdirSync,
      renameSync: fs.renameSync,
      now: Date.now(),
    });
    writeSharedCache({
      pkgVersion: getPackageVersion(REPO_ROOT),
      command: runtime.command,
      prefixArgs: runtime.prefixArgs,
      source: runtime.source,
      pyVersion: runtime.pyVersion,
      fastPackages: runtime.fastPackages,
      score: runtime.score,
    }, {
      env,
      platform: process.platform,
      statSync: fs.statSync,
      writeFileSync: fs.writeFileSync,
      mkdirSync: fs.mkdirSync,
      renameSync: fs.renameSync,
      now: Date.now(),
    });
  }
  if (argv[0] === 'call') {
    const tool = argv[1];
    if (!tool) {console.error('usage: argo-search call <tool> [json-args]'); process.exit(2);}
    const cli = spawn(runtime.command, [...runtime.prefixArgs, SCRIPT, '--call', tool, argv[2] ?? '{}'], {stdio: 'inherit', env,});
    cli.on('error', (err) => {
      console.error(`argo-search: 无法启动运行时 (${runtime.command}): ${err.message}`);
      process.exit(1);
    });
    cli.on('exit', (code, signal) => {process.exit(exitCodeOf(code, signal));});
  } else {
    const forwardedArgs = argv[0] === 'mcp' ? argv.slice(1) : argv;
    const proc = spawn(runtime.command, [...runtime.prefixArgs, SCRIPT, ...forwardedArgs], {stdio: ['pipe', 'pipe', 'inherit'], env,});
    process.stdin.pipe(proc.stdin); proc.stdout.pipe(process.stdout);
    proc.on('error', (err) => {
      console.error(`argo-search: 无法启动运行时 (${runtime.command}): ${err.message}`);
      console.error(formatMissingRuntimeHelp({ ok: false, reason: 'missing_python' }));
      process.exit(1);
    });
    proc.on('exit', (code, signal) => {process.exit(exitCodeOf(code, signal));});
  }
}
module.exports = {exitCodeOf, resolveRuntime, formatMissingRuntimeHelp, scorePythonProbe, parseProbePayload, getPreferredPythonVersion, ensureManagedUvVenv, upgradeToManagedIfBetter, UV_PREFIX_ARGS, UV_FAST_PREFIX_ARGS, OPTIMAL_SCORE,};
if (require.main === module) {main();}
