// Graph construction, statistics and styling for the process diagram.
// The elements here come only from the Robyn/PM4Py DFG payload — the
// backend owns discovery, this module owns presentation.

import { formatDurationShort } from '../duration'

export function token(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

// Cytoscape's colour parser does not understand oklch(). Resolve each token
// by painting it to a 1x1 canvas and reading back the sRGB bytes, which
// gives a comma-free hex string Cytoscape can parse.
const colorCtx = typeof document !== 'undefined' ? document.createElement('canvas').getContext('2d') : null
const colorCache = new Map()
export function tokenColor(name) {
  if (colorCache.has(name)) return colorCache.get(name)
  const value = token(name)
  if (!colorCtx) return value
  colorCtx.fillStyle = value
  colorCtx.fillRect(0, 0, 1, 1)
  const [r, g, b] = colorCtx.getImageData(0, 0, 1, 1).data
  const hex =
    '#' +
    [r, g, b]
      .map((n) => n.toString(16).padStart(2, '0'))
      .join('')
  colorCache.set(name, hex)
  return hex
}

function lerpColor(a, b, t) {
  const pa = [1, 3, 5].map((i) => parseInt(a.slice(i, i + 2), 16))
  const pb = [1, 3, 5].map((i) => parseInt(b.slice(i, i + 2), 16))
  return (
    '#' +
    pa
      .map((v, i) => Math.round(v + (pb[i] - v) * t).toString(16).padStart(2, '0'))
      .join('')
  )
}

export function nodeFrequency(dfg) {
  if (dfg?.node_frequency) return dfg.node_frequency
  // Fallback for older payloads: occurrences = entries at a start activity
  // plus every incoming traversal.
  const freq = {}
  for (const n of dfg?.nodes ?? []) freq[n] = dfg?.start_activities?.[n] ?? 0
  for (const e of dfg?.edges ?? []) freq[e.target] = (freq[e.target] ?? 0) + e.count
  return freq
}

export function nodeAvgWait(dfg) {
  if (dfg?.node_avg_incoming_hours) return dfg.node_avg_incoming_hours
  const acc = {}
  for (const e of dfg?.edges ?? []) {
    const cur = acc[e.target] ?? { sum: 0, n: 0 }
    cur.sum += e.avg_hours * e.count
    cur.n += e.count
    acc[e.target] = cur
  }
  return Object.fromEntries(
    Object.entries(acc).map(([k, v]) => [k, v.n ? v.sum / v.n : 0]),
  )
}

export function graphStats(dfg) {
  const freq = nodeFrequency(dfg)
  const waits = nodeAvgWait(dfg)
  const freqs = Object.values(freq)
  const waitVals = Object.values(waits)
  const counts = (dfg?.edges ?? []).map((e) => e.count)
  const range = (vals, pad) => {
    const lo = vals.length ? Math.min(...vals) : 0
    const hi = vals.length ? Math.max(...vals) : 1
    return lo === hi ? [lo - pad, hi + pad] : [lo, hi]
  }
  const bottleneck = (dfg?.edges ?? []).reduce(
    (max, e) => (e.avg_hours > (max?.avg_hours ?? -1) ? e : max),
    null,
  )
  return {
    freq,
    waits,
    freqRange: range(freqs, 0.5),
    waitRange: range(waitVals, 0.5),
    countRange: range(counts, 0.5),
    bottleneck,
  }
}

export function buildElements(dfg, stats, freqLabels = true) {
  const nodes = dfg?.nodes ?? []
  const idOf = new Map(nodes.map((n, i) => [n, `n${i}`]))
  const [wMin, wMax] = stats.waitRange
  const slowFrom = tokenColor('--color-paper-3')
  const slowTo = tokenColor('--color-accent')
  const elements = nodes.map((name) => {
    const freq = stats.freq[name] ?? 0
    const avgWait = stats.waits[name] ?? 0
    const t = wMax > wMin ? Math.min(1, Math.max(0, (avgWait - wMin) / (wMax - wMin))) : 0
    return {
      group: 'nodes',
      data: {
        id: idOf.get(name),
        activity: name,
        nameLabel: freqLabels ? `${name}\n${freq} events` : name,
        freq,
        avgWait,
        bgColor: lerpColor(slowFrom, slowTo, t),
      },
      classes: [
        dfg.start_activities?.[name] ? 'start-activity' : '',
        dfg.end_activities?.[name] ? 'end-activity' : '',
      ]
        .filter(Boolean)
        .join(' '),
    }
  })
  ;(dfg?.edges ?? []).forEach((e, i) => {
    if (!idOf.has(e.source) || !idOf.has(e.target)) return
    elements.push({
      group: 'edges',
      data: {
        id: `e${i}`,
        source: idOf.get(e.source),
        target: idOf.get(e.target),
        sourceName: e.source,
        targetName: e.target,
        count: e.count,
        avgHours: e.avg_hours,
        maxHours: e.max_hours,
        label: `${e.count}×, ${formatDurationShort(e.avg_hours)}`,
      },
      classes:
        stats.bottleneck && e.source === stats.bottleneck.source && e.target === stats.bottleneck.target
          ? 'bottleneck'
          : '',
    })
  })
  return elements
}

// Deterministic top-to-bottom preset positions from longest-path levels.
// Used only as a fallback if the Dagre layout fails (for example on a
// strongly cyclic graph), so the layout never depends on chance.
export function levelPositions(dfg) {
  const nodes = dfg?.nodes ?? []
  const edges = dfg?.edges ?? []
  const level = Object.fromEntries(nodes.map((n) => [n, 0]))
  for (let i = 0; i < nodes.length; i++) {
    for (const e of edges) {
      if (level[e.target] < level[e.source] + 1) level[e.target] = level[e.source] + 1
    }
  }
  const buckets = {}
  for (const n of nodes) (buckets[level[n]] ??= []).push(n)
  const widest = Math.max(...Object.values(buckets).map((b) => b.length), 1)
  const positions = {}
  for (const [lvl, bucket] of Object.entries(buckets)) {
    const offset = ((widest - bucket.length) * 240) / 2
    bucket.forEach((n, i) => {
      positions[n] = { x: i * 240 + offset + 120, y: Number(lvl) * 150 + 80 }
    })
  }
  return positions
}

export function buildStylesheet(stats) {
  const [fMin, fMax] = stats.freqRange
  const [wMin, wMax] = stats.waitRange
  const [cMin, cMax] = stats.countRange
  const paper = tokenColor('--color-paper')
  const paper2 = tokenColor('--color-paper-2')
  const rule = tokenColor('--color-rule')
  const ink = tokenColor('--color-ink')
  const muted = tokenColor('--color-muted')
  const accent = tokenColor('--color-accent')
  const accent2 = tokenColor('--color-accent-2')

  return [
    {
      selector: 'node',
      style: {
        shape: 'round-rectangle',
        width: `mapData(freq, ${fMin}, ${fMax}, 120, 164)`,
        height: 58,
        label: 'data(nameLabel)',
        'font-family': token('--font-body'),
        'font-size': 13.5,
        color: ink,
        'text-wrap': 'wrap',
        'text-max-width': '88%',
        'text-valign': 'center',
        'text-halign': 'center',
        padding: '8px',
        'background-color': 'data(bgColor)',
        'background-opacity': 0.92,
        'border-width': 2,
        'border-color': rule,
        'border-opacity': 1,
      },
    },
    { selector: 'node.start-activity', style: { 'border-color': accent, 'border-width': 3 } },
    { selector: 'node.end-activity', style: { 'border-color': accent2, 'border-width': 3 } },
    { selector: 'node.perf-off', style: { 'background-color': paper2, 'background-opacity': 1 } },
    { selector: 'node.selected', style: { 'border-color': accent2, 'border-width': 4 } },
    {
      selector: 'node.hl-path',
      style: { 'border-color': accent, 'border-width': 3 },
    },
    {
      selector: 'node.search-hit',
      style: { 'border-color': accent2, 'border-width': 3 },
    },
    { selector: 'node.dim', style: { opacity: 0.16 } },
    {
      selector: 'edge',
      style: {
        width: `mapData(count, ${cMin}, ${cMax}, 1.5, 5.5)`,
        'line-color': muted,
        'target-arrow-color': muted,
        'target-arrow-shape': 'triangle',
        'arrow-scale': 1.1,
        'curve-style': 'bezier',
        'control-point-step-size': 42,
        label: 'data(label)',
        'font-family': token('--font-body'),
        'font-size': 11,
        color: muted,
        'text-background-color': paper,
        'text-background-opacity': 0.88,
        'text-background-padding': 3,
        'text-rotation': 0,
      },
    },
    {
      selector: 'edge.bottleneck',
      style: {
        'line-color': accent,
        'target-arrow-color': accent,
        color: accent2,
        'text-font-weight': 'bold',
      },
    },
    {
      selector: 'edge.selected',
      style: { 'line-color': accent2, 'target-arrow-color': accent2, width: 6, color: accent2 },
    },
    { selector: 'edge.hl-path', style: { 'line-color': accent, 'target-arrow-color': accent } },
    { selector: 'edge.dim', style: { opacity: 0.07 } },
    { selector: 'edge.filtered-out', style: { display: 'none' } },
  ]
}

// ---- Diagram reference helpers --------------------------------------------
// Plan `focus_refs` and ask `diagram_refs` use two string forms:
//   "node:<activity>"              -> node element id `n<index>` (dfg.nodes order)
//   "edge:<source> -> <target>"    -> edge element id `e<index>` (dfg.edges order)
// These ids match the ones `buildElements` assigns, so refs map directly to
// Cytoscape elements.

export function nodeElementId(dfg, activity) {
  const index = (dfg?.nodes ?? []).indexOf(activity)
  return index >= 0 ? `n${index}` : null
}

export function edgeElementId(dfg, source, target) {
  const index = (dfg?.edges ?? []).findIndex((e) => e.source === source && e.target === target)
  return index >= 0 ? `e${index}` : null
}

export function parseDiagramRef(ref) {
  if (typeof ref !== 'string') return null
  const text = ref.trim()
  if (text.startsWith('node:')) {
    const activity = text.slice('node:'.length)
    return activity ? { kind: 'node', activity } : null
  }
  if (text.startsWith('edge:')) {
    const body = text.slice('edge:'.length)
    const arrow = body.indexOf(' -> ')
    if (arrow <= 0) return null
    const source = body.slice(0, arrow)
    const target = body.slice(arrow + ' -> '.length)
    if (!source || !target) return null
    return { kind: 'edge', source, target }
  }
  return null
}

// Resolve refs to Cytoscape element ids for the given dfg, deduplicated and
// in ref order. Unknown activities/edges are skipped.
export function refsToElementIds(dfg, refs) {
  const ids = []
  const seen = new Set()
  const add = (id) => {
    if (id && !seen.has(id)) {
      seen.add(id)
      ids.push(id)
    }
  }
  for (const ref of Array.isArray(refs) ? refs : []) {
    const parsed = parseDiagramRef(ref)
    if (!parsed) continue
    if (parsed.kind === 'node') add(nodeElementId(dfg, parsed.activity))
    else add(edgeElementId(dfg, parsed.source, parsed.target))
  }
  return ids
}

// Build valid "edge:..."/"node:..." refs from a fact's `refs` shape
// (wait_edge: edge + nodes; rework: nodes/edges; endings: nodes).
export function factToDiagramRefs(fact) {
  const refs = fact?.refs && typeof fact.refs === 'object' ? fact.refs : {}
  const out = []
  const seen = new Set()
  const add = (ref) => {
    if (ref && !seen.has(ref)) {
      seen.add(ref)
      out.push(ref)
    }
  }
  const edges = []
  if (refs.edge && typeof refs.edge === 'object') edges.push(refs.edge)
  if (Array.isArray(refs.edges)) {
    for (const edge of refs.edges) if (edge && typeof edge === 'object') edges.push(edge)
  }
  for (const edge of edges) {
    if (edge.source == null || edge.target == null) continue
    const source = String(edge.source)
    const target = String(edge.target)
    if (!source || !target) continue
    add(`edge:${source} -> ${target}`)
  }
  if (Array.isArray(refs.nodes)) {
    for (const node of refs.nodes) {
      if (node == null) continue
      const activity = String(node)
      if (activity) add(`node:${activity}`)
    }
  }
  return out
}

export const diagramRefsFromFact = factToDiagramRefs
