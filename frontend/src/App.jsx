import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AnimatePresence, motion } from 'framer-motion'
import gsap from 'gsap'
import {
  AlertTriangle,
  ArrowRight,
  Check,
  ChevronDown,
  ChevronUp,
  FileUp,
  History,
  Link2,
  RefreshCw,
  Settings,
  Sparkles,
  X,
} from 'lucide-react'
import {
  cancelAiJob,
  clearHistory,
  fetchAiJob,
  fetchAiStatus,
  fetchHealth,
  fetchHistory,
  fetchSample,
  loadHistoryItem,
  startAiPlan,
} from './api'
import { CATALOG_BY_ID, CHART_IDS, DEFAULT_CHART_PLAN, renderChart } from './chartCatalog'
import { formatDuration } from './duration'
import {
  ActivityFrequencyChart,
  BottleneckChart,
  CaseDurationChart,
  CasePathChart,
  CaseStartsChart,
  DurationBoxChart,
  DurationEventsChart,
  IncomingWaitChart,
} from './components/Charts'
import AiInsightsPanel from './components/AiInsightsPanel'
import AskPanel from './components/AskPanel'
import ImportWizard from './components/ImportWizard'
import Panel from './components/Panel'
import PlanCharts, { ChartWhy } from './components/PlanCharts'
import ProcessDiagram from './components/ProcessDiagram'
import SettingsView from './components/SettingsView'
import { factToDiagramRefs } from './components/processGraph'

const fadeUp = {
  initial: { opacity: 0, y: 10 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -6 },
}

const DASHBOARD_VIEW_KEY = 'pm.dashboardView'
const JOB_POLL_MS = 500
// Case highlights can reveal rows beyond the first batch, up to this many
// case rows, so opening a highlight on a large log stays bounded.
const MAX_HIGHLIGHT_CASES = 5000

function readDashboardView() {
  try {
    const stored = window.localStorage.getItem(DASHBOARD_VIEW_KEY)
    return stored === 'classic' ? 'classic' : 'ai'
  } catch {
    return 'ai'
  }
}

function writeDashboardView(value) {
  try {
    window.localStorage.setItem(DASHBOARD_VIEW_KEY, value)
  } catch {
    // Storage unavailable: the toggle still works for this session.
  }
}

function isActiveJobState(state) {
  return state === 'queued' || state === 'running'
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function prefersReducedMotion() {
  return (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches
  )
}

function scrollIntoViewSafe(el) {
  if (!el || typeof el.scrollIntoView !== 'function') return
  el.scrollIntoView({
    behavior: prefersReducedMotion() ? 'auto' : 'smooth',
    block: 'center',
    inline: 'nearest',
  })
}

// Each imported upload has a UUID (assigned by the API, kept stable for
// the same file+mapping). It lives in ?upload=<uuid> so the current
// analysis can be bookmarked/shared and reopened from the API cache.
function syncUploadParam(id) {
  const url = new URL(window.location.href)
  if (id) url.searchParams.set('upload', id)
  else url.searchParams.delete('upload')
  window.history.replaceState(null, '', url)
}

function uploadLink(id) {
  const url = new URL(window.location.href)
  url.searchParams.set('upload', id)
  url.searchParams.delete('view')
  return url.toString()
}

// Settings is a view (not a route): ?view=settings keeps ?upload= intact.
function syncViewParam(view) {
  const url = new URL(window.location.href)
  if (view === 'settings') url.searchParams.set('view', 'settings')
  else url.searchParams.delete('view')
  window.history.replaceState(null, '', url)
}

// Graphical path preview for one case: the vertical canvas chart from
// Charts.jsx (CasePathChart), shown in a popover while hovering the
// case row (instead of the browser's plain-text title tooltip).
function CasePathTooltip({ tip }) {
  const ref = useRef(null)
  const [pos, setPos] = useState(null)
  const tipKey = tip ? `${tip.case.case_id}:${tip.x}:${tip.y}` : null

  // Measure the rendered popover and clamp it inside the viewport, so
  // tall paths near a screen edge stay fully readable.
  useLayoutEffect(() => {
    const el = ref.current
    if (!tip || !el) {
      setPos(null)
      return
    }
    const gap = 14
    const margin = 8
    const { width, height } = el.getBoundingClientRect()
    const vw = window.innerWidth
    const vh = window.innerHeight
    const above = tip.y - gap - height
    const belowTop = tip.y + gap
    let top
    if (above >= margin) top = above
    else if (belowTop + height <= vh - margin) top = belowTop
    else top = Math.max(margin, Math.min(vh - margin - height, tip.y - height / 2))
    const left = Math.max(margin, Math.min(vw - margin - width, tip.x - width / 2))
    setPos({ key: tipKey, left, top })
  }, [tip, tipKey])

  if (!tip) return null
  const { case: c } = tip
  const ready = pos?.key === tipKey
  return (
    <div
      ref={ref}
      role="tooltip"
      className="pointer-events-none fixed z-50 w-[520px] max-w-[92vw] rounded-card border border-rule bg-paper-2 px-4 py-3 shadow-2xl"
      style={{
        left: pos?.left ?? 0,
        top: pos?.top ?? 0,
        visibility: ready ? 'visible' : 'hidden',
      }}
    >
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm">
        <span className="font-outlier font-bold text-ink">{c.case_id}</span>
        <span className="border-l border-rule pl-2 text-muted">{c.events} events</span>
        <span className="border-l border-rule pl-2 text-muted">{formatDuration(c.duration_hours)}</span>
        <span className="border-l border-rule pl-2 text-muted">
          {c.is_variant ? 'Variant' : 'Main path'}
        </span>
      </div>
      <div className="mt-1">
        <CasePathChart
          activities={c.activities}
          ariaLabel={`Path for ${c.case_id}: ${c.activities.join(' to ')}`}
        />
      </div>
    </div>
  )
}

function LegendChip({ swatch, label }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-pill border border-rule px-2.5 py-1 text-xs font-medium text-muted">
      <span className="h-2 w-2 rounded-pill" style={{ background: swatch }} aria-hidden />
      {label}
    </span>
  )
}

// The bottleneck figure counts up when new data arrives. It renders at its
// final value by default, so the page reads correctly with scripting off,
// and it stays still under reduced motion.
function AnimatedFigure({ value }) {
  const ref = useRef(null)

  useEffect(() => {
    const el = ref.current
    if (!el) return
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      el.textContent = formatDuration(value)
      return undefined
    }
    const state = { v: 0 }
    const tween = gsap.to(state, {
      v: value,
      duration: 0.7,
      ease: 'power2.out',
      onUpdate: () => {
        el.textContent = formatDuration(state.v)
      },
      onComplete: () => {
        el.textContent = formatDuration(value)
      },
    })
    return () => tween.kill()
  }, [value])

  return (
    <span ref={ref} className="num">
      {formatDuration(value)}
    </span>
  )
}

function Skeleton() {
  return (
    <div className="space-y-6" aria-label="Loading">
      <div className="motion-safe:animate-pulse rounded-card border border-rule bg-paper-2 px-5 py-4">
        <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i}>
              <div className="h-3 w-16 rounded bg-paper-3" />
              <div className="mt-2 h-7 w-20 rounded bg-paper-3" />
            </div>
          ))}
        </div>
      </div>
      <div className="motion-safe:animate-pulse rounded-card border border-rule bg-paper-2 p-5">
        <div className="h-4 w-48 rounded bg-paper-3" />
        <div className="mt-4 h-96 rounded-card bg-paper-3/60" />
      </div>
    </div>
  )
}

