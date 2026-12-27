import { useId, useState } from 'react'
import { Info } from 'lucide-react'
import Panel from './Panel'
import { CATALOG_BY_ID, renderChart } from '../chartCatalog'

// Accessible "why this chart" affordance: an icon button with a visible
// tooltip on hover/focus and a descriptive aria-label.
export function ChartWhy({ reason }) {
  const [open, setOpen] = useState(false)
  const tooltipId = useId()
  const text = typeof reason === 'string' && reason.trim() ? reason.trim() : 'Shown for this log.'
  return (
    <span
      className="relative inline-flex"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
      onKeyDown={(e) => {
        if (e.key === 'Escape') setOpen(false)
      }}
    >
      <button
        type="button"
        aria-label={`Why this chart: ${text}`}
        aria-expanded={open}
        aria-describedby={open ? tooltipId : undefined}
        onClick={() => setOpen((v) => !v)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        className="inline-flex h-8 w-8 items-center justify-center rounded-card border border-rule bg-paper text-muted hover:border-accent hover:text-accent"
      >
        <Info className="h-4 w-4" aria-hidden />
      </button>
      {open && (
        <span
          role="tooltip"
          id={tooltipId}
          className="absolute top-full right-0 z-30 mt-1.5 block w-64 rounded-card border border-rule bg-paper-3 px-3 py-2 text-xs leading-relaxed text-ink-2 shadow-xl"
        >
          {text}
        </span>
      )}
    </span>
  )
}

const SPAN_CLASS = {
  full: 'md:col-span-2 xl:col-span-6',
  half: 'md:col-span-1 xl:col-span-3',
  third: 'md:col-span-1 xl:col-span-2',
}

// Grid of plan-selected charts, each wrapped in a Panel with its catalog
// title/subtitle and a "why this chart" tooltip. Each item carries
// data-chart-id so tests and styling can target it.
export default function PlanCharts({ charts, data }) {
  if (!Array.isArray(charts) || charts.length === 0) return null
  return (
    <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-6">
      {charts.map((chart) => {
        const catalog = CATALOG_BY_ID[chart.id]
        if (!catalog) return null
        return (
          <div
            key={chart.id}
            data-chart-id={chart.id}
            className={SPAN_CLASS[chart.size] ?? SPAN_CLASS.half}
          >
            <Panel
              title={catalog.label}
              subtitle={catalog.subtitle}
              actions={<ChartWhy reason={chart.reason} />}
              className="h-full"
            >
              {renderChart(chart.id, data)}
            </Panel>
          </div>
        )
      })}
    </div>
  )
}
