import { useLayoutEffect, useMemo, useRef } from 'react'
import { areaY, barY, boxY, defineChart, dot } from '@tanstack/charts'
import { scaleBand } from '@tanstack/charts/scales/band'
import { scaleLinear } from '@tanstack/charts/scales/linear'
import { tooltip } from '@tanstack/charts/tooltip'
import { Chart } from '@tanstack/charts/react/canvas'
import {
  BarElement,
  CategoryScale,
  Chart as ChartJS,
  Legend,
  LinearScale,
  Tooltip,
} from 'chart.js'
import { Bar } from 'react-chartjs-2'
import { formatDuration, formatDurationShort } from '../duration'

ChartJS.register(CategoryScale, LinearScale, BarElement, Tooltip, Legend)

// Canvas marks cannot read CSS variables, so resolve the token values the
// stylesheet declares (tokens.css is the single source for every colour).
function token(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

function barDefinition(data, x, y, xLabel, yLabel, id, fill, yTickFormat = null) {
  return defineChart({
    marks: [barY(data, { id, x, y, fill })],
    scales: {
      x: {
        scale: () => scaleBand().padding(0.25),
        axis: { label: xLabel },
      },
      y: {
        scale: scaleLinear,
        nice: true,
        grid: true,
        axis: { label: yLabel, ...(yTickFormat ? { ticks: { format: yTickFormat } } : {}) },
      },
    },
    tooltip: yTickFormat
      ? { use: tooltip, items: [{ channel: 'y', text: (point) => formatDuration(point.yValue) }] }
      : tooltip,
  })
}

export function ActivityFrequencyChart({ data }) {
  const definition = useMemo(
    () => barDefinition(data, 'activity', 'count', 'Activity', 'Events', 'activity-frequency', token('--color-accent')),
    [data],
  )
  return <Chart definition={definition} height={260} ariaLabel="Activity frequency" />
}

export function CaseDurationChart({ data }) {
  // One bar per case does not scale to tens of thousands of cases:
  // deterministically sample evenly across the (case-sorted) data so
  // the canvas mark count stays bounded. Small logs are untouched.
  const chartData = useMemo(() => {
    const rows = data ?? []
    if (rows.length <= 1000) return rows
    const step = Math.ceil(rows.length / 1000)
    return rows.filter((_, i) => i % step === 0)
  }, [data])
  const definition = useMemo(
    () => barDefinition(chartData, 'case_id', 'duration_hours', 'Case', 'Duration', 'case-duration', token('--color-accent'), formatDurationShort),
    [chartData],
  )
  return <Chart definition={definition} height={260} ariaLabel="Case duration" />
}

const short = (s, n = 26) => (s.length > n ? `${s.slice(0, n - 1)}…` : s)

export function BottleneckChart({ edges }) {
  const top = [...edges].sort((a, b) => b.avg_hours - a.avg_hours).slice(0, 8)
  const colors = useMemo(
    () => ({
      accent: token('--color-accent'),
      mutedFill: token('--color-paper-3'),
      ink2: token('--color-ink-2'),
      muted: token('--color-muted'),
      rule: token('--color-rule'),
    }),
    [],
  )
  const data = {
    labels: top.map((e) => short(`${e.source} to ${e.target}`)),
    datasets: [
      {
        label: 'Avg wait',
        data: top.map((e) => e.avg_hours),
        backgroundColor: top.map((_, i) => (i === 0 ? colors.accent : colors.mutedFill)),
        borderRadius: 2,
      },
    ],
  }
  const options = {
    indexAxis: 'y',
    responsive: true,
    maintainAspectRatio: false,
    plugins: {
      legend: { labels: { color: colors.ink2 } },
      tooltip: {
        callbacks: {
          label: (ctx) => {
            const e = top[ctx.dataIndex]
            return `${e.source} to ${e.target}: avg ${formatDuration(e.avg_hours)}, max ${formatDuration(e.max_hours)}, ${e.count} times`
          },
        },
      },
    },
    scales: {
      x: {
        ticks: { color: colors.muted, callback: (value) => formatDurationShort(value) },
        grid: { color: colors.rule },
        title: { display: true, text: 'Avg wait', color: colors.muted },
      },
      y: { ticks: { color: colors.ink2 }, grid: { display: false } },
    },
  }
  return (
    <div className="h-[260px]" role="img" aria-label="Bar chart of average wait per transition. The longest is the top row.">
      <Bar data={data} options={options} />
    </div>
  )
}

// ---- Additional TanStack Charts ------------------------------------------
// Every series below is aggregated from the same API payload the existing
// charts use; nothing is fabricated or fetched separately.

export function IncomingWaitChart({ dfg }) {
  const data = useMemo(() => {
    const acc = {}
    for (const e of dfg?.edges ?? []) {
      const cur = acc[e.target] ?? { sum: 0, n: 0 }
      cur.sum += e.avg_hours * e.count
      cur.n += e.count
      acc[e.target] = cur
    }
    return Object.entries(acc)
      .map(([activity, v]) => ({ activity, avgWait: Math.round((v.sum / v.n) * 100) / 100 }))
      .sort((a, b) => b.avgWait - a.avgWait)
      .slice(0, 10)
  }, [dfg])
  const definition = useMemo(
    () =>
      barDefinition(data, 'activity', 'avgWait', 'Activity', 'Avg incoming wait', 'incoming-wait', token('--color-accent'), formatDurationShort),
    [data],
  )
  return <Chart definition={definition} height={260} ariaLabel="Average incoming wait by activity" />
}

export function CaseStartsChart({ cases }) {
  const data = useMemo(() => {
    const counts = new Map()
    for (const c of cases ?? []) {
      const day = String(c.start).slice(0, 10)
      counts.set(day, (counts.get(day) ?? 0) + 1)
    }
    return [...counts.entries()].sort().map(([day, count]) => ({ day, count }))
  }, [cases])
  const definition = useMemo(
    () =>
      defineChart({
        marks: [
          areaY(data, {
            id: 'case-starts',
            x: 'day',
            y: 'count',
            fill: token('--color-accent'),
            fillOpacity: 0.35,
            stroke: token('--color-accent'),
            strokeWidth: 2,
          }),
        ],
        scales: {
          x: { scale: () => scaleBand().padding(0.1), axis: { label: 'Case start day' } },
          y: { scale: scaleLinear, nice: true, grid: true, axis: { label: 'Cases started' } },
        },
        tooltip,
      }),
    [data],
  )
  return <Chart definition={definition} height={260} ariaLabel="Cases started per day" />
}

// Flow preview of a single case (hover preview in the Cases table):
// activity boxes joined by arrows on a canvas, in the same visual
// language as the Discovered process diagram (rounded nodes, accent
// start, violet end, muted arrowed edges).
const PATH_MAX_STEPS = 9
const PATH_FONT = '12.5px Inter, ui-sans-serif, system-ui, sans-serif'
const PATH_LINE_HEIGHT = 15
const PATH_GAP = 20

let pathMeasureCtx = null

function wrapPathLabel(label, maxWidth) {
  if (!pathMeasureCtx) pathMeasureCtx = document.createElement('canvas').getContext('2d')
  const ctx = pathMeasureCtx
  ctx.font = PATH_FONT
  const words = String(label).split(/\s+/).filter(Boolean)
  const lines = []
  let line = ''
  for (const word of words) {
    const next = line ? `${line} ${word}` : word
    if (!line || ctx.measureText(next).width <= maxWidth) line = next
    else {
      lines.push(line)
      line = word
    }
  }
  if (line) lines.push(line)
  if (!lines.length) lines.push('')
  // Trim a single word wider than the box so it cannot paint outside.
  return lines.map((l) => {
    if (ctx.measureText(l).width <= maxWidth) return l
    let cut = l
    while (cut.length > 1 && ctx.measureText(`${cut}…`).width > maxWidth) cut = cut.slice(0, -1)
    return `${cut}…`
  })
}

function pathSteps(activities) {
  const list = activities ?? []
  if (list.length <= PATH_MAX_STEPS) return list.map((label) => ({ type: 'node', label }))
  const hidden = list.length - 8
  return [
    ...list.slice(0, 4).map((label) => ({ type: 'node', label })),
    { type: 'more', label: `${hidden} more step${hidden === 1 ? '' : 's'}` },
    ...list.slice(-4).map((label) => ({ type: 'node', label })),
  ]
}

function layoutCasePath(activities, width) {
  const W = Math.max(200, Math.round(width))
  const pad = 8
  const nodeW = Math.min(300, W - pad * 2)
  const nodeX = Math.round((W - nodeW) / 2)
  let y = pad
  const rows = pathSteps(activities).map((step) => {
    if (step.type === 'more') {
      const w = Math.min(190, nodeW - 72)
      const row = { type: 'more', label: step.label, x: (W - w) / 2, y, w, h: 24, cx: W / 2 }
      y += row.h + PATH_GAP
      return row
    }
    const lines = wrapPathLabel(step.label, nodeW - 28)
    const h = Math.max(38, lines.length * PATH_LINE_HEIGHT + 20)
    const row = { type: 'node', label: step.label, lines, x: nodeX, y, w: nodeW, h, cx: W / 2 }
    y += h + PATH_GAP
    return row
  })
  return { width: W, height: rows.length ? y - PATH_GAP + pad : 56, rows }
}

function roundRectPath(ctx, x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2)
  ctx.beginPath()
  ctx.moveTo(x + rr, y)
  ctx.arcTo(x + w, y, x + w, y + h, rr)
  ctx.arcTo(x + w, y + h, x, y + h, rr)
  ctx.arcTo(x, y + h, x, y, rr)
  ctx.arcTo(x, y, x + w, y, rr)
  ctx.closePath()
}

