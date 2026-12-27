import {
  AlertTriangle,
  ArrowRight,
  CircleSlash,
  CornerDownRight,
  Info,
  ListChecks,
  MessageCircleQuestion,
  RefreshCw,
  Settings,
  Sparkles,
  X,
} from 'lucide-react'
import Panel from './Panel'
import { JobTrace } from './AiJobProgress'
import {
  factHasTarget,
  factMap,
  formatGeneratedAt,
  formatLatency,
  formatTokenUsage,
  formatUsd,
  isAiConfigured,
  isAiGenerated,
  isAiReady,
  metricsForFact,
} from './aiFacts'

const BTN_PRIMARY =
  'inline-flex h-10 items-center justify-center gap-2 rounded-card bg-accent px-4 text-sm font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2 disabled:cursor-not-allowed disabled:opacity-60'
const BTN_SECONDARY =
  'inline-flex h-10 items-center justify-center gap-2 rounded-card border border-rule bg-paper px-4 text-sm font-bold whitespace-nowrap text-ink hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-60'

const SEVERITY = {
  info: {
    label: 'Info',
    Icon: Info,
    badge: 'border-rule text-ink-2',
    card: 'border-rule bg-paper',
    hover: 'hover:border-accent',
  },
  warn: {
    label: 'Warning',
    Icon: AlertTriangle,
    badge: 'border-accent-2 text-accent-2',
    card: 'border-accent-2 bg-paper',
    hover: 'hover:border-accent-2',
  },
  critical: {
    label: 'Critical',
    Icon: AlertTriangle,
    badge: 'border-error text-error',
    card: 'border-error bg-paper',
    hover: 'hover:border-error',
  },
}

function asTextList(value) {
  if (!Array.isArray(value)) return []
  return value.filter((item) => typeof item === 'string' && item.trim() !== '')
}

function HighlightCard({ highlight, fact, onSelect }) {
  const severity = SEVERITY[highlight.severity] ?? SEVERITY.info
  const { Icon } = severity
  const metrics = fact ? metricsForFact(fact, 4) : []
  const interactive = Boolean(fact && typeof onSelect === 'function' && factHasTarget(fact))
  const body = (
    <>
      <span className="flex flex-wrap items-center justify-between gap-2">
        <span
          className={`inline-flex items-center gap-1.5 rounded-pill border px-2 py-0.5 text-xs font-bold ${severity.badge}`}
        >
          <Icon className="h-3.5 w-3.5" aria-hidden />
          {severity.label}
        </span>
        {interactive && (
          <span className="inline-flex items-center gap-1 text-xs font-medium text-accent">
            Show in context
            <ArrowRight className="h-3.5 w-3.5" aria-hidden />
          </span>
        )}
      </span>
      <span className="mt-2 block text-sm font-bold text-ink">{highlight.title}</span>
      {highlight.explanation && (
        <span className="mt-1 block text-sm leading-relaxed text-muted">{highlight.explanation}</span>
      )}
      {highlight.next_step && (
        <span className="mt-2 flex items-start gap-1.5 text-sm leading-relaxed text-ink-2">
          <CornerDownRight className="mt-1 h-3.5 w-3.5 shrink-0 text-accent" aria-hidden />
          <span>
            <span className="font-medium text-ink">Next step:</span> {highlight.next_step}
          </span>
        </span>
      )}
      {metrics.length > 0 && (
        <span className="mt-3 flex flex-wrap gap-2">
          {metrics.map((metric) => (
            <span
              key={metric.key}
              className="inline-flex items-baseline gap-1.5 rounded-card border border-rule bg-paper-2 px-2 py-1 text-xs"
            >
              <span className="text-muted">{metric.label}</span>
              <span className="num font-bold text-ink">{metric.value}</span>
            </span>
          ))}
        </span>
      )}
    </>
  )
  const baseClass = `block rounded-card border p-4 text-left ${severity.card}`
  return (
    <li className="h-full">
      {interactive ? (
        <button
          type="button"
          onClick={() => onSelect(fact)}
          className={`${baseClass} h-full w-full cursor-pointer transition-colors ${severity.hover}`}
        >
          {body}
        </button>
      ) : (
        <div className={`${baseClass} h-full`}>{body}</div>
      )}
    </li>
  )
}

