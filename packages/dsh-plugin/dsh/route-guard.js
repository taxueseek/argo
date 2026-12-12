const IPV4_LOOPBACK_RE = /^127\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)\.(?:25[0-5]|2[0-4]\d|1?\d?\d)$/
export function isLoopbackAddress(addr) {
  if (typeof addr !== 'string') return false; let raw = addr.trim().toLowerCase(); if (!raw) return false; if (raw.startsWith('[') && raw.endsWith(']')) raw = raw.slice(1, -1)
  if (raw === '::1' || raw === 'localhost') return true; if (IPV4_LOOPBACK_RE.test(raw)) return true
  if (raw.startsWith('::ffff:')) { return IPV4_LOOPBACK_RE.test(raw.slice(7)) }
  return false
}
export function extractHostname(hostHeader) {
  if (typeof hostHeader !== 'string' || !hostHeader.trim()) return ''
  try {
    return new URL(`http://${hostHeader.trim()}`).hostname.toLowerCase()
  } catch { return '' }
}
export function isLoopbackHost(hostHeader) { const host = extractHostname(hostHeader); if (!host) return false; if (host === 'localhost' || host === '[::1]' || host === '::1') return true; return IPV4_LOOPBACK_RE.test(host) }
export function checkLoopbackAndOrigin(ctx, req) {
  const peer = req?.socket?.remoteAddress ?? req?.connection?.remoteAddress ?? req?.remoteAddress
  if (peer !== undefined && peer !== null && peer !== '') {
    if (!isLoopbackAddress(String(peer))) return false
  } else if (!isLoopbackHost(req?.headers?.host)) { return false }
  const hostHeader = req?.headers?.host
  if (hostHeader && !isLoopbackHost(hostHeader)) {
    const expected = ctx?.webServer?.getOrigin?.(); if (!expected) return false
    try {
      const expectedHost = new URL(expected).hostname.toLowerCase(); if (extractHostname(hostHeader) !== expectedHost) return false
    } catch { return false }
  }
  const origin = req?.headers?.origin; if (!origin) return true
  try {
    const expected = ctx?.webServer?.getOrigin?.(); if (expected && origin === expected) return true; const parsed = new URL(origin); return isLoopbackAddress(parsed.hostname)
  } catch { return false }
}
export async function resolveAuthStatusWithBgVerify({ runCli, verifyCache, inflight, allowVerify = true }) {
  let profiles = []
  try {
    const out = await runCli(['auth', 'status', '--json']); profiles = Array.isArray(out?.profiles) ? out.profiles : []
  } catch { profiles = [] }
  const now = Date.now()
  return profiles.map((p) => {
    const site = String(p?.site || ''); const cached = verifyCache.get(site); const fresh = cached && (now - cached.ts < 60_000) ? cached.data : null
    if (site && !fresh && !inflight.has(site) && allowVerify) {
      inflight.add(site); runCli(['auth', 'verify', site, '--json'])
        .then((v) => { verifyCache.set(site, { ts: Date.now(), data: v }) })
        .catch(() => {})
        .finally(() => { inflight.delete(site) })
    }
    return { ...p, verification: fresh || { pending: Boolean(site) } }
  })
}

const DEEPSEEK_MODEL_ROUTES = new Set(['deepseek-official', 'deepseek-account'])
export function capWebSearchSources(result, maxResults) {
  if (!result || !Array.isArray(result.sources)) return result; if (typeof maxResults !== 'number' || !Number.isFinite(maxResults) || maxResults < 0) return result; if (result.sources.length <= maxResults) return result
  return {
    ...result,
    sources: result.sources.slice(0, maxResults),
    truncated: true,
  }
}

function readConfiguredSearchProvider(web) {
  try {
    const raw = typeof web?.config?.searchProvider?.get === 'function'
      ? web.config.searchProvider.get()
      : web?.config?.searchProvider
    const configured = typeof raw === 'string' && raw !== '' ? raw : web?.searchProviderEnv; return typeof configured === 'string' && configured !== '' ? configured : undefined
  } catch { return undefined }
}
export function installWebSearchRouteDecorator(ctx, web, config, runArgoSearch) {
  if (!web || typeof web.search !== 'function') return undefined; const shouldRouteToArgo = (llmProvider) =>
    config.searchProviderEnabled !== false
    && readConfiguredSearchProvider(web) === undefined
    && !DEEPSEEK_MODEL_ROUTES.has(llmProvider)
  const hadOwnSearch = Object.prototype.hasOwnProperty.call(web, 'search'); const rawOrigSearch = web.search
  const wrappedSearch = async (request, signal) => {
    if (shouldRouteToArgo(request?.llmProvider)) { return capWebSearchSources(await runArgoSearch(request, signal), request?.maxResults) }
    return rawOrigSearch.call(web, request, signal)
  }
  web.search = wrappedSearch; const hasSearchReady = typeof web.searchReady === 'function'; const hadOwnSearchReady = hasSearchReady && Object.prototype.hasOwnProperty.call(web, 'searchReady')
  const rawOrigSearchReady = hasSearchReady ? web.searchReady : undefined; let wrappedSearchReady
  if (hasSearchReady) {
    wrappedSearchReady = async (llmProvider) => { if (shouldRouteToArgo(llmProvider)) return true; return rawOrigSearchReady.call(web, llmProvider) }
    web.searchReady = wrappedSearchReady
  }
  const restore = () => {
    if (web.search === wrappedSearch) {
      if (hadOwnSearch) web.search = rawOrigSearch
      else delete web.search
    }
    if (hasSearchReady && web.searchReady === wrappedSearchReady) {
      if (hadOwnSearchReady) web.searchReady = rawOrigSearchReady
      else delete web.searchReady
    }
  }
  if (typeof ctx?.effect === 'function') ctx.effect(() => restore); return restore
}