function drawCasePath(canvas, layout) {
  const { width: W, height: H, rows } = layout
  const dpr = Math.min(window.devicePixelRatio || 1, 2)
  canvas.width = Math.round(W * dpr)
  canvas.height = Math.round(H * dpr)
  canvas.style.height = `${H}px`
  const ctx = canvas.getContext('2d')
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  ctx.clearRect(0, 0, W, H)

  const colors = {
    paper3: token('--color-paper-3'),
    rule: token('--color-rule'),
    ink: token('--color-ink'),
    muted: token('--color-muted'),
    accent: token('--color-accent'),
    accent2: token('--color-accent-2'),
  }

  // Connectors with triangle arrowheads, painted behind the boxes.
  ctx.strokeStyle = colors.muted
  ctx.fillStyle = colors.muted
  ctx.lineWidth = 1.6
  for (let i = 0; i < rows.length - 1; i++) {
    const from = rows[i]
    const to = rows[i + 1]
    const x = from.cx
    const y1 = from.y + from.h
    const y2 = to.y
    const head = 7
    ctx.beginPath()
    ctx.moveTo(x, y1)
    ctx.lineTo(x, y2 - head + 1)
    ctx.stroke()
    ctx.beginPath()
    ctx.moveTo(x, y2)
    ctx.lineTo(x - 4.5, y2 - head)
    ctx.lineTo(x + 4.5, y2 - head)
    ctx.closePath()
    ctx.fill()
  }

  rows.forEach((row, i) => {
    if (row.type === 'more') {
      ctx.save()
      ctx.setLineDash([3, 3])
      ctx.strokeStyle = colors.rule
      ctx.lineWidth = 1
      roundRectPath(ctx, row.x + 0.5, row.y + 0.5, row.w - 1, row.h - 1, 12)
      ctx.stroke()
      ctx.restore()
      ctx.font = '500 11px Inter, ui-sans-serif, system-ui, sans-serif'
      ctx.fillStyle = colors.muted
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.fillText(`… ${row.label}`, row.cx, row.y + row.h / 2 + 0.5)
      return
    }
    const first = i === 0
    const last = i === rows.length - 1
    roundRectPath(ctx, row.x + 1, row.y + 1, row.w - 2, row.h - 2, 8)
    ctx.fillStyle = colors.paper3
    ctx.fill()
    ctx.lineWidth = first || last ? 2.5 : 1.5
    ctx.strokeStyle = first ? colors.accent : last ? colors.accent2 : colors.rule
    ctx.stroke()

    ctx.font = PATH_FONT
    ctx.fillStyle = colors.ink
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    const total = row.lines.length * PATH_LINE_HEIGHT
    const start = row.y + row.h / 2 - total / 2 + PATH_LINE_HEIGHT / 2
    row.lines.forEach((line, j) => {
      ctx.fillText(line, row.cx, start + j * PATH_LINE_HEIGHT)
    })
  })
}

