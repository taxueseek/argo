export async function boundedMap(items, concurrency, mapper) {
  const results = new Array(items.length); let cursor = 0
  const worker = async () => {
    while (true) { const index = cursor; cursor += 1; if (index >= items.length) return; results[index] = await mapper(items[index], index) }
  }
  await Promise.all(Array.from({ length: Math.min(concurrency, items.length) }, worker))
  return results
}
export async function quorumBoundedMap(items, concurrency, mapper, options = {}) {
  const total = items.length; if (total === 0) return []; const parentSignal = options.signal; const graceMs = Number.isFinite(options.graceMs) ? Math.max(0, options.graceMs) : 15_000
  const quorumRatio = Number.isFinite(options.quorumRatio)
    ? Math.min(1, Math.max(0.5, options.quorumRatio))
    : 0.75
  const quorumTarget = total >= 2 && graceMs > 0 ? Math.ceil(total * quorumRatio) : total; const results = new Array(total); const controllers = items.map(() => new AbortController())
  const settled = new Array(total).fill(false); let completedCount = 0; let graceTimer = null; let stragglerCutoffFired = false
  let cursor = 0
  const onParentAbort = () => {
    for (const ctrl of controllers) { if (!ctrl.signal.aborted) ctrl.abort(parentSignal?.reason ?? 'parent_aborted') }
  }
  if (parentSignal) {
    if (parentSignal.aborted) onParentAbort()
    else parentSignal.addEventListener('abort', onParentAbort, { once: true })
  }
  const maybeArmGraceTimer = () => {
    if (graceTimer || stragglerCutoffFired || graceMs <= 0) return; if (completedCount < quorumTarget || completedCount >= total) return
    graceTimer = setTimeout(() => {
      stragglerCutoffFired = true
      for (let i = 0; i < total; i += 1) {
        if (!settled[i] && !controllers[i].signal.aborted) {controllers[i].abort('straggler_cutoff')}
      }
    }, graceMs)
    if (typeof graceTimer.unref === 'function') graceTimer.unref()
  }
  const runOne = async (index) => {
    const item = items[index]; const ctrl = controllers[index]; let onStragglerAbort
    const stragglerPromise = new Promise((resolve) => {
      onStragglerAbort = () => {
        if (ctrl.signal.reason === 'straggler_cutoff') {
          resolve({
            track: item,
            status: 'cancelled_straggler',
            error: `cancelled_straggler: exceeded quorum grace window (${graceMs}ms)`,
          })
        }
      }
      ctrl.signal.addEventListener('abort', onStragglerAbort, { once: true })
    })
    const mapperPromise = Promise.resolve().then(() => mapper(item, index, ctrl.signal))
    let trackSucceeded = false
    try {
      const outcome = await Promise.race([mapperPromise, stragglerPromise,]); results[index] = outcome
      trackSucceeded = Boolean(outcome && outcome.status !== 'failed' && outcome.status !== 'cancelled_straggler' && !outcome.error)
    } catch (err) {
      const isStraggler = ctrl.signal.aborted && ctrl.signal.reason === 'straggler_cutoff'
      results[index] = {
        track: item,
        status: isStraggler ? 'cancelled_straggler' : 'failed',
        error: isStraggler
          ? `cancelled_straggler: exceeded quorum grace window (${graceMs}ms)`
          : String(err),
      }
    } finally {
      mapperPromise.catch(() => {})
      ctrl.signal.removeEventListener('abort', onStragglerAbort); settled[index] = true
      if (trackSucceeded) { completedCount += 1; maybeArmGraceTimer() }
    }
  }
  const worker = async () => {
    while (true) {
      const index = cursor; cursor += 1; if (index >= total) return
      if (stragglerCutoffFired) {
        results[index] = {
          track: items[index],
          status: 'cancelled_straggler',
          error: `cancelled_straggler: skipped after quorum cutoff (${graceMs}ms)`,
        }
        settled[index] = true
        continue
      }
      await runOne(index)
    }
  }
  try {
    await Promise.all(Array.from({ length: Math.min(Math.max(1, concurrency), total) }, worker))
  } finally { if (graceTimer) clearTimeout(graceTimer); if (parentSignal) parentSignal.removeEventListener('abort', onParentAbort) }
  return results
}
export function buildFollowUpPlan(outcomes, maxTracks = 2) {
  const limit = Math.max(0, Math.floor(maxTracks)); if (limit === 0 || !Array.isArray(outcomes) || outcomes.length === 0) return []; const followUps = []; const seenTracks = new Set()
  for (const outcome of outcomes) {
    if (followUps.length >= limit) break; if (!outcome?.error || !outcome.track) continue; const trackKey = String(outcome.track.id || ''); if (trackKey && seenTracks.has(trackKey)) continue
    if (trackKey) seenTracks.add(trackKey)
    followUps.push({
      id: `${outcome.track.id}-followup`,
      title: `补漏：${outcome.track.title}`,
      question: outcome.track.question,
      rationale: `Targeted retry after track failure (${String(outcome.error).slice(0, 120)}).`,
      depends_on: [],
    })
  }
  for (const outcome of outcomes) {
    if (followUps.length >= limit) break; const gaps = outcome?.result?.gaps; if (!Array.isArray(gaps) || gaps.length === 0 || !outcome.track) continue; const topGap = String(gaps[0] || '').trim()
    if (!topGap) continue; const trackKey = String(outcome.track.id || ''); if (trackKey && seenTracks.has(trackKey)) continue; if (trackKey) seenTracks.add(trackKey)
    followUps.push({
      id: `${outcome.track.id}-gap`,
      title: `缺口补证：${outcome.track.title}`,
      question: `${outcome.track.question} — 重点核实缺口：${topGap}`,
      rationale: `Targeted follow-up for reported evidence gap: ${topGap.slice(0, 180)}`,
      depends_on: [],
    })
  }
  return followUps
}