export default function AiInsightsPanel({
  job = null,
  error = null,
  analysisId = null,
  aiStatus = null,
  onGenerate,
  onCancel,
  onConfigureAi,
  onSelectHighlight,
  onAskQuestion,
}) {
  const state = job?.state ?? null
  const result = state === 'done' && job?.result ? job.result : null
  const plan = result?.plan ?? null
  const meta = result?.meta && typeof result.meta === 'object' ? result.meta : {}

  const failedMessage =
    (typeof error === 'string' && error.trim() ? error : null) ||
    (state === 'failed' ? job?.error || 'The analysis failed.' : null) ||
    (state === 'done' && !plan ? 'The analysis finished without a plan.' : null)
  const isCancelled = !failedMessage && state === 'cancelled'
  const isDone = !failedMessage && state === 'done' && Boolean(plan)
  const isWorking = !failedMessage && !isCancelled && !isDone

  const canCancel = Boolean(job?.job_id && (state === 'queued' || state === 'running'))
  const trace = Array.isArray(job?.trace) ? job.trace : null

  if (isWorking) {
    return (
      <Panel
        title="AI insights"
        subtitle="A ranked reading of this log — every figure comes from the local analysis."
      >
        <div className="min-h-[200px]" aria-busy="true">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0">
              <p
                role="status"
                aria-live="polite"
                className="flex items-center gap-2 text-sm font-bold text-ink"
              >
                <RefreshCw className="h-4 w-4 text-accent motion-safe:animate-spin" aria-hidden />
                Analysing…
              </p>
              <p className="mt-1 text-sm text-muted">
                {job?.step || 'Preparing the plan for this log…'}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onCancel?.()}
              disabled={!canCancel}
              className={BTN_SECONDARY}
            >
              <X className="h-4 w-4" aria-hidden />
              Cancel
            </button>
          </div>
          {trace && trace.length > 0 && (
            <div className="mt-4">
              <JobTrace trace={trace} />
            </div>
          )}
          <div className="mt-4 space-y-3 motion-safe:animate-pulse" aria-hidden="true">
            <div className="h-3 w-24 rounded bg-paper-3" />
            <div className="h-6 w-2/3 rounded bg-paper-3" />
            <div className="h-3 w-full rounded bg-paper-3" />
            <div className="h-3 w-11/12 rounded bg-paper-3" />
            <div className="grid gap-3 md:grid-cols-2">
              <div className="h-24 rounded-card border border-rule bg-paper" />
              <div className="h-24 rounded-card border border-rule bg-paper" />
            </div>
          </div>
        </div>
      </Panel>
    )
  }

  if (isCancelled) {
    return (
      <Panel
        title="AI insights"
        subtitle="A ranked reading of this log — every figure comes from the local analysis."
      >
        <div className="min-h-[200px]">
          <div
            role="status"
            className="flex items-start gap-3 rounded-card border border-rule bg-paper px-4 py-3.5"
          >
            <CircleSlash className="mt-0.5 h-5 w-5 shrink-0 text-muted" aria-hidden />
            <div>
              <p className="text-sm font-bold text-ink">Analysis cancelled.</p>
              <p className="mt-0.5 text-sm text-muted">
                No plan was produced for this log. You can run it again at any time.
              </p>
            </div>
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => onGenerate?.()}
              disabled={!analysisId}
              className={BTN_SECONDARY}
            >
              <RefreshCw className="h-4 w-4" aria-hidden />
              Try again
            </button>
          </div>
        </div>
      </Panel>
    )
  }

  if (failedMessage) {
    const aiReady = isAiReady(aiStatus)
    const aiConfigured = isAiConfigured(aiStatus)
    return (
      <Panel
        title="AI insights"
        subtitle="A ranked reading of this log — every figure comes from the local analysis."
      >
        <div className="min-h-[200px]">
          <div
            role="alert"
            className="flex items-start gap-3 rounded-card border border-error bg-paper px-4 py-3.5"
          >
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
            <div className="min-w-0">
              <p className="text-sm font-bold text-ink">Could not build the insights</p>
              <p className="mt-0.5 text-sm break-words text-muted">{failedMessage}</p>
            </div>
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            {analysisId && (
              <button type="button" onClick={() => onGenerate?.()} className={BTN_SECONDARY}>
                <RefreshCw className="h-4 w-4" aria-hidden />
                Retry
              </button>
            )}
            {!aiReady && (
              <button type="button" onClick={() => onConfigureAi?.()} className={BTN_SECONDARY}>
                <Settings className="h-4 w-4" aria-hidden />
                {aiConfigured ? 'Check AI settings' : 'Configure AI'}
              </button>
            )}
          </div>
        </div>
      </Panel>
    )
  }

  // Done: plan-driven insights.
  const aiGenerated = isAiGenerated(result)
  const aiReady = isAiReady(aiStatus)
  const aiConfigured = isAiConfigured(aiStatus)
  const headline = typeof plan.headline === 'string' && plan.headline ? plan.headline : 'Process insights ready'
  const summary = typeof plan.summary === 'string' ? plan.summary : ''
  const highlights = (Array.isArray(plan.highlights) ? plan.highlights : []).filter(
    (item) => item && typeof item === 'object',
  )
  const caveats = asTextList(plan.caveats)
  const questions = asTextList(plan.questions)
  const factsById = factMap(result?.facts)

  const providerLabel = meta.provider_name || meta.provider_id || ''
  const modelLabel = meta.model_name || meta.model_id || ''
  const providerModel = [providerLabel, modelLabel].filter(Boolean).join(' / ')
  const latency = formatLatency(meta.latency_ms)
  const generatedAt = formatGeneratedAt(meta.generated_at)
  const generatedLabel = latency
    ? `Generated in ${latency}`
    : generatedAt
      ? `Generated ${generatedAt}`
      : ''
  const tokenLabel = formatTokenUsage(meta.tokens)
  const cost = typeof meta.cost_usd === 'number' && meta.cost_usd > 0 ? formatUsd(meta.cost_usd) : ''
  const fallbackReason =
    typeof meta.fallback_reason === 'string' && meta.fallback_reason.trim()
      ? meta.fallback_reason.trim()
      : 'AI is off'
  // AI enabled + provider + model selected → the user can explicitly ask for
  // an AI plan; otherwise send them to Settings. If /api/ai/status was not
  // available, infer configuration from the rule-based fallback itself:
  // reasons like "Auto-generation is off" or provider errors only happen when
  // AI is enabled and a provider/model are selected.
  const fallbackReasonLower = fallbackReason.toLowerCase()
  const inferredConfigured =
    !aiStatus &&
    Boolean(meta.provider_id && meta.model_id) &&
    !fallbackReasonLower.includes('ai is off') &&
    !fallbackReasonLower.includes('no provider') &&
    !fallbackReasonLower.includes('not configured')
  const canGenerate = aiConfigured || inferredConfigured
  // Retry appears whenever the backend flagged the plan as a fallback.
  const showFallbackRetry = canGenerate && Boolean(meta.fallback)

  return (
    <Panel
      title="AI insights"
      subtitle="A ranked reading of this log — every figure comes from the local analysis."
    >
      <div className="min-h-[200px]">
        {/* Status / label region */}
        {aiGenerated ? (
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1.5 rounded-pill border border-accent-2 px-2.5 py-1 text-xs font-bold text-accent-2">
                  <Sparkles className="h-3.5 w-3.5" aria-hidden />
                  AI-generated, check before acting
                </span>
                {meta.cached && (
                  <span className="inline-flex items-center rounded-pill border border-rule px-2.5 py-1 text-xs font-medium text-muted">
                    Cached
                  </span>
                )}
              </div>
              <p className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted">
                {providerModel && <span>{providerModel}</span>}
                {generatedLabel && <span>{generatedLabel}</span>}
                {tokenLabel && <span className="num">{tokenLabel}</span>}
                {cost && <span className="num">Cost: {cost}</span>}
              </p>
            </div>
            <button
              type="button"
              onClick={() => onGenerate?.()}
              disabled={!analysisId}
              className={BTN_SECONDARY}
            >
              <RefreshCw className="h-4 w-4" aria-hidden />
              Regenerate
            </button>
          </div>
        ) : (
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center gap-1.5 rounded-pill border border-rule px-2.5 py-1 text-xs font-bold text-ink-2">
                  <ListChecks className="h-3.5 w-3.5" aria-hidden />
                  Rule-based insights
                </span>
                {meta.cached && (
                  <span className="inline-flex items-center rounded-pill border border-rule px-2.5 py-1 text-xs font-medium text-muted">
                    Cached
                  </span>
                )}
              </div>
              <p className="text-xs text-ink-2">
                <span className="font-medium">{fallbackReason}</span>
                <span className="text-muted">
                  {' '}
                  · Built locally from facts; no log data left this machine.
                </span>
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              {canGenerate ? (
                <button
                  type="button"
                  onClick={() => onGenerate?.()}
                  disabled={!analysisId}
                  className={BTN_PRIMARY}
                >
                  <Sparkles className="h-4 w-4" aria-hidden />
                  Generate AI insights
                </button>
              ) : (
                <button type="button" onClick={() => onConfigureAi?.()} className={BTN_SECONDARY}>
                  <Settings className="h-4 w-4" aria-hidden />
                  Configure AI
                </button>
              )}
              {showFallbackRetry && (
                <button
                  type="button"
                  onClick={() => onGenerate?.()}
                  disabled={!analysisId}
                  className={BTN_SECONDARY}
                >
                  <RefreshCw className="h-4 w-4" aria-hidden />
                  Retry
                </button>
              )}
              {aiConfigured && !aiReady && (
                <span className="self-center text-xs text-muted">Sidecar not ready</span>
              )}
            </div>
          </div>
        )}

        <div className="mt-5 space-y-5">
          <div>
            <h3 className="text-lg font-bold text-ink">{headline}</h3>
            {summary && (
              <p className="mt-2 max-w-3xl text-sm leading-relaxed text-ink-2">{summary}</p>
            )}
          </div>

          {highlights.length > 0 && (
            <div>
              <h4 className="text-xs font-bold tracking-wide text-muted uppercase">Highlights</h4>
              <ul className="mt-2.5 grid gap-3 md:grid-cols-2">
                {highlights.slice(0, 6).map((highlight, index) => {
                  const factId = highlight.fact_id
                  const fact = typeof factId === 'string' ? factsById.get(factId) ?? null : null
                  return (
                    <HighlightCard
                      key={`${factId ?? 'highlight'}-${index}`}
                      highlight={highlight}
                      fact={fact}
                      onSelect={onSelectHighlight}
                    />
                  )
                })}
              </ul>
            </div>
          )}

          {caveats.length > 0 && (
            <div>
              <h4 className="text-xs font-bold tracking-wide text-muted uppercase">Caveats</h4>
              <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-muted">
                {caveats.map((caveat, index) => (
                  <li key={index}>{caveat}</li>
                ))}
              </ul>
            </div>
          )}

          {questions.length > 0 && (
            <div>
              <h4 className="text-xs font-bold tracking-wide text-muted uppercase">
                Follow-up questions
              </h4>
              <div className="mt-2.5 flex flex-wrap gap-2">
                {questions.map((question, index) => (
                  <button
                    key={index}
                    type="button"
                    onClick={() => onAskQuestion?.(question)}
                    className="inline-flex items-center gap-1.5 rounded-pill border border-rule bg-paper px-3 py-1.5 text-left text-sm text-ink-2 hover:border-accent hover:text-accent"
                  >
                    <MessageCircleQuestion className="h-3.5 w-3.5 shrink-0" aria-hidden />
                    {question}
                  </button>
                ))}
              </div>
            </div>
          )}

          <p className="border-t border-rule pt-3 text-xs text-muted">
            Freshness:{' '}
            <span className="font-medium text-ink-2">
              {meta.cached ? 'Cached result' : 'Freshly generated'}
            </span>
            {generatedAt ? ` · ${generatedAt}` : ''}
            {plan.version ? ` · Plan v${plan.version}` : ''}
          </p>
        </div>
      </div>
    </Panel>
  )
}
