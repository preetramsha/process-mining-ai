import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AnimatePresence, motion } from 'framer-motion'
import gsap from 'gsap'
import { AlertTriangle, ArrowRight, Check, FileUp, History, Link2, RefreshCw, X } from 'lucide-react'
import { clearHistory, fetchHealth, fetchHistory, fetchSample, loadHistoryItem } from './api'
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
import ImportWizard from './components/ImportWizard'
import ProcessDiagram from './components/ProcessDiagram'

const fadeUp = {
  initial: { opacity: 0, y: 10 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -6 },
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
  return url.toString()
}

function Panel({ title, subtitle, actions, children, className = '' }) {
  return (
    <motion.section
      layout
      {...fadeUp}
      transition={{ duration: 0.3, ease: 'easeOut' }}
      className={`rounded-card border border-rule bg-paper-2 ${className}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-rule px-5 py-4">
        <div>
          <h2>{title}</h2>
          {subtitle && <p className="mt-1 text-sm text-muted">{subtitle}</p>}
        </div>
        {actions}
      </div>
      <div className="p-5">{children}</div>
    </motion.section>
  )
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

export default function App() {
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

  // A new analysis starts again from the first batch of case rows.
  useEffect(() => {
    setVisibleCaseCount(100)
    setCaseTip(null)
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
        {/* Title and data controls */}
        <section className="flex flex-wrap items-end justify-between gap-6">
          <div className="min-w-0">
            <h1>Understand how work actually flows.</h1>
            <p className="lead mt-3">
              PM4Py discovers the workflow, variants and bottlenecks in this event log.
            </p>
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
              {/* The signature: the discovered process, read top to bottom */}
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
                <ProcessDiagram dfg={data.dfg} />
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

              {/* Figures, as one hairline stat strip */}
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
                        {data.variants.map((v, i) => (
                          <motion.tr
                            key={v.activities.join('>')}
                            initial={{ opacity: 0 }}
                            animate={{ opacity: 1 }}
                            transition={{ delay: i * 0.06, duration: 0.25 }}
                            className="border-b border-rule align-top last:border-0"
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
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Panel>

                <Panel
                  title="Cases"
                  subtitle={`Showing ${Math.min(visibleCaseCount, data.cases.length)} of ${data.cases.length} cases. Hover to see its path.`}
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
                          {data.attributes?.length > 0 && (
                            <th className="pb-3 font-medium whitespace-nowrap">Attributes</th>
                          )}
                        </tr>
                      </thead>
                      <tbody>
                        {data.cases.slice(0, visibleCaseCount).map((c) => (
                          <motion.tr
                            key={c.case_id}
                            initial={{ opacity: 0 }}
                            animate={{ opacity: 1 }}
                            transition={{ duration: 0.25 }}
                            className="border-b border-rule transition-colors last:border-0 hover:bg-paper-3"
                            onMouseEnter={(e) =>
                              setCaseTip({ case: c, x: e.clientX, y: e.clientY })
                            }
                            onMouseLeave={() => setCaseTip(null)}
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
                                        c.duration_hours / (data.summary.max_case_hours || 1),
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
                            {data.attributes?.length > 0 && (
                              <td className="max-w-56 py-3 text-xs text-muted">
                                {Object.entries(c.attributes ?? {})
                                  .map(([k, v]) => `${k}: ${v}`)
                                  .join(', ') || '—'}
                              </td>
                            )}
                          </motion.tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {visibleCaseCount < data.cases.length && (
                    <div className="mt-4 flex flex-wrap items-center gap-3">
                      <button
                        type="button"
                        onClick={() => setVisibleCaseCount((n) => n + 100)}
                        className="inline-flex h-10 items-center rounded-card border border-rule px-4 text-sm font-medium whitespace-nowrap text-ink hover:border-accent"
                      >
                        Show 100 more cases
                      </button>
                      <span className="text-sm text-muted">
                        {visibleCaseCount} of {data.cases.length} cases rendered (batches keep
                        the page responsive on large logs)
                      </span>
                    </div>
                  )}
                </Panel>
              </div>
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