export function CasePathChart({ activities, ariaLabel = 'Case path, activities in order' }) {
  const wrapRef = useRef(null)
  const canvasRef = useRef(null)
  const initialLayout = useMemo(() => {
    const vw = typeof window === 'undefined' ? 520 : window.innerWidth
    const outer = Math.min(520, vw * 0.92)
    return layoutCasePath(activities, Math.max(200, Math.floor(outer - 34)))
  }, [activities])

  useLayoutEffect(() => {
    const canvas = canvasRef.current
    const wrap = wrapRef.current
    if (!canvas || !wrap) return undefined
    let cancelled = false
    const render = () => {
      if (cancelled) return
      const width = Math.max(200, Math.floor(wrap.clientWidth || initialLayout.width))
      drawCasePath(canvas, layoutCasePath(activities, width))
    }
    render()
    // Re-measure once the web font has loaded, otherwise the first
    // hover after page load could wrap against fallback metrics.
    document.fonts?.ready.then(render).catch(() => {})
    let observer
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(render)
      observer.observe(wrap)
    }
    return () => {
      cancelled = true
      observer?.disconnect()
    }
  }, [activities, initialLayout])

  return (
    <div ref={wrapRef} className="w-full">
      <canvas
        ref={canvasRef}
        role="img"
        aria-label={ariaLabel}
        className="block w-full"
        style={{ height: `${initialLayout.height}px` }}
      />
    </div>
  )
}

