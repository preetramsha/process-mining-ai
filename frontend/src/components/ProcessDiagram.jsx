import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import cytoscape from 'cytoscape'
import dagre from 'cytoscape-dagre'
import { ArrowRight, Crosshair, Maximize, Minus, Plus, RotateCcw, Search, X } from 'lucide-react'
import { formatDuration } from '../duration'
import { buildElements, buildStylesheet, graphStats, levelPositions, tokenColor } from './processGraph'

cytoscape.use(dagre)

function runLayout(cy, dfg) {
  // Fit only once the layout has settled: Dagre positions nodes
  // asynchronously, and fitting earlier frames the pre-layout graph.
  // Belt and braces: fit on layoutstop, and again after two frames.
  const doFit = () => {
    if (cy.destroyed()) return
    cy.fit(undefined, 36)
    const cap = 1.15
    if (cy.zoom() > cap) {
      const rect = cy.container().getBoundingClientRect()
      cy.zoom({ level: cap, renderedPosition: { x: rect.width / 2, y: rect.height / 2 } })
    }
  }
  const run = (layout) => {
    layout.on('layoutstop', doFit)
    cy.once('layoutstop', doFit)
    layout.run()
    requestAnimationFrame(() => requestAnimationFrame(doFit))
  }
  try {
    run(
      cy.layout({
        name: 'dagre',
        directed: true,
        rankDir: 'TB',
        nodeSep: 48,
        edgeSep: 24,
        rankSep: 68,
        spacingFactor: 1,
        animate: false,
        fit: false,
      }),
    )
  } catch {
    const pos = levelPositions(dfg)
    run(
      cy.layout({
        name: 'preset',
        positions: (node) => pos[node.data('activity')] ?? { x: 0, y: 0 },
        animate: false,
        fit: false,
      }),
    )
  }
}

// iOS-style switch: pill track with a sliding knob. A real <button>
// with role="switch", so keyboard (Space/Enter) and screen readers
// (aria-checked) work exactly like a checkbox.
function Toggle({ label, checked, onChange }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className="inline-flex h-10 cursor-pointer items-center gap-2.5 rounded-pill whitespace-nowrap focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-focus)]"
    >
      <span className={`text-sm ${checked ? 'font-medium text-ink' : 'text-ink-2'}`}>{label}</span>
      <span
        aria-hidden
        className={`relative h-7 w-12 shrink-0 rounded-pill shadow-inner transition-colors duration-200 ${
          checked ? 'bg-accent' : 'bg-paper-3 ring-1 ring-rule'
        }`}
      >
        <span
          className={`absolute top-0.5 left-0.5 h-6 w-6 rounded-pill bg-white shadow-md transition-transform duration-200 ease-out motion-reduce:transition-none ${
            checked ? 'translate-x-5' : 'translate-x-0'
          }`}
        />
      </span>
    </button>
  )
}

function DetailRow({ label, value }) {
  return (
    <div className="flex items-baseline justify-between gap-3 border-b border-rule py-2">
      <dt className="text-sm text-muted">{label}</dt>
      <dd className="num text-sm font-medium whitespace-nowrap text-ink">{value}</dd>
    </div>
  )
}