// ---- Dashboard building blocks (shared by Classic and AI views) -----------

function ProcessPanel({ data, diagramKey, diagramProps }) {
  return (
    <Panel
      title="Discovered process"
      subtitle="Directly-follows graph. Edge labels give the count and the average wait."
      actions={
        <div className="flex flex-wrap gap-1.5">
          <LegendChip swatch="var(--color-accent)" label="Start" />
          <LegendChip swatch="var(--color-accent-2)" label="End" />
          <LegendChip swatch="var(--color-accent)" label="Bottleneck transition" />
        </div>
      }
    >
      <ProcessDiagram key={diagramKey} dfg={data.dfg} {...diagramProps} />
      <dl className="mt-5 flex flex-wrap gap-x-10 gap-y-3">
        <div className="flex items-baseline gap-2">
          <dd className="num text-base font-bold text-ink">{data.dfg.nodes.length}</dd>
          <dt className="text-sm text-muted">activities</dt>
        </div>
        <div className="flex items-baseline gap-2">
          <dd className="num text-base font-bold text-ink">{data.dfg.edges.length}</dd>
          <dt className="text-sm text-muted">transitions</dt>
        </div>
        <div className="flex items-baseline gap-2">
          <dt className="text-sm text-muted">starts at</dt>
          <dd className="text-sm font-medium text-ink">
            {Object.keys(data.dfg.start_activities).join(', ')}
          </dd>
        </div>
        <div className="flex items-baseline gap-2">
          <dt className="text-sm text-muted">ends at</dt>
          <dd className="text-sm font-medium text-ink">
            {Object.keys(data.dfg.end_activities).join(', ')}
          </dd>
        </div>
      </dl>
      <p className="mt-4 border-t border-rule pt-4 text-sm text-muted">
        Inductive tree:{' '}
        <code className="font-outlier break-all text-ink-2">{data.process_tree}</code>
      </p>
    </Panel>
  )
}

function StatStrip({ stats }) {
  return (
    <motion.section
      layout
      {...fadeUp}
      transition={{ duration: 0.3, ease: 'easeOut' }}
      aria-label="Summary figures"
      className="overflow-hidden rounded-card border border-rule bg-rule"
    >
      <dl className="grid grid-cols-2 gap-px md:grid-cols-3 xl:grid-cols-6">
        {stats.map((s) => (
          <div key={s.label} className="bg-paper-2 px-5 py-4">
            <dt className="text-sm text-muted">{s.label}</dt>
            <dd className="num mt-1 text-2xl font-bold whitespace-nowrap text-ink">
              {s.value}
            </dd>
            {s.hint && <dd className="mt-1 truncate text-xs text-muted">{s.hint}</dd>}
          </div>
        ))}
      </dl>
    </motion.section>
  )
}