export function DurationEventsChart({ cases }) {
  const definition = useMemo(
    () =>
      defineChart({
        marks: [
          dot(cases ?? [], {
            id: 'duration-events',
            x: 'duration_hours',
            y: 'events',
            // No stroke: the canvas renderer strokes every dot after
            // filling, so a dark outline ring on tens of thousands of
            // overplotted dots paints over neighbouring fills and the
            // dense areas read as black. Small translucent dots let
            // density accumulate in the accent colour instead.
            fill: token('--color-accent'),
            fillOpacity: 0.5,
            r: 3.5,
          }),
        ],
        scales: {
          x: { scale: scaleLinear, nice: true, grid: true, axis: { label: 'Duration', ticks: { format: formatDurationShort } } },
          y: { scale: scaleLinear, nice: true, grid: true, axis: { label: 'Events per case' } },
        },
        tooltip: { use: tooltip, items: [{ channel: 'x', text: (point) => formatDuration(point.xValue) }] },
      }),
    [cases],
  )
  return <Chart definition={definition} height={260} ariaLabel="Case duration versus events per case" />
}

export function DurationBoxChart({ cases }) {
  const data = useMemo(
    () =>
      (cases ?? []).map((c) => ({
        path: c.is_variant ? 'Variant' : 'Main path',
        duration_hours: c.duration_hours,
      })),
    [cases],
  )
  const definition = useMemo(
    () =>
      defineChart({
        marks: [
          boxY(data, {
            id: 'duration-box',
            x: 'path',
            y: 'duration_hours',
            fill: token('--color-accent'),
            fillOpacity: 0.35,
            stroke: token('--color-accent'),
          }),
        ],
        scales: {
          x: { scale: () => scaleBand().padding(0.35) },
          y: { scale: scaleLinear, nice: true, grid: true, axis: { label: 'Duration', ticks: { format: formatDurationShort } } },
        },
        tooltip: {
          use: tooltip,
          items: [{
            channel: 'y',
            text: (point) => {
              const { y1Value: lo, y2Value: hi } = point
              if (typeof lo === 'number' && typeof hi === 'number' && lo !== hi) {
                return `${formatDuration(lo)}–${formatDuration(hi)}`
              }
              return formatDuration(point.yValue ?? point.datum?.duration_hours)
            },
          }],
        },
      }),
    [data],
  )
  return <Chart definition={definition} height={260} ariaLabel="Case duration distribution by path type" />
}