export default function ProcessDiagram({ dfg }) {
  const containerRef = useRef(null)
  const cyRef = useRef(null)
  const minimapRef = useRef(null)
  const pulseRef = useRef(null)
  const rafRef = useRef(null)
  const dfgRef = useRef(dfg)
  dfgRef.current = dfg

  const [selected, setSelected] = useState(null)
  const [search, setSearch] = useState('')
  const [minFreq, setMinFreq] = useState(1)
  const [hideInfrequent, setHideInfrequent] = useState(false)
  const [perfOn, setPerfOn] = useState(true)
  const [freqLabels, setFreqLabels] = useState(true)
  const [tooltip, setTooltip] = useState(null)
  const [viewport, setViewport] = useState(null)

  const stateRef = useRef({})
  stateRef.current = { search, minFreq, hideInfrequent, perfOn, selected }

  const stats = useMemo(() => graphStats(dfg), [dfg])
  const maxCount = Math.max(1, ...((dfg?.edges ?? []).map((e) => e.count)))

  const stopPulse = useCallback(() => {
    if (pulseRef.current) pulseRef.current.cancelled = true
    pulseRef.current = null
    try {
      cyRef.current?.$('edge.bottleneck')?.stopAnimation()
    } catch {
      // element already gone
    }
  }, [])

  const startPulse = useCallback(() => {
    stopPulse()
    const cy = cyRef.current
    const edge = cy?.$('edge.bottleneck')
    if (!edge?.length) return
    const base = parseFloat(edge.style('width')) || 3
    const alive = { cancelled: false }
    pulseRef.current = alive
    const step = (target, next) => {
      if (alive.cancelled) return
      try {
        const p = edge.animate({ style: { width: target } }, { duration: 750, easing: 'ease-in-out' })
        if (p && p.then) p.then(() => step(next, target))
      } catch {
        // animation unavailable, static highlight remains
      }
    }
    step(base + 1.4, base)
  }, [stopPulse])

  const scheduleViewport = useCallback(() => {
    if (rafRef.current) return
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null
      const cy = cyRef.current
      if (!cy || cy.destroyed()) return
      const bb = cy.elements().boundingBox({ includeLabels: false })
      if (!bb || bb.w === 0 || bb.h === 0) return
      setViewport({
        bb: { x1: bb.x1, y1: bb.y1, w: bb.w, h: bb.h },
        extent: cy.extent(),
        rects: cy.nodes().map((n) => {
          const b = n.boundingBox()
          return { id: n.id(), x: b.x1, y: b.y1, w: b.w, h: b.h, selected: n.classes('selected') }
        }),
      })
    })
  }, [])

  // Recompute transient classes (filters, performance, search, selection)
  // without rebuilding elements.
  const applyVisualState = useCallback(() => {
    const cy = cyRef.current
    if (!cy || cy.destroyed()) return
    const { search: q, minFreq: mf, hideInfrequent: hi, perfOn: perf, selected: sel } = stateRef.current
    const threshold = Math.max(mf ?? 1, hi ? 2 : 1)
    cy.batch(() => {
      cy.edges().forEach((e) => e.toggleClass('filtered-out', e.data('count') < threshold))
      cy.nodes().toggleClass('perf-off', !perf)
      cy.elements().removeClass('dim hl-path selected search-hit')
      if (sel?.kind === 'node') {
        const node = cy.nodes().filter((n) => n.data('activity') === sel.activity)
        if (node.length) {
          const paths = node.union(node.predecessors('node')).union(node.successors('node'))
          cy.nodes().forEach((n) => {
            if (paths.contains(n)) n.addClass('hl-path')
            else n.addClass('dim')
          })
          cy.edges().forEach((e) => {
            const onPath = paths.contains(e.source()) && paths.contains(e.target())
            e.toggleClass('hl-path', onPath)
            e.toggleClass('dim', !onPath)
          })
          node.addClass('selected')
        }
      } else if (sel?.kind === 'edge') {
        const edge = cy.getElementById(sel.id)
        if (edge.length) {
          const ends = edge.connectedNodes()
          edge.addClass('selected')
          cy.nodes().forEach((n) => n.toggleClass('dim', !ends.contains(n)))
          cy.edges().forEach((e) => e.toggleClass('dim', e.id() !== sel.id))
        }
      } else if (q?.trim()) {
        const needle = q.trim().toLowerCase()
        const hits = cy.nodes().filter((n) => n.data('activity').toLowerCase().includes(needle))
        hits.addClass('search-hit')
        cy.nodes().forEach((n) => n.toggleClass('dim', !hits.contains(n)))
        cy.edges().forEach((e) => {
          const onPath = hits.contains(e.source()) && hits.contains(e.target())
          e.toggleClass('hl-path', onPath)
          e.toggleClass('dim', !onPath)
        })
      }
    })
  }, [])

  // Create the Cytoscape instance once; destroy it on unmount.
  useEffect(() => {
    if (!containerRef.current) return undefined
    const cy = cytoscape({
      container: containerRef.current,
      style: buildStylesheet(graphStats(dfgRef.current)),
      wheelSensitivity: 1.2,
      minZoom: 0.15,
      maxZoom: 2.5,
      boxSelectionEnabled: false,
      elements: [],
    })
    cyRef.current = cy

    cy.on('tap', 'node', (e) => {
      setSelected({ kind: 'node', activity: e.target.data('activity') })
    })
    cy.on('tap', 'edge', (e) => {
      setSelected({ kind: 'edge', id: e.target.id(), data: { ...e.target.data() } })
    })
    cy.on('tap', (e) => {
      if (e.target === cy) setSelected(null)
    })
    const showTip = (e) => {
      const d = e.target.data()
      const title =
        d.activity ??
        `${d.sourceName} to ${d.targetName}`
      const lines =
        d.activity !== undefined
          ? [
              `${d.freq} events`,
              `Avg incoming wait ${formatDuration(d.avgWait)}`,
              d.classes?.includes?.('start-activity') ? 'Start activity' : null,
            ].filter(Boolean)
          : [`${d.count} transitions`, `Avg ${formatDuration(d.avgHours)}, max ${formatDuration(d.maxHours)}`]
      const pos = e.renderedPosition ?? { x: 0, y: 0 }
      setTooltip({ x: pos.x, y: pos.y, title, lines })
    }
    cy.on('mouseover', 'node, edge', showTip)
    cy.on('mousemove', 'node, edge', (e) => {
      const pos = e.renderedPosition
      if (pos) setTooltip((t) => (t ? { ...t, x: pos.x, y: pos.y } : t))
    })
    cy.on('mouseout', 'node, edge', () => setTooltip(null))
    cy.on('pan zoom drag grab resize', () => {
      setTooltip(null)
      scheduleViewport()
    })

    const onKey = (e) => {
      if (e.key === 'Escape') setSelected(null)
    }
    window.addEventListener('keydown', onKey)

    return () => {
      window.removeEventListener('keydown', onKey)
      stopPulse()
      if (rafRef.current) cancelAnimationFrame(rafRef.current)
      cy.destroy()
      if (cyRef.current === cy) cyRef.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // (Re)build elements only when the underlying graph changes.
  useEffect(() => {
    const cy = cyRef.current
    if (!cy || cy.destroyed() || !dfg) return
    const s = graphStats(dfg)
    cy.batch(() => {
      cy.elements().remove()
      cy.style(buildStylesheet(s))
      cy.add(buildElements(dfg, s, stateRef.current.freqLabels ?? true))
    })
    runLayout(cy, dfg)
    setSelected(null)
    startPulse()
    scheduleViewport()
  }, [dfg, startPulse, scheduleViewport])

  // Visual state: filters, performance, search and selection classes.
  useEffect(() => {
    applyVisualState()
    scheduleViewport()
  }, [search, minFreq, hideInfrequent, perfOn, selected, applyVisualState, scheduleViewport])

  // Frequency labels: update label data in place, no rebuild.
  useEffect(() => {
    const cy = cyRef.current
    if (!cy || cy.destroyed()) return
    cy.nodes().forEach((n) => {
      n.data('nameLabel', freqLabels ? `${n.data('activity')}\n${n.data('freq')} events` : n.data('activity'))
    })
    scheduleViewport()
  }, [freqLabels, dfg, scheduleViewport])

  function zoomBy(factor) {
    const cy = cyRef.current
    const el = containerRef.current
    if (!cy || !el) return
    cy.zoom({
      level: cy.zoom() * factor,
      renderedPosition: { x: el.clientWidth / 2, y: el.clientHeight / 2 },
    })
  }

  function centreNode(activity) {
    const cy = cyRef.current
    const node = cy?.nodes().filter((n) => n.data('activity') === activity)
    if (node?.length) {
      cy.animate({ zoom: Math.max(cy.zoom(), 0.9), center: { eles: node } }, { duration: 350 })
    }
  }

  function resetView() {
    const cy = cyRef.current
    setSelected(null)
    setSearch('')
    setMinFreq(1)
    setHideInfrequent(false)
    if (cy && !cy.destroyed()) {
      runLayout(cy, dfgRef.current)
      scheduleViewport()
    }
  }

  function onSearchEnter() {
    const cy = cyRef.current
    const q = search.trim().toLowerCase()
    if (!cy || !q) return
    const hit = cy.nodes().find((n) => n.data('activity').toLowerCase().includes(q))
    if (hit) {
      setSelected({ kind: 'node', activity: hit.data('activity') })
      centreNode(hit.data('activity'))
    }
  }

  function onMinimapClick(e) {
    const cy = cyRef.current
    const svg = minimapRef.current
    if (!cy || !svg || !viewport) return
    const pt = svg.createSVGPoint()
    pt.x = e.clientX
    pt.y = e.clientY
    const p = pt.matrixTransform(svg.getScreenCTM()?.inverse())
    if (!p) return
    cy.center({ x: p.x, y: p.y })
  }

  const selectedNodeEdges = useMemo(() => {
    if (selected?.kind !== 'node') return { incoming: [], outgoing: [] }
    const edges = dfg?.edges ?? []
    return {
      incoming: edges.filter((e) => e.target === selected.activity),
      outgoing: edges.filter((e) => e.source === selected.activity),
    }
  }, [selected, dfg])

  const selectedEdge = selected?.kind === 'edge' ? selected.data : null
  const edgeShare = useMemo(() => {
    if (!selectedEdge) return null
    const total = (dfg?.edges ?? [])
      .filter((e) => e.source === selectedEdge.sourceName)
      .reduce((s, e) => s + e.count, 0)
    return total ? Math.round((selectedEdge.count / total) * 100) : null
  }, [selectedEdge, dfg])

  if (!dfg?.nodes?.length) {
    return <p className="text-sm text-muted">No process graph to display.</p>
  }

  const btn =
    'inline-flex h-10 items-center gap-1.5 rounded-card border border-rule bg-paper-2 px-3 text-sm font-medium whitespace-nowrap text-ink hover:border-accent'

  return (
    <div className="space-y-3">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-muted" aria-hidden />
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') onSearchEnter()
            }}
            placeholder="Search activities"
            aria-label="Search activities by name"
            className="h-10 w-56 rounded-card border border-rule bg-paper pr-3 pl-9 text-sm text-ink placeholder:text-muted"
          />
        </div>

        <div className="flex flex-wrap items-center gap-x-5 gap-y-1 rounded-card border border-rule bg-paper-2 px-4 py-1.5">
          <label className="inline-flex h-10 items-center gap-2 text-sm whitespace-nowrap text-ink-2">
            Min frequency
            <input
              type="range"
              min="1"
              max={maxCount}
              value={minFreq}
              onChange={(e) => setMinFreq(Number(e.target.value))}
              className="w-32 cursor-pointer"
              style={{ accentColor: 'var(--color-accent)' }}
              aria-label="Minimum transition frequency"
            />
            <span className="num inline-flex min-w-11 items-center justify-center rounded-pill border border-rule bg-paper px-2 py-0.5 text-xs font-bold text-ink">
              {minFreq}×
            </span>
          </label>

          <span className="hidden h-6 w-px bg-rule sm:block" aria-hidden />

          <Toggle label="Performance" checked={perfOn} onChange={setPerfOn} />
          <Toggle label="Frequency labels" checked={freqLabels} onChange={setFreqLabels} />
          <Toggle label="Hide infrequent paths" checked={hideInfrequent} onChange={setHideInfrequent} />
        </div>

        <div className="flex-1" />

        <div className="flex gap-1.5">
          <button type="button" className={btn} onClick={() => zoomBy(1.25)} aria-label="Zoom in">
            <Plus className="h-4 w-4" aria-hidden />
          </button>
          <button type="button" className={btn} onClick={() => zoomBy(0.8)} aria-label="Zoom out">
            <Minus className="h-4 w-4" aria-hidden />
          </button>
          <button type="button" className={btn} onClick={() => cyRef.current?.fit(undefined, 36)}>
            <Maximize className="h-4 w-4" aria-hidden /> Fit
          </button>
          <button type="button" className={btn} onClick={resetView}>
            <RotateCcw className="h-4 w-4" aria-hidden /> Reset
          </button>
        </div>
      </div>

      {/* Graph */}
      <div className="relative">
        <div
          ref={containerRef}
          className="h-[560px] w-full cursor-grab overflow-hidden rounded-card border border-rule bg-paper active:cursor-grabbing"
          role="img"
          aria-label="Interactive process diagram, top to bottom. Start activities have a sky border, end activities a violet border, and the slowest transition is highlighted."
        />

        {tooltip && (
          <div
            className="pointer-events-none absolute z-10 max-w-xs rounded-card border border-rule bg-paper-2 px-3 py-2 shadow-xl"
            style={{
              left: Math.min(tooltip.x + 14, (containerRef.current?.clientWidth ?? 600) - 220),
              top: Math.min(tooltip.y + 14, 480),
            }}
          >
            <p className="text-sm font-bold text-ink">{tooltip.title}</p>
            {tooltip.lines.map((l) => (
              <p key={l} className="num text-xs text-muted">
                {l}
              </p>
            ))}
          </div>
        )}

        {viewport && (
          <svg
            ref={minimapRef}
            onClick={onMinimapClick}
            className="absolute right-3 bottom-3 hidden h-[116px] w-[176px] cursor-pointer rounded-card border border-rule bg-paper sm:block"
            viewBox={`${viewport.bb.x1} ${viewport.bb.y1} ${viewport.bb.w} ${viewport.bb.h}`}
            preserveAspectRatio="xMidYMid meet"
            role="img"
            aria-label="Minimap. Click to centre the graph there."
          >
            {viewport.rects.map((r) => (
              <rect
                key={r.id}
                x={r.x}
                y={r.y}
                width={r.w}
                height={r.h}
                rx={Math.min(8, r.w / 4)}
                fill={r.selected ? 'var(--color-accent-2)' : 'var(--color-paper-3)'}
              />
            ))}
            <rect
              x={viewport.extent.x1}
              y={viewport.extent.y1}
              width={viewport.extent.w}
              height={viewport.extent.h}
              fill="none"
              stroke="var(--color-accent)"
              strokeWidth={Math.max(viewport.bb.w / 300, 1)}
            />
          </svg>
        )}

        {selected && (
          <div className="absolute top-3 right-3 max-h-[calc(100%-24px)] w-80 max-w-[calc(100%-24px)] overflow-y-auto rounded-card border border-rule bg-paper-2 p-4 shadow-xl">
            <div className="flex items-start justify-between gap-2">
              <h3>
                {selected.kind === 'node' ? selected.activity : null}
                {selected.kind === 'edge' && (
                  <span className="inline-flex flex-wrap items-center gap-1.5">
                    {selectedEdge.sourceName}
                    <ArrowRight className="h-4 w-4 text-accent" aria-hidden />
                    {selectedEdge.targetName}
                  </span>
                )}
              </h3>
              <button
                type="button"
                onClick={() => setSelected(null)}
                aria-label="Close details"
                className="rounded-card border border-rule p-1 text-muted hover:text-ink"
              >
                <X className="h-4 w-4" aria-hidden />
              </button>
            </div>

            {selected.kind === 'node' ? (
              <>
                <dl className="mt-2">
                  <DetailRow label="Events" value={stats.freq[selected.activity] ?? 0} />
                  <DetailRow
                    label="Avg incoming wait"
                    value={formatDuration(stats.waits[selected.activity] ?? 0)}
                  />
                  <DetailRow
                    label="Start activity"
                    value={dfg.start_activities?.[selected.activity] ? 'Yes' : 'No'}
                  />
                  <DetailRow
                    label="End activity"
                    value={dfg.end_activities?.[selected.activity] ? 'Yes' : 'No'}
                  />
                </dl>
                <button
                  type="button"
                  className={`${btn} mt-3 w-full justify-center`}
                  onClick={() => centreNode(selected.activity)}
                >
                  <Crosshair className="h-4 w-4" aria-hidden /> Centre activity
                </button>
                {selectedNodeEdges.incoming.length > 0 && (
                  <div className="mt-4">
                    <p className="text-sm font-bold text-ink">Incoming</p>
                    {selectedNodeEdges.incoming.map((e) => (
                      <p key={e.source} className="num mt-1 text-xs text-muted">
                        {e.source}: {e.count} times, avg {formatDuration(e.avg_hours)}
                      </p>
                    ))}
                  </div>
                )}
                {selectedNodeEdges.outgoing.length > 0 && (
                  <div className="mt-3">
                    <p className="text-sm font-bold text-ink">Outgoing</p>
                    {selectedNodeEdges.outgoing.map((e) => (
                      <p key={e.target} className="num mt-1 text-xs text-muted">
                        {e.target}: {e.count} times, avg {formatDuration(e.avg_hours)}
                      </p>
                    ))}
                  </div>
                )}
                <p className="mt-3 text-xs text-muted">
                  Upstream and downstream paths are highlighted on the graph.
                </p>
              </>
            ) : (
              <dl className="mt-2">
                <DetailRow label="Transitions" value={`${selectedEdge.count} times`} />
                <DetailRow label="Avg wait" value={formatDuration(selectedEdge.avgHours)} />
                <DetailRow label="Max wait" value={formatDuration(selectedEdge.maxHours)} />
                <DetailRow
                  label="Share of departures"
                  value={edgeShare === null ? 'n/a' : `${edgeShare}%`}
                />
              </dl>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