function VariantsPanel({ variants, highlightedVariant, registerVariantRow }) {
  return (
    <Panel title="Process variants" subtitle="Distinct paths cases take" className="min-w-0">
      <div className="overflow-x-auto">
        <table className="w-full text-left">
          <thead>
            <tr className="border-b border-rule text-sm text-muted">
              <th className="pb-3 pr-3 font-medium whitespace-nowrap">Path</th>
              <th className="pb-3 pr-3 font-medium whitespace-nowrap">Cases</th>
              <th className="pb-3 font-medium whitespace-nowrap">Share</th>
            </tr>
          </thead>
          <tbody>
            {variants.map((v, i) => {
              const active = highlightedVariant === i
              return (
                <motion.tr
                  key={v.activities.join('>')}
                  ref={(el) => registerVariantRow?.(i, el)}
                  data-variant-index={i}
                  aria-current={active ? 'true' : undefined}
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  transition={{ delay: i * 0.06, duration: 0.25 }}
                  className={`border-b border-rule align-top last:border-0 ${
                    active ? 'bg-paper-3 outline outline-2 outline-accent' : ''
                  }`}
                >
                  <td className="py-3 pr-3">
                    <span className="flex flex-wrap items-center gap-1">
                      {v.activities.map((a, j) => (
                        <span key={j} className="inline-flex items-center gap-1">
                          <span className="rounded-card border border-rule bg-paper px-2 py-0.5 text-xs font-medium whitespace-nowrap text-ink-2">
                            {a}
                          </span>
                          {j < v.activities.length - 1 && (
                            <ArrowRight className="h-3 w-3 text-muted" aria-hidden />
                          )}
                        </span>
                      ))}
                    </span>
                  </td>
                  <td className="num py-3 pr-3 text-sm whitespace-nowrap text-ink">
                    {v.count}
                    <span className="ml-2 font-outlier text-xs text-muted">
                      {v.cases.slice(0, 8).join(', ')}
                      {v.cases.length > 8 ? ` +${v.cases.length - 8} more` : ''}
                    </span>
                  </td>
                  <td className="num py-3 text-sm whitespace-nowrap text-ink">
                    {v.share}%
                    <span className="mt-2 block h-1 w-24 overflow-hidden rounded-pill bg-paper-3">
                      <motion.span
                        className={`block h-full w-full origin-left ${i === 0 ? 'bg-accent' : 'bg-muted'}`}
                        initial={{ scaleX: 0 }}
                        animate={{ scaleX: v.share / 100 }}
                        transition={{ duration: 0.6, delay: 0.1 + i * 0.06, ease: 'easeOut' }}
                      />
                    </span>
                  </td>
                </motion.tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  )
}

function CasesPanel({
  cases,
  attributes,
  maxCaseHours,
  visibleCaseCount,
  onShowMore,
  highlightedCaseSet,
  registerCaseRow,
  onRowEnter,
  onRowLeave,
}) {
  return (
    <Panel
      title="Cases"
      subtitle={`Showing ${Math.min(visibleCaseCount, cases.length)} of ${cases.length} cases. Hover to see its path.`}
      className="min-w-0"
    >
      <div className="overflow-x-auto">
        <table className="w-full text-left">
          <thead>
            <tr className="border-b border-rule text-sm text-muted">
              <th className="pb-3 pr-3 font-medium whitespace-nowrap">Case</th>
              <th className="pb-3 pr-3 font-medium whitespace-nowrap">Events</th>
              <th className="pb-3 pr-3 font-medium whitespace-nowrap">Duration</th>
              <th className="pb-3 pr-3 font-medium whitespace-nowrap">Path</th>
              {attributes?.length > 0 && (
                <th className="pb-3 font-medium whitespace-nowrap">Attributes</th>
              )}
            </tr>
          </thead>
          <tbody>
            {cases.slice(0, visibleCaseCount).map((c) => {
              const active = highlightedCaseSet?.has(c.case_id) ?? false
              return (
                <motion.tr
                  key={c.case_id}
                  ref={(el) => registerCaseRow?.(c.case_id, el)}
                  data-case-id={c.case_id}
                  aria-current={active ? 'true' : undefined}
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  transition={{ duration: 0.25 }}
                  className={`border-b border-rule transition-colors last:border-0 hover:bg-paper-3 ${
                    active ? 'bg-paper-3 outline outline-1 outline-accent' : ''
                  }`}
                  onMouseEnter={(e) => onRowEnter?.(c, e)}
                  onMouseLeave={() => onRowLeave?.()}
                >
                  <td className="py-3 pr-3 font-outlier text-sm font-bold whitespace-nowrap text-ink">
                    {c.case_id}
                  </td>
                  <td className="num py-3 pr-3 text-sm whitespace-nowrap text-ink-2">
                    {c.events}
                  </td>
                  <td className="py-3 pr-3">
                    <span className="flex items-center gap-2">
                      <span className="num text-sm font-medium whitespace-nowrap text-ink">
                        {formatDuration(c.duration_hours)}
                      </span>
                      <span className="h-1 w-16 overflow-hidden rounded-pill bg-paper-3" aria-hidden>
                        <span
                          className={`block h-full w-full origin-left ${c.is_variant ? 'bg-muted' : 'bg-accent'}`}
                          style={{
                            transform: `scaleX(${Math.max(
                              0.04,
                              c.duration_hours / (maxCaseHours || 1),
                            )})`,
                          }}
                        />
                      </span>
                    </span>
                  </td>
                  <td className="py-3">
                    <span
                      className={`inline-flex items-center rounded-pill border px-2.5 py-1 text-xs font-medium whitespace-nowrap ${
                        c.is_variant
                          ? 'border-rule text-muted'
                          : 'border-accent text-accent-2'
                      }`}
                    >
                      {c.is_variant ? 'Variant' : 'Main path'}
                    </span>
                  </td>
                  {attributes?.length > 0 && (
                    <td className="max-w-56 py-3 text-xs text-muted">
                      {Object.entries(c.attributes ?? {})
                        .map(([k, v]) => `${k}: ${v}`)
                        .join(', ') || '—'}
                    </td>
                  )}
                </motion.tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {visibleCaseCount < cases.length && (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={onShowMore}
            className="inline-flex h-10 items-center rounded-card border border-rule px-4 text-sm font-medium whitespace-nowrap text-ink hover:border-accent"
          >
            Show 100 more cases
          </button>
          <span className="text-sm text-muted">
            {visibleCaseCount} of {cases.length} cases rendered (batches keep the page responsive
            on large logs)
          </span>
        </div>
      )}
    </Panel>
  )
}

export default function App() {
  const [view, setView] = useState(() =>
    new URLSearchParams(window.location.search).get('view') === 'settings'
      ? 'settings'
      : 'dashboard',
  )
  const [dashboardView, setDashboardView] = useState(readDashboardView)
  const [upload, setUpload] = useState(null)
  const [sourceName, setSourceName] = useState('Sample e-commerce log')
  const [dragging, setDragging] = useState(false)
  const [wizardOpen, setWizardOpen] = useState(false)
  const [wizardFile, setWizardFile] = useState(null)
  // Incremental rendering for the cases table: mounting tens of
  // thousands of animated rows at once exhausts browser memory, so
  // rows are added to the DOM in batches on demand instead.
  const [visibleCaseCount, setVisibleCaseCount] = useState(100)
  const [caseTip, setCaseTip] = useState(null)
  // Recently imported files (served from the API cache): reopening one
  // restores its analysis without re-processing the upload.
  const [historyOpen, setHistoryOpen] = useState(false)
  const [historyItems, setHistoryItems] = useState([])
  const [historyLoading, setHistoryLoading] = useState(false)
  const [historyError, setHistoryError] = useState(null)
  const [historyLoadingId, setHistoryLoadingId] = useState(null)
  const [bookmarkError, setBookmarkError] = useState(null)
  const [copiedId, setCopiedId] = useState(null)

  // AI plan lifecycle (AI view only).
  const [aiStatus, setAiStatus] = useState(null)
  const [planJob, setPlanJob] = useState(null)
  const [planError, setPlanError] = useState(null)
  const [moreChartsOpen, setMoreChartsOpen] = useState(false)
  const [askPrefill, setAskPrefill] = useState(null)

  // Cross-panel highlight targets (insight cards, citations, diagram refs).
  const [diagramHighlight, setDiagramHighlight] = useState(null)
  const [highlightedVariant, setHighlightedVariant] = useState(null)
  const [highlightedCases, setHighlightedCases] = useState([])

  const planTokenRef = useRef(0)
  const activeJobIdRef = useRef(null)
  const currentAnalysisIdRef = useRef(null)
  const highlightNonceRef = useRef(0)
  const askPrefillSeqRef = useRef(0)
  const variantRowRefs = useRef(new Map())
  const caseRowRefs = useRef(new Map())
  const diagramPanelRef = useRef(null)
  const highlightTimerRef = useRef(null)
  const caseScrollRafRef = useRef(null)
  const variantsRef = useRef(null)
  const casesRef = useRef(null)

  const health = useQuery({ queryKey: ['health'], queryFn: fetchHealth })
  // The sample log never changes: fetch and analyse it once per session.
  const sample = useQuery({ queryKey: ['sample'], queryFn: fetchSample, staleTime: Infinity })

  async function refreshHistory() {
    setHistoryLoading(true)
    setHistoryError(null)
    try {
      const data = await fetchHistory()
      setHistoryItems(data.history ?? [])
    } catch (e) {
      setHistoryError(e.message)
    } finally {
      setHistoryLoading(false)
    }
  }

  useEffect(() => {
    refreshHistory()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Bookmarked/shared link (?upload=<uuid>): restore that upload from
  // the API cache on load. An expired link (e.g. after an API restart)
  // clears the parameter and explains itself instead of failing silently.
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get('upload')
    if (!id) return undefined
    let cancelled = false
    loadHistoryItem(id)
      .then((body) => {
        if (cancelled) return
        setUpload(body.analysis)
        setSourceName(body.import?.filename ?? 'Uploaded log')
        refreshHistory()
      })
      .catch(() => {
        if (cancelled) return
        setBookmarkError(
          'This upload link is no longer available — the API may have been restarted since it was created. Upload the file again to get a fresh link.',
        )
        syncUploadParam(null)
      })
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  async function openHistoryItem(item) {
    setHistoryLoadingId(item.id)
    setHistoryError(null)
    try {
      const body = await loadHistoryItem(item.id)
      setUpload(body.analysis)
      setSourceName(body.import?.filename ?? item.filename)
      setBookmarkError(null)
      syncUploadParam(item.id)
      setHistoryOpen(false)
    } catch (e) {
      setHistoryError(e.message)
    } finally {
      setHistoryLoadingId(null)
    }
  }

  async function clearUploadHistory() {
    setHistoryError(null)
    try {
      await clearHistory()
      setHistoryItems([])
    } catch (e) {
      setHistoryError(e.message)
    }
  }

  async function copyHistoryLink(item) {
    try {
      await navigator.clipboard.writeText(uploadLink(item.id))
      setCopiedId(item.id)
      setTimeout(() => setCopiedId((current) => (current === item.id ? null : current)), 2000)
    } catch {
      setHistoryError(
        'Could not copy the link — load the upload first and copy it from the address bar.',
      )
    }
  }

  const data = upload ?? sample.data
  const analysisId = data?.analysis_id ?? null
  const hasData = Boolean(data)
  variantsRef.current = data?.variants ?? null
  casesRef.current = data?.cases ?? null

  // A new analysis starts again from the first batch of case rows, and any
  // highlight aimed at the previous analysis's rows/diagram is cleared.
  useEffect(() => {
    setVisibleCaseCount(100)
    setCaseTip(null)
    setDiagramHighlight(null)
    setHighlightedVariant(null)
    setHighlightedCases([])
    if (highlightTimerRef.current) {
      clearTimeout(highlightTimerRef.current)
      highlightTimerRef.current = null
    }
    if (caseScrollRafRef.current) {
      cancelAnimationFrame(caseScrollRafRef.current)
      caseScrollRafRef.current = null
    }
  }, [data])

  // The path popover is fixed to the viewport point where the pointer
  // entered the row; dismiss it when the page or table scrolls away.
  useEffect(() => {
    if (!caseTip) return undefined
    const hide = () => setCaseTip(null)
    window.addEventListener('scroll', hide, true)
    window.addEventListener('resize', hide)
    return () => {
      window.removeEventListener('scroll', hide, true)
      window.removeEventListener('resize', hide)
    }
  }, [caseTip])

  // ---- AI status (refreshed whenever the dashboard is shown) --------------
  useEffect(() => {
    if (view !== 'dashboard') return undefined
    let cancelled = false
    fetchAiStatus()
      .then((body) => {
        if (!cancelled) setAiStatus(body && typeof body === 'object' ? body : null)
      })
      .catch(() => {
        // Status is best-effort; buttons fall back to "Configure AI".
      })
    return () => {
      cancelled = true
    }
  }, [view])

  // ---- Plan job lifecycle --------------------------------------------------
  const followPlanJob = useCallback(async (initialSnap, token) => {
    let snap = initialSnap
    setPlanJob(snap)
    if (!isActiveJobState(snap?.state)) {
      if (activeJobIdRef.current === snap?.job_id) activeJobIdRef.current = null
      return
    }
    activeJobIdRef.current = snap.job_id
    while (planTokenRef.current === token) {
      await sleep(JOB_POLL_MS)
      if (planTokenRef.current !== token) return
      try {
        snap = await fetchAiJob(snap.job_id)
      } catch (e) {
        if (planTokenRef.current !== token) return
        activeJobIdRef.current = null
        setPlanError(e?.message || 'Lost contact with the analysis job.')
        setPlanJob(null)
        return
      }
      if (planTokenRef.current !== token) return
      setPlanJob(snap)
      if (!isActiveJobState(snap?.state)) {
        if (activeJobIdRef.current === snap?.job_id) activeJobIdRef.current = null
        return
      }
    }
  }, [])

  const runPlan = useCallback(
    async (forAnalysisId, { force = false, auto = false, cancelJobId = null } = {}) => {
      if (!forAnalysisId) return
      // Invalidate any previous request/poll loop and cancel its job.
      planTokenRef.current += 1
      const token = planTokenRef.current
      const previousJobId = cancelJobId ?? activeJobIdRef.current
      activeJobIdRef.current = null
      setPlanError(null)
      setDiagramHighlight(null)
      setHighlightedVariant(null)
      setHighlightedCases([])
      setPlanJob({
        job_id: null,
        analysis_id: forAnalysisId,
        kind: 'plan',
        state: 'queued',
        step: 'Starting analysis…',
        trace: null,
        result: null,
      })
      if (previousJobId) {
        // Wait for the old job to be cancelled before starting a new one so
        // the backend's dedupe logic cannot hand back the job being cancelled.
        try {
          await cancelAiJob(previousJobId)
        } catch {
          // Best-effort: the new request below will report if it cannot start.
        }
        if (planTokenRef.current !== token) return
      }
      let snap
      try {
        snap = await startAiPlan(forAnalysisId, { force, auto })
      } catch (e) {
        if (planTokenRef.current !== token) return
        setPlanError(e?.message || 'Could not start the analysis. Check that the API is running.')
        setPlanJob(null)
        return
      }
      if (planTokenRef.current !== token) {
        // Stale reply: cancel it only when it belongs to another analysis
        // (quick re-asks of the same analysis may share a deduped job).
        if (
          snap?.job_id &&
          isActiveJobState(snap.state) &&
          snap.analysis_id &&
          currentAnalysisIdRef.current !== snap.analysis_id
        ) {
          cancelAiJob(snap.job_id).catch(() => {})
        }
        return
      }
      if (!snap || typeof snap !== 'object') {
        setPlanError('The API returned an empty job snapshot.')
        setPlanJob(null)
        return
      }
      await followPlanJob(snap, token)
    },
    [followPlanJob],
  )

  const cancelPlan = useCallback(async () => {
    const jobId = activeJobIdRef.current
    if (!jobId) return
    planTokenRef.current += 1
    const token = planTokenRef.current
    activeJobIdRef.current = null
    try {
      const snap = await cancelAiJob(jobId)
      if (planTokenRef.current !== token) return
      setPlanJob(
        snap && typeof snap === 'object' && snap.state
          ? snap
          : {
              job_id: jobId,
              analysis_id: currentAnalysisIdRef.current,
              kind: 'plan',
              state: 'cancelled',
              step: null,
              trace: null,
              result: null,
            },
      )
    } catch {
      if (planTokenRef.current !== token) return
      // Cancelling failed: resume following the job so the panel is not stuck.
      activeJobIdRef.current = jobId
      await followPlanJob(
        {
          job_id: jobId,
          analysis_id: currentAnalysisIdRef.current,
          kind: 'plan',
          state: 'running',
          step: 'Could not cancel — still running…',
          trace: null,
          result: null,
        },
        token,
      )
    }
  }, [followPlanJob])

  // Auto plan: when the AI view is active for an analysis, ask for the
  // plan with auto:true (the backend never calls a model unless AI and
  // auto-generation are both enabled; it returns a rule-based job instead).
  // Switching view/analysis cancels any running job and ignores stale replies.
  useEffect(() => {
    currentAnalysisIdRef.current = analysisId
    planTokenRef.current += 1
    const previousJobId = activeJobIdRef.current
    activeJobIdRef.current = null
    const wantsAutoPlan = view === 'dashboard' && dashboardView === 'ai' && hasData
    // When a new auto plan starts right away, runPlan cancels the previous
    // job itself (and waits for it); otherwise cancel it here.
    if (previousJobId && !(wantsAutoPlan && analysisId)) {
      cancelAiJob(previousJobId).catch(() => {})
    }
    setPlanJob(null)
    setPlanError(null)
    setMoreChartsOpen(false)
    setAskPrefill(null)
    if (highlightTimerRef.current) {
      clearTimeout(highlightTimerRef.current)
      highlightTimerRef.current = null
    }
    if (caseScrollRafRef.current) {
      cancelAnimationFrame(caseScrollRafRef.current)
      caseScrollRafRef.current = null
    }
    setDiagramHighlight(null)
    setHighlightedVariant(null)
    setHighlightedCases([])
    if (!wantsAutoPlan) return
    if (!analysisId) {
      setPlanError('Analysis id unavailable — restart the API to enable AI planning.')
      return
    }
    runPlan(analysisId, { auto: true, cancelJobId: previousJobId })
  }, [view, dashboardView, analysisId, hasData, runPlan])

  // Unmount: stop polling and cancel any running job best-effort.
  useEffect(
    () => () => {
      planTokenRef.current += 1
      currentAnalysisIdRef.current = null
      const jobId = activeJobIdRef.current
      activeJobIdRef.current = null
      if (jobId) cancelAiJob(jobId).catch(() => {})
      if (highlightTimerRef.current) {
        clearTimeout(highlightTimerRef.current)
        highlightTimerRef.current = null
      }
      if (caseScrollRafRef.current) {
        cancelAnimationFrame(caseScrollRafRef.current)
        caseScrollRafRef.current = null
      }
    },
    [],
  )

  // ---- Cross-panel highlights ---------------------------------------------
  const registerVariantRow = useCallback((index, el) => {
    if (el) variantRowRefs.current.set(index, el)
    else variantRowRefs.current.delete(index)
  }, [])

  const registerCaseRow = useCallback((caseId, el) => {
    if (el) caseRowRefs.current.set(caseId, el)
    else caseRowRefs.current.delete(caseId)
  }, [])

  const focusDiagramRefs = useCallback((refs) => {
    const clean = (Array.isArray(refs) ? refs : []).filter(
      (ref) =>
        typeof ref === 'string' &&
        (ref.startsWith('node:') || ref.startsWith('edge:')) &&
        ref.length > 5,
    )
    if (clean.length === 0) return
    if (highlightTimerRef.current) {
      clearTimeout(highlightTimerRef.current)
      highlightTimerRef.current = null
    }
    if (caseScrollRafRef.current) {
      cancelAnimationFrame(caseScrollRafRef.current)
      caseScrollRafRef.current = null
    }
    setHighlightedVariant(null)
    setHighlightedCases([])
    highlightNonceRef.current += 1
    setDiagramHighlight({ nonce: highlightNonceRef.current, refs: clean })
    scrollIntoViewSafe(diagramPanelRef.current)
  }, [])

  const selectFact = useCallback(
    (fact) => {
      if (!fact || typeof fact !== 'object') return
      const refs = fact.refs && typeof fact.refs === 'object' ? fact.refs : {}

      // Variant facts → scroll to and emphasise the matching variant row.
      const variantIndex = Number.isInteger(refs.variant_index) ? refs.variant_index : null
      if (variantIndex !== null) {
        const variants = variantsRef.current ?? []
        if (variantIndex < 0 || variantIndex >= variants.length) return
        if (highlightTimerRef.current) clearTimeout(highlightTimerRef.current)
        if (caseScrollRafRef.current) {
          cancelAnimationFrame(caseScrollRafRef.current)
          caseScrollRafRef.current = null
        }
        setHighlightedCases([])
        setDiagramHighlight(null)
        setHighlightedVariant(variantIndex)
        scrollIntoViewSafe(variantRowRefs.current.get(variantIndex))
        highlightTimerRef.current = setTimeout(() => {
          highlightTimerRef.current = null
          setHighlightedVariant(null)
        }, 3000)
        return
      }

      // Case facts (outliers, unfinished endings) → reveal and emphasise rows.
      const rawCaseIds =
        Array.isArray(refs.case_ids) && refs.case_ids.length > 0
          ? refs.case_ids
          : Array.isArray(refs.case_aliases)
            ? refs.case_aliases
            : []
      if (rawCaseIds.length > 0) {
        const cases = casesRef.current ?? []
        if (cases.length === 0) return
        const indexById = new Map(cases.map((c, i) => [c.case_id, i]))
        const matched = []
        const seenIds = new Set()
        for (const id of rawCaseIds) {
          const idx = indexById.get(id)
          if (idx === undefined || seenIds.has(id)) continue
          // Rows beyond MAX_HIGHLIGHT_CASES are left unrendered (cap).
          if (idx >= MAX_HIGHLIGHT_CASES) continue
          seenIds.add(id)
          matched.push({ id, idx })
        }
        if (matched.length === 0) return
        matched.sort((a, b) => a.idx - b.idx)
        const maxIdx = matched[matched.length - 1].idx
        if (highlightTimerRef.current) clearTimeout(highlightTimerRef.current)
        setHighlightedVariant(null)
        setDiagramHighlight(null)
        setVisibleCaseCount((n) => Math.max(n, Math.min(cases.length, maxIdx + 1)))
        setHighlightedCases(matched.map((m) => m.id))
        const firstId = matched[0].id
        if (caseScrollRafRef.current) cancelAnimationFrame(caseScrollRafRef.current)
        // Wait two frames so newly revealed rows are committed and their
        // refs registered before scrolling the first match into view.
        caseScrollRafRef.current = requestAnimationFrame(() => {
          caseScrollRafRef.current = requestAnimationFrame(() => {
            caseScrollRafRef.current = null
            scrollIntoViewSafe(caseRowRefs.current.get(firstId))
          })
        })
        highlightTimerRef.current = setTimeout(() => {
          highlightTimerRef.current = null
          setHighlightedCases([])
        }, 5000)
        return
      }

      // Diagram facts (wait_edge, rework, endings) → highlight on the diagram.
      const diagramRefs = factToDiagramRefs(fact)
      if (diagramRefs.length > 0) focusDiagramRefs(diagramRefs)
    },
    [focusDiagramRefs],
  )

  const handleAskQuestion = useCallback(
    (question) => {
      const text = typeof question === 'string' ? question.trim() : ''
      if (!text) return
      askPrefillSeqRef.current += 1
      // Tag the prefill with its analysis so a remounted AskPanel for another
      // log never picks up a stale follow-up question.
      setAskPrefill({ text, nonce: askPrefillSeqRef.current, analysisId })
    },
    [analysisId],
  )

  const highlightedCaseSet = useMemo(() => new Set(highlightedCases), [highlightedCases])

  const loading = sample.isLoading
  const error = sample.error
  const apiOnline = Boolean(health.data)

  const topBottleneck = data?.bottlenecks?.[0]
  const maxCase = data?.cases?.reduce(
    (m, c) => (c.duration_hours > (m?.duration_hours ?? -1) ? c : m),
    null,
  )
  const mainVariant = data?.variants?.[0]
  const bottleneckShare = topBottleneck && data.summary.avg_case_hours
    ? Math.round((topBottleneck.avg_hours / data.summary.avg_case_hours) * 100)
    : null

  // ---- Plan-derived chart layout ------------------------------------------
  // Ignore a job snapshot from a previous analysis during the one render
  // before the auto-plan effect clears it (analysis switches).
  const planJobForAnalysis =
    planJob && planJob.analysis_id && analysisId && planJob.analysis_id !== analysisId
      ? null
      : planJob
  const planResult =
    planJobForAnalysis?.state === 'done' && planJobForAnalysis.result
      ? planJobForAnalysis.result
      : null
  const plan = planResult?.plan ?? null

  const planCharts = useMemo(() => {
    if (!plan) return null
    const raw = Array.isArray(plan.charts) ? plan.charts : []
    const seen = new Set()
    const list = []
    raw.forEach((chart, index) => {
      if (!chart || typeof chart !== 'object') return
      const id = chart.id
      if (typeof id !== 'string' || !CATALOG_BY_ID[id] || seen.has(id)) return
      seen.add(id)
      const size =
        chart.size === 'full' || chart.size === 'half' || chart.size === 'third'
          ? chart.size
          : 'half'
      const reason =
        typeof chart.reason === 'string' && chart.reason.trim()
          ? chart.reason.trim()
          : `Useful when ${CATALOG_BY_ID[id].usefulWhen}.`
      const rank = Number.isFinite(Number(chart.rank)) ? Number(chart.rank) : index
      list.push({ id, size, reason, rank, order: index })
    })
    list.sort((a, b) => a.rank - b.rank || a.order - b.order)
    return list.map(({ id, size, reason }) => ({ id, size, reason }))
  }, [plan])

  // Before a plan arrives (loading, failed, cancelled) the AI view keeps the
  // full Classic chart set so the dashboard is never empty.
  const mainCharts = useMemo(() => {
    if (planCharts) return planCharts
    return DEFAULT_CHART_PLAN.map(({ id, size }) => ({
      id,
      size,
      reason: `Shown by default — useful when ${CATALOG_BY_ID[id].usefulWhen}.`,
    }))
  }, [planCharts])

  const moreCharts = useMemo(() => {
    if (!planCharts) return []
    const included = new Set(planCharts.map((chart) => chart.id))
    const reasons = new Map()
    const hidden = Array.isArray(plan?.hidden_charts) ? plan.hidden_charts : []
    for (const item of hidden) {
      if (!item || typeof item.id !== 'string') continue
      const reason =
        typeof item.reason === 'string' && item.reason.trim()
          ? item.reason.trim()
          : 'Not selected by the plan.'
      reasons.set(item.id, reason)
    }
    return CHART_IDS.filter((id) => !included.has(id)).map((id) => ({
      id,
      reason: reasons.get(id) ?? 'Not selected by the plan.',
    }))
  }, [planCharts, plan])

  function triggerExplicitPlan() {
    if (!analysisId) return
    runPlan(analysisId, { force: true, auto: false })
  }

  function openWizard(file) {
    setWizardFile(file ?? null)
    setWizardOpen(true)
  }

  function onDrop(e) {
    e.preventDefault()
    setDragging(false)
    openWizard(e.dataTransfer.files?.[0])
  }

  function onImported(analysis, meta) {
    setUpload(analysis)
    if (meta?.filename) setSourceName(meta.filename)
    if (meta?.history_id) syncUploadParam(meta.history_id)
    setBookmarkError(null)
    setWizardOpen(false)
    setWizardFile(null)
    refreshHistory()
  }

  function changeView(nextView) {
    setView(nextView)
    syncViewParam(nextView)
    window.scrollTo({ top: 0 })
  }

  function changeDashboardView(next) {
    if (next !== 'ai' && next !== 'classic') return
    if (next === dashboardView) return
    writeDashboardView(next)
    setDashboardView(next)
    if (highlightTimerRef.current) {
      clearTimeout(highlightTimerRef.current)
      highlightTimerRef.current = null
    }
    setDiagramHighlight(null)
    setHighlightedVariant(null)
    setHighlightedCases([])
  }

  // Keep the view in sync if the URL changes through browser navigation.
  useEffect(() => {
    const onPopState = () => {
      const next =
        new URLSearchParams(window.location.search).get('view') === 'settings'
          ? 'settings'
          : 'dashboard'
      setView(next)
    }
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  const stats = data
    ? [
        { label: 'Cases', value: data.summary.cases, hint: 'orders analysed' },
        { label: 'Events', value: data.summary.events, hint: 'across all cases' },
        { label: 'Activities', value: data.summary.activities, hint: 'distinct steps' },
        {
          label: 'Variants',
          value: data.summary.variants,
          hint: data.summary.variants > 1 ? 'paths through the process' : 'a single path',
        },
        { label: 'Avg case time', value: formatDuration(data.summary.avg_case_hours), hint: 'received to delivered' },
        {
          label: 'Longest case',
          value: formatDuration(data.summary.max_case_hours),
          hint: maxCase ? `case ${maxCase.case_id}` : '',
        },
      ]
    : []

  return (
    <div className="min-h-dvh bg-paper font-body text-ink">
      {/* Top bar: a plain wordmark, the dataset name and the API state */}
      <header className="sticky top-0 z-40 border-b border-rule bg-paper">
        <div className="container flex h-16 items-center justify-between gap-4">
          <div className="text-base font-bold whitespace-nowrap text-ink">Process Mining AI</div>

          <div className="flex items-center gap-4">
            <span className="hidden max-w-56 truncate text-sm text-muted md:inline">{sourceName}</span>
            <button
              type="button"
              onClick={() => changeView(view === 'settings' ? 'dashboard' : 'settings')}
              aria-label={view === 'settings' ? 'Back to dashboard' : 'Open settings'}
              aria-pressed={view === 'settings'}
              title={view === 'settings' ? 'Back to dashboard' : 'Settings'}
              className={`inline-flex h-9 w-9 items-center justify-center rounded-card border transition-colors ${
                view === 'settings'
                  ? 'border-accent text-accent'
                  : 'border-rule text-muted hover:border-accent hover:text-accent'
              }`}
            >
              <Settings className="h-4 w-4" aria-hidden />
            </button>
            <span
              role="status"
              className={`inline-flex items-center gap-2 rounded-pill border px-3 py-1.5 text-sm font-medium whitespace-nowrap ${
                apiOnline ? 'border-accent text-ink' : 'border-error text-error'
              }`}
            >
              <span className="relative flex h-2 w-2" aria-hidden>
                {apiOnline && (
                  <span className="motion-safe:animate-ping absolute inline-flex h-full w-full rounded-pill bg-accent opacity-60" />
                )}
                <span
                  className={`relative inline-flex h-2 w-2 rounded-pill ${apiOnline ? 'bg-accent' : 'bg-error'}`}
                />
              </span>
              {apiOnline ? 'API online' : 'API offline'}
            </span>
          </div>
        </div>
      </header>

      <main className="container space-y-6 py-8">
        {view === 'settings' ? (
          <SettingsView
            data={data ?? null}
            analysisId={data?.analysis_id ?? null}
            onBack={() => changeView('dashboard')}
          />
        ) : (
          <>
        {/* Title and data controls */}
        <section className="flex flex-wrap items-end justify-between gap-6">
          <div className="min-w-0">
            <h1>Understand how work actually flows.</h1>
            <p className="lead mt-3">
              PM4Py discovers the workflow, variants and bottlenecks in this event log.
            </p>
            <div
              role="group"
              aria-label="Dashboard view"
              className="mt-4 inline-flex items-center gap-1 rounded-card border border-rule bg-paper-2 p-1"
            >
              <button
                type="button"
                aria-pressed={dashboardView === 'ai'}
                onClick={() => changeDashboardView('ai')}
                className={`inline-flex h-8 items-center gap-1.5 rounded-card px-3 text-sm font-bold whitespace-nowrap ${
                  dashboardView === 'ai'
                    ? 'bg-accent text-accent-ink'
                    : 'text-muted hover:text-ink'
                }`}
              >
                <Sparkles className="h-3.5 w-3.5" aria-hidden />
                AI view
              </button>
              <button
                type="button"
                aria-pressed={dashboardView === 'classic'}
                onClick={() => changeDashboardView('classic')}
                className={`inline-flex h-8 items-center gap-1.5 rounded-card px-3 text-sm font-bold whitespace-nowrap ${
                  dashboardView === 'classic'
                    ? 'bg-accent text-accent-ink'
                    : 'text-muted hover:text-ink'
                }`}
              >
                Classic view
              </button>
            </div>
          </div>

          <div
            onDragOver={(e) => {
              e.preventDefault()
              setDragging(true)
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            className={`ml-auto p-1 ${
              dragging ? 'outline-2 outline-dashed outline-accent outline-offset-4' : ''
            }`}
          >
            <div className="flex flex-wrap items-center justify-end gap-2.5">
              <button
                type="button"
                onClick={() => {
                  // Cached by the query (staleTime: Infinity) — switching
                  // back to the sample does not fetch or analyse it again.
                  setUpload(null)
                  setSourceName('Sample e-commerce log')
                  syncUploadParam(null)
                }}
                disabled={sample.isFetching}
                className="inline-flex h-10 items-center gap-2 rounded-card bg-accent px-4 text-sm font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2 disabled:cursor-not-allowed disabled:opacity-60"
              >
                <RefreshCw
                  className={sample.isFetching ? 'h-4 w-4 motion-safe:animate-spin' : 'h-4 w-4'}
                  aria-hidden
                />
                Load sample data
              </button>
              <button
                type="button"
                onClick={() => openWizard()}
                className="inline-flex h-10 items-center gap-2 rounded-card border border-rule px-4 text-sm font-bold whitespace-nowrap text-ink hover:border-accent hover:text-accent"
              >
                <FileUp className="h-4 w-4" aria-hidden />
                {dragging ? 'Drop the file to start the import' : 'Upload event log'}
              </button>
              <button
                type="button"
                onClick={() => {
                  setHistoryOpen((v) => !v)
                  refreshHistory()
                }}
                aria-expanded={historyOpen}
                className="inline-flex h-10 items-center gap-2 rounded-card border border-rule px-4 text-sm font-bold whitespace-nowrap text-ink hover:border-accent hover:text-accent"
              >
                <History className="h-4 w-4" aria-hidden />
                History
                {historyItems.length > 0 && (
                  <span className="num inline-flex h-5 min-w-5 items-center justify-center rounded-pill bg-paper-3 px-1.5 text-xs font-bold text-ink">
                    {historyItems.length}
                  </span>
                )}
              </button>
            </div>
            <p className="mt-3 ml-auto max-w-sm text-right text-xs text-muted">
              CSV, Excel (.xlsx) or XES. Columns are mapped in the import wizard; dropping a file
              on this card also opens it. Re-uploading a file you already imported reuses the
              cached result.
            </p>
          </div>
        </section>

        {historyOpen && (
          <Panel
            title="Recent uploads"
            subtitle="Cached imports — reopening one restores its data without re-processing the file. Use a row's link button to copy a bookmarkable URL (?upload=<uuid>)."
            actions={
              <div className="flex items-center gap-2">
                {historyItems.length > 0 && (
                  <button
                    type="button"
                    onClick={clearUploadHistory}
                    className="text-sm font-medium text-error hover:underline"
                  >
                    Clear history
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setHistoryOpen(false)}
                  aria-label="Close history"
                  className="rounded-card border border-rule p-1.5 text-muted hover:text-ink"
                >
                  <X className="h-4 w-4" aria-hidden />
                </button>
              </div>
            }
          >
            {historyError && (
              <p role="alert" className="text-sm text-error">
                {historyError}
              </p>
            )}
            {historyLoading && historyItems.length === 0 && (
              <p className="text-sm text-muted">Loading history…</p>
            )}
            {!historyLoading && !historyError && historyItems.length === 0 && (
              <p className="text-sm text-muted">
                No files have been imported yet. Upload an event log and it will appear here.
              </p>
            )}
            {historyItems.length > 0 && (
              <ul className="divide-y divide-rule">
                {historyItems.map((item) => (
                  <li key={item.id} className="flex items-center gap-2 py-1">
                    <button
                      type="button"
                      disabled={historyLoadingId === item.id}
                      onClick={() => openHistoryItem(item)}
                      className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-1 py-2 text-left disabled:opacity-60"
                    >
                      <span className="min-w-0 flex-1 basis-56">
                        <span className="block truncate text-sm font-bold text-ink">
                          {item.filename}
                        </span>
                        <span className="mt-0.5 block text-xs text-muted">
                          {item.format} · {new Date(item.imported_at).toLocaleString()} ·{' '}
                          <span className="num">{item.rows}</span> rows
                        </span>
                      </span>
                      <span className="num text-xs whitespace-nowrap text-muted">
                        {item.cases} cases · {item.events} events · {item.activities} activities
                      </span>
                      <span className="inline-flex items-center gap-1 text-sm font-bold whitespace-nowrap text-accent">
                        {historyLoadingId === item.id ? 'Loading…' : 'Load data'}
                        <ArrowRight className="h-4 w-4" aria-hidden />
                      </span>
                    </button>
                    <button
                      type="button"
                      onClick={() => copyHistoryLink(item)}
                      aria-label={`Copy bookmark link for ${item.filename}`}
                      title="Copy bookmark link (?upload=<uuid>)"
                      className="shrink-0 rounded-card border border-rule p-2 text-muted hover:border-accent hover:text-accent"
                    >
                      {copiedId === item.id ? (
                        <Check className="h-4 w-4 text-accent" aria-hidden />
                      ) : (
                        <Link2 className="h-4 w-4" aria-hidden />
                      )}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        )}

        {bookmarkError && (
          <motion.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            role="alert"
            className="flex items-start gap-3 rounded-card border border-error bg-paper-2 px-4 py-3.5"
          >
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
            <div>
              <p className="text-sm font-bold text-ink">Upload link expired</p>
              <p className="mt-0.5 text-sm text-muted">{bookmarkError}</p>
            </div>
          </motion.div>
        )}

        {error && (
          <motion.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            role="alert"
            className="flex items-start gap-3 rounded-card border border-error bg-paper-2 px-4 py-3.5"
          >
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
            <div>
              <p className="text-sm font-bold text-ink">Analysis failed</p>
              <p className="mt-0.5 text-sm text-muted">{error.message}</p>
            </div>
          </motion.div>
        )}

        {loading && !data ? (
          <Skeleton />
        ) : data ? (
          <AnimatePresence mode="wait">
            <motion.div key={upload ? 'upload' : 'sample'} initial={false} className="space-y-6">
              {dashboardView === 'ai' ? (
                <>
                  {/* AI view: insights, ask, diagram, figures, plan-driven charts, tables */}
                  <AiInsightsPanel
                    job={planJobForAnalysis}
                    error={planError}
                    analysisId={analysisId}
                    aiStatus={aiStatus}
                    onGenerate={triggerExplicitPlan}
                    onCancel={cancelPlan}
                    onConfigureAi={() => changeView('settings')}
                    onSelectHighlight={selectFact}
                    onAskQuestion={handleAskQuestion}
                  />

                  <AskPanel
                    key={`ask-${analysisId ?? 'none'}`}
                    analysisId={analysisId}
                    facts={planResult?.facts ?? null}
                    prefillQuestion={
                      askPrefill && askPrefill.analysisId === analysisId ? askPrefill : null
                    }
                    aiStatus={aiStatus}
                    onFocusDiagramRefs={focusDiagramRefs}
                    onOpenSettings={() => changeView('settings')}
                    onSelectFact={selectFact}
                  />

                  <div ref={diagramPanelRef}>
                    <ProcessPanel
                      data={data}
                      diagramKey={`ai-${analysisId ?? 'none'}`}
                      diagramProps={{
                        analysisId,
                        diagramPreset: plan?.diagram ?? null,
                        presetKey: plan
                          ? planJobForAnalysis?.job_id ||
                            planResult?.meta?.generated_at ||
                            'plan'
                          : null,
                        highlight: diagramHighlight,
                      }}
                    />
                  </div>

                  <StatStrip stats={stats} />

                  {planCharts && mainCharts.length === 0 ? (
                    <Panel title="Charts" subtitle="Selected by the plan for this log">
                      <p className="text-sm text-muted">
                        The plan did not select any charts for this log. You can still open every
                        chart below.
                      </p>
                    </Panel>
                  ) : (
                    <PlanCharts charts={mainCharts} data={data} />
                  )}

                  {planCharts && moreCharts.length > 0 && (
                    <div className="space-y-6">
                      <button
                        type="button"
                        onClick={() => setMoreChartsOpen((v) => !v)}
                        aria-expanded={moreChartsOpen}
                        aria-controls="more-charts-region"
                        className="inline-flex h-10 items-center gap-2 rounded-card border border-rule bg-paper-2 px-4 text-sm font-bold whitespace-nowrap text-ink hover:border-accent hover:text-accent"
                      >
                        {moreChartsOpen ? (
                          <ChevronUp className="h-4 w-4" aria-hidden />
                        ) : (
                          <ChevronDown className="h-4 w-4" aria-hidden />
                        )}
                        More charts ({moreCharts.length})
                      </button>
                      {moreChartsOpen && (
                        <div
                          id="more-charts-region"
                          className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-3"
                        >
                          {moreCharts.map(({ id, reason }) => {
                            const catalog = CATALOG_BY_ID[id]
                            return (
                              <div key={id} data-chart-id={id}>
                                <Panel
                                  title={catalog.label}
                                  subtitle={catalog.subtitle}
                                  actions={<ChartWhy reason={reason} />}
                                  className="h-full"
                                >
                                  {renderChart(id, data)}
                                  <p className="mt-3 border-t border-rule pt-3 text-xs text-muted">
                                    <span className="font-medium text-ink-2">
                                      Hidden from the main view:
                                    </span>{' '}
                                    {reason}
                                  </p>
                                </Panel>
                              </div>
                            )
                          })}
                        </div>
                      )}
                    </div>
                  )}

                  <div className="grid items-start gap-6 xl:grid-cols-2">
                    <VariantsPanel
                      variants={data.variants}
                      highlightedVariant={highlightedVariant}
                      registerVariantRow={registerVariantRow}
                    />
                    <CasesPanel
                      cases={data.cases}
                      attributes={data.attributes}
                      maxCaseHours={data.summary.max_case_hours}
                      visibleCaseCount={visibleCaseCount}
                      onShowMore={() => setVisibleCaseCount((n) => n + 100)}
                      highlightedCaseSet={highlightedCaseSet}
                      registerCaseRow={registerCaseRow}
                      onRowEnter={(c, e) => setCaseTip({ case: c, x: e.clientX, y: e.clientY })}
                      onRowLeave={() => setCaseTip(null)}
                    />
                  </div>
                </>
              ) : (
                <>
                  {/* Classic view: today's dashboard, unchanged */}
                  <ProcessPanel data={data} diagramKey="classic" diagramProps={{}} />

                  <StatStrip stats={stats} />

                  {/* Bottleneck chart with the slowest transition beside it */}
                  <div className="grid items-start gap-6 xl:grid-cols-3">
                    <Panel
                      title="Bottlenecks"
                      subtitle="Average wait per transition, longest first."
                      className="xl:col-span-2"
                    >
                      <BottleneckChart edges={data.dfg.edges} />
                    </Panel>

                    {topBottleneck && (
                      <Panel title="Slowest transition" subtitle="Where cases spend their time">
                        <p className="text-base font-bold text-ink">
                          {topBottleneck.source}
                          <ArrowRight className="mx-1.5 inline h-4 w-4 text-accent" aria-hidden />
                          {topBottleneck.target}
                        </p>
                        <p className="num mt-3 text-4xl font-bold text-accent">
                          <AnimatedFigure value={topBottleneck.avg_hours} />
                        </p>
                        <p className="mt-3 text-sm leading-relaxed text-muted">
                          That wait is roughly{' '}
                          <span className="num font-bold text-ink">{bottleneckShare}%</span> of the
                          average {formatDuration(data.summary.avg_case_hours)} case.
                          {mainVariant &&
                            ` The main path covers ${mainVariant.share}% of cases.`}
                        </p>
                        <dl className="mt-4 border-t border-rule">
                          <div className="flex items-baseline justify-between border-b border-rule py-2.5">
                            <dt className="text-sm text-muted">Maximum wait</dt>
                            <dd className="num text-sm font-medium text-ink">{formatDuration(topBottleneck.max_hours)}</dd>
                          </div>
                          <div className="flex items-baseline justify-between border-b border-rule py-2.5">
                            <dt className="text-sm text-muted">Occurrences</dt>
                            <dd className="num text-sm font-medium text-ink">{topBottleneck.count}</dd>
                          </div>
                        </dl>
                      </Panel>
                    )}
                  </div>

                  <div className="grid gap-6 xl:grid-cols-2">
                    <Panel title="Activity frequency" subtitle="Events per activity">
                      <ActivityFrequencyChart data={data.activity_frequency} />
                    </Panel>
                    <Panel title="Case duration" subtitle="End-to-end duration per case">
                      <CaseDurationChart data={data.cases} />
                    </Panel>
                  </div>

                  <div className="grid gap-6 xl:grid-cols-3">
                    <Panel title="Incoming wait by activity" subtitle="Average wait before each activity">
                      <IncomingWaitChart dfg={data.dfg} />
                    </Panel>
                    <Panel title="Cases started over time" subtitle="New cases per day">
                      <CaseStartsChart cases={data.cases} />
                    </Panel>
                    <Panel title="Duration vs events" subtitle="Each dot is a case">
                      <DurationEventsChart cases={data.cases} />
                    </Panel>
                  </div>

                  <Panel title="Duration spread by path" subtitle="Main path compared with variants">
                    <DurationBoxChart cases={data.cases} />
                  </Panel>

                  {/* Variants and cases as tables */}
                  <div className="grid items-start gap-6 xl:grid-cols-2">
                    <VariantsPanel
                      variants={data.variants}
                      highlightedVariant={highlightedVariant}
                      registerVariantRow={registerVariantRow}
                    />
                    <CasesPanel
                      cases={data.cases}
                      attributes={data.attributes}
                      maxCaseHours={data.summary.max_case_hours}
                      visibleCaseCount={visibleCaseCount}
                      onShowMore={() => setVisibleCaseCount((n) => n + 100)}
                      highlightedCaseSet={highlightedCaseSet}
                      registerCaseRow={registerCaseRow}
                      onRowEnter={(c, e) => setCaseTip({ case: c, x: e.clientX, y: e.clientY })}
                      onRowLeave={() => setCaseTip(null)}
                    />
                  </div>
                </>
              )}
            </motion.div>
          </AnimatePresence>
        ) : (
          !error && <Skeleton />
        )}

        <CasePathTooltip tip={caseTip} />

        <footer className="flex flex-wrap border-t border-rule pt-5 pb-2 text-sm text-muted">
          <span className="pr-4">PM4Py discovery</span>
          <span className="border-l border-rule pr-4 pl-4">Robyn API on port 8080</span>
          <span className="border-l border-rule pr-4 pl-4">TanStack Charts and Chart.js</span>
          <span className="border-l border-rule pl-4">Cytoscape diagram</span>
        </footer>
          </>
        )}
      </main>

      <ImportWizard
        open={wizardOpen}
        initialFile={wizardFile}
        onClose={() => {
          setWizardOpen(false)
          setWizardFile(null)
        }}
        onImported={onImported}
      />
    </div>
  )
}
