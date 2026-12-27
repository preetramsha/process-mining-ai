import { useCallback, useEffect, useId, useRef, useState } from 'react'
import {
  AlertTriangle,
  CircleSlash,
  Crosshair,
  ListChecks,
  RefreshCw,
  Send,
  Settings,
  Sparkles,
  X,
} from 'lucide-react'
import Panel from './Panel'
import { askAi, cancelAiJob, fetchAiJob } from '../api'
import { JobTrace } from './AiJobProgress'
import {
  factMap,
  factShortLabel,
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
const POLL_MS = 500

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const isActiveState = (state) => state === 'queued' || state === 'running'

// Completed answer view: plain-text answer, caveats, citation chips (facts
// from result.facts, falling back to the latest plan facts), and diagram
// focus. Pure presentational component so it can be smoke-tested directly.
export function AskResult({
  result,
  facts = null,
  onSelectFact,
  onFocusDiagramRefs,
  onRetry,
  canRetry = false,
}) {
  const answer = result?.answer && typeof result.answer === 'object' ? result.answer : null
  if (!answer) return null
  const answerText = typeof answer.answer === 'string' ? answer.answer.trim() : ''
  const cannotAnswer = Boolean(answer.cannot_answer)
  const caveats = Array.isArray(answer.caveats)
    ? answer.caveats.filter((item) => typeof item === 'string' && item.trim() !== '')
    : []
  const resultFacts = Array.isArray(result?.facts) ? result.facts : []
  const lookup = factMap(Array.isArray(facts) ? facts : null)
  for (const [id, fact] of factMap(resultFacts)) lookup.set(id, fact)
  const citations = Array.isArray(answer.citations)
    ? [...new Set(answer.citations.filter((id) => typeof id === 'string' && id))]
    : []
  const diagramRefs = Array.isArray(answer.diagram_refs)
    ? answer.diagram_refs.filter(
        (ref) => typeof ref === 'string' && (ref.startsWith('node:') || ref.startsWith('edge:')),
      )
    : []
  const meta = result?.meta && typeof result.meta === 'object' ? result.meta : {}
  const aiGenerated = isAiGenerated(result)
  const providerModel = [
    meta.provider_name || meta.provider_id || '',
    meta.model_name || meta.model_id || '',
  ]
    .filter(Boolean)
    .join(' / ')
  const latency = formatLatency(meta.latency_ms)
  const generatedAt = formatGeneratedAt(meta.generated_at)
  const generatedLabel = latency
    ? `Generated in ${latency}`
    : generatedAt
      ? `Generated ${generatedAt}`
      : ''
  const tokenLabel = formatTokenUsage(meta.tokens)
  const cost = typeof meta.cost_usd === 'number' && meta.cost_usd > 0 ? formatUsd(meta.cost_usd) : ''

  return (
    <div className="mt-4 space-y-3">
      {aiGenerated ? (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
          <span className="inline-flex items-center gap-1.5 rounded-pill border border-accent-2 px-2.5 py-1 font-bold text-accent-2">
            <Sparkles className="h-3.5 w-3.5" aria-hidden />
            AI-generated, check before acting
          </span>
          {meta.cached && (
            <span className="inline-flex items-center rounded-pill border border-rule px-2.5 py-1 font-medium text-muted">
              Cached
            </span>
          )}
          <span className="flex flex-wrap gap-x-3 gap-y-0.5 text-muted">
            {providerModel && <span>{providerModel}</span>}
            {generatedLabel && <span>{generatedLabel}</span>}
            {tokenLabel && <span className="num">{tokenLabel}</span>}
            {cost && <span className="num">Cost: {cost}</span>}
          </span>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
          <span className="inline-flex items-center gap-1.5 rounded-pill border border-rule px-2.5 py-1 font-bold text-ink-2">
            <ListChecks className="h-3.5 w-3.5" aria-hidden />
            Rule-based answer
          </span>
          <span className="text-muted">
            {typeof meta.fallback_reason === 'string' && meta.fallback_reason.trim()
              ? meta.fallback_reason.trim()
              : 'Built locally from facts.'}
          </span>
        </div>
      )}

      {cannotAnswer && (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-card border border-accent-2 bg-paper px-4 py-3"
        >
          <CircleSlash className="mt-0.5 h-4 w-4 shrink-0 text-accent-2" aria-hidden />
          <div className="min-w-0">
            <p className="text-sm font-bold text-ink">Cannot answer from this data</p>
            {!answerText && (
              <p className="mt-0.5 text-sm text-muted">
                The log does not contain enough evidence to answer that question.
              </p>
            )}
            {answerText && (
              <p className="mt-1 text-sm leading-relaxed break-words whitespace-pre-wrap text-ink-2">
                {answerText}
              </p>
            )}
          </div>
        </div>
      )}

      {answerText && !cannotAnswer && (
        <div className="rounded-card border border-rule bg-paper px-4 py-3.5">
          <p className="text-sm leading-relaxed break-words whitespace-pre-wrap text-ink-2">
            {answerText}
          </p>
        </div>
      )}

      {caveats.length > 0 && (
        <ul className="list-disc space-y-1 pl-5 text-xs text-muted">
          {caveats.map((caveat, index) => (
            <li key={index}>{caveat}</li>
          ))}
        </ul>
      )}

      {citations.length > 0 && (
        <div>
          <p className="text-xs font-bold tracking-wide text-muted uppercase">
            Sources from this analysis
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            {citations.map((citationId) => {
              const fact = lookup.get(citationId)
              if (!fact) {
                return (
                  <span
                    key={citationId}
                    data-fact-id={citationId}
                    title={`Fact ${citationId}`}
                    className="inline-flex items-center rounded-pill border border-rule bg-paper px-2.5 py-1 font-outlier text-xs text-muted"
                  >
                    {citationId}
                  </span>
                )
              }
              const metrics = metricsForFact(fact, 2)
              const shortLabel = factShortLabel(fact)
              const chipBody = (
                <>
                  <span className="font-medium">{shortLabel}</span>
                  {metrics.length > 0 && (
                    <span className="num text-muted">
                      {' '}
                      · {metrics.map((m) => `${m.label} ${m.value}`).join(' · ')}
                    </span>
                  )}
                </>
              )
              return typeof onSelectFact === 'function' ? (
                <button
                  key={citationId}
                  type="button"
                  data-fact-id={citationId}
                  title={`Fact ${citationId}`}
                  aria-label={`Cited fact: ${shortLabel} (${citationId})`}
                  onClick={() => onSelectFact(fact)}
                  className="inline-flex max-w-full items-center gap-1 rounded-pill border border-rule bg-paper px-2.5 py-1 text-left text-xs break-words text-ink-2 hover:border-accent hover:text-accent"
                >
                  {chipBody}
                </button>
              ) : (
                <span
                  key={citationId}
                  data-fact-id={citationId}
                  title={`Fact ${citationId}`}
                  className="inline-flex max-w-full items-center gap-1 rounded-pill border border-rule bg-paper px-2.5 py-1 text-left text-xs break-words text-ink-2"
                >
                  {chipBody}
                </span>
              )
            })}
          </div>
        </div>
      )}

      {diagramRefs.length > 0 && typeof onFocusDiagramRefs === 'function' && (
        <div>
          <button type="button" onClick={() => onFocusDiagramRefs(diagramRefs)} className={BTN_SECONDARY}>
            <Crosshair className="h-4 w-4" aria-hidden />
            Show on diagram
          </button>
        </div>
      )}

      {!aiGenerated && meta.fallback && canRetry && typeof onRetry === 'function' && (
        <div>
          <button type="button" onClick={onRetry} className={BTN_SECONDARY}>
            <RefreshCw className="h-4 w-4" aria-hidden />
            Try again
          </button>
        </div>
      )}

      <p className="border-t border-rule pt-3 text-xs text-muted">
        Freshness:{' '}
        <span className="font-medium text-ink-2">
          {meta.cached ? 'Cached result' : 'Freshly generated'}
        </span>
        {generatedAt ? ` · ${generatedAt}` : ''}
      </p>
    </div>
  )
}

export default function AskPanel({
  analysisId = null,
  facts = null,
  prefillQuestion = null,
  aiStatus = null,
  onFocusDiagramRefs,
  onOpenSettings,
  onSelectFact,
}) {
  const [question, setQuestion] = useState('')
  const [job, setJob] = useState(null)
  const [error, setError] = useState(null)
  const [pending, setPending] = useState(false)

  const tokenRef = useRef(0)
  const activeJobIdRef = useRef(null)
  const lastQuestionRef = useRef('')
  const analysisRef = useRef(analysisId)
  analysisRef.current = analysisId
  const inputRef = useRef(null)
  const panelRef = useRef(null)
  const inputId = useId()

  // Poll a job snapshot until it reaches a terminal state. Stale responses
  // (new question, new analysis, unmount) are ignored via the token.
  const followJob = useCallback(async (initialSnap, token) => {
    let snap = initialSnap
    setJob(snap)
    if (!isActiveState(snap?.state)) {
      if (activeJobIdRef.current === snap?.job_id) activeJobIdRef.current = null
      setPending(false)
      return
    }
    activeJobIdRef.current = snap.job_id
    while (tokenRef.current === token) {
      await sleep(POLL_MS)
      if (tokenRef.current !== token) return
      try {
        snap = await fetchAiJob(snap.job_id)
      } catch (e) {
        if (tokenRef.current !== token) return
        activeJobIdRef.current = null
        setError(e?.message || 'Lost contact while waiting for the answer.')
        setJob(null)
        setPending(false)
        return
      }
      if (tokenRef.current !== token) return
      setJob(snap)
      if (!isActiveState(snap?.state)) {
        if (activeJobIdRef.current === snap.job_id) activeJobIdRef.current = null
        setPending(false)
        return
      }
    }
  }, [])

  const submitQuestion = useCallback(
    async (rawQuestion) => {
      const q = String(rawQuestion ?? '').trim()
      if (!q || !analysisId) return
      tokenRef.current += 1
      const token = tokenRef.current
      const previousJobId = activeJobIdRef.current
      activeJobIdRef.current = null
      lastQuestionRef.current = q
      setError(null)
      setJob({
        job_id: null,
        analysis_id: analysisId,
        kind: 'ask',
        state: 'queued',
        step: 'Sending question…',
        trace: null,
        result: null,
      })
      setPending(true)
      if (previousJobId) {
        // Wait for the previous question's job to cancel so the backend does
        // not dedupe the new question onto the job being cancelled.
        try {
          await cancelAiJob(previousJobId)
        } catch {
          // Best-effort.
        }
        if (tokenRef.current !== token) return
      }
      let snap
      try {
        snap = await askAi(analysisId, q)
      } catch (e) {
        if (tokenRef.current !== token) return
        setError(e?.message || 'Could not send the question. Check that the API is running.')
        setJob(null)
        setPending(false)
        return
      }
      if (tokenRef.current !== token) {
        // Stale reply: only cancel it when it belongs to another analysis
        // (StrictMode / quick re-asks may share a deduplicated job).
        if (
          snap?.job_id &&
          isActiveState(snap.state) &&
          snap.analysis_id &&
          analysisRef.current !== snap.analysis_id
        ) {
          cancelAiJob(snap.job_id).catch(() => {})
        }
        return
      }
      await followJob(snap, token)
    },
    [analysisId, followJob],
  )

  const handleCancel = useCallback(async () => {
    const jobId = activeJobIdRef.current
    if (!jobId) return
    tokenRef.current += 1
    const token = tokenRef.current
    activeJobIdRef.current = null
    try {
      const snap = await cancelAiJob(jobId)
      if (tokenRef.current !== token) return
      setJob(
        snap && typeof snap === 'object' && snap.state
          ? snap
          : {
              job_id: jobId,
              analysis_id: analysisRef.current,
              kind: 'ask',
              state: 'cancelled',
              step: null,
              trace: null,
              result: null,
            },
      )
      setPending(false)
    } catch {
      if (tokenRef.current !== token) return
      // Cancelling failed: resume following the job so the panel is not stuck.
      activeJobIdRef.current = jobId
      await followJob(
        {
          job_id: jobId,
          analysis_id: analysisRef.current,
          kind: 'ask',
          state: 'running',
          step: 'Could not cancel — still running…',
          trace: null,
          result: null,
        },
        token,
      )
    }
  }, [followJob])

  // Unmount: stop polling and cancel a running question best-effort.
  useEffect(
    () => () => {
      tokenRef.current += 1
      analysisRef.current = null
      const jobId = activeJobIdRef.current
      activeJobIdRef.current = null
      if (jobId) cancelAiJob(jobId).catch(() => {})
    },
    [],
  )

  // New analysis: drop the previous answer and cancel any running question.
  useEffect(() => {
    analysisRef.current = analysisId
    tokenRef.current += 1
    const jobId = activeJobIdRef.current
    activeJobIdRef.current = null
    if (jobId) cancelAiJob(jobId).catch(() => {})
    lastQuestionRef.current = ''
    setJob(null)
    setError(null)
    setPending(false)
  }, [analysisId])

  // Follow-up question clicked in the insights panel: prefill, focus and
  // bring this panel into view.
  const prefillText =
    typeof prefillQuestion === 'string' ? prefillQuestion : (prefillQuestion?.text ?? '')
  const prefillNonce =
    prefillQuestion && typeof prefillQuestion === 'object'
      ? prefillQuestion.nonce
      : prefillText
  useEffect(() => {
    if (!prefillText) return undefined
    setQuestion(prefillText)
    const panelEl = panelRef.current
    if (panelEl && typeof panelEl.scrollIntoView === 'function') {
      const reduce =
        typeof window !== 'undefined' &&
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches
      panelEl.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'center' })
    }
    const timer = setTimeout(() => {
      try {
        inputRef.current?.focus({ preventScroll: true })
      } catch {
        inputRef.current?.focus()
      }
    }, 0)
    return () => clearTimeout(timer)
  }, [prefillText, prefillNonce])

  const state = job?.state ?? null
  const result = state === 'done' && job?.result ? job.result : null
  const answer = result?.answer && typeof result.answer === 'object' ? result.answer : null
  const idle = !job && !pending && !error
  const failedMessage =
    (typeof error === 'string' && error.trim() ? error : null) ||
    (state === 'failed' ? job?.error || 'The question could not be answered.' : null) ||
    (state === 'done' && !answer ? 'The API returned an empty answer.' : null)
  const isCancelled = !failedMessage && state === 'cancelled'
  const isDone = !failedMessage && state === 'done' && Boolean(answer)
  const isWorking = !idle && !failedMessage && !isCancelled && !isDone
  const canCancel = Boolean(job?.job_id && isActiveState(state))
  const trace = Array.isArray(job?.trace) ? job.trace : null

  const aiConfigured = isAiConfigured(aiStatus)
  const aiReady = isAiReady(aiStatus)

  const lastQuestion = lastQuestionRef.current
  const retryQuestion = lastQuestion || question
  const canRetry = Boolean(retryQuestion && analysisId)

  function handleSubmit(e) {
    e.preventDefault()
    if (isWorking) return
    submitQuestion(question)
  }

  return (
    <div ref={panelRef}>
      <Panel
        title="Ask this process"
        subtitle="Ask a question about this log. Answers cite facts from the local analysis."
      >
        {!analysisId && (
          <p
            role="alert"
            className="mb-3 rounded-card border border-error bg-paper px-3 py-2 text-sm text-error"
          >
            Analysis id unavailable — restart the API to ask questions about this log.
          </p>
        )}
        {analysisId && aiStatus && !aiReady && (
          <p className="mb-3 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-card border border-rule bg-paper px-3 py-2 text-sm text-muted">
            <AlertTriangle className="h-4 w-4 shrink-0 text-muted" aria-hidden />
            <span>
              {aiConfigured
                ? 'The AI sidecar is not ready.'
                : 'AI is off or no provider/model is selected.'}{' '}
              Questions need AI enabled in Settings.
            </span>
            {onOpenSettings && (
              <button
                type="button"
                onClick={onOpenSettings}
                className="font-bold text-accent hover:underline"
              >
                Open settings
              </button>
            )}
          </p>
        )}

        <form onSubmit={handleSubmit} className="flex flex-col gap-2 sm:flex-row">
          <label htmlFor={inputId} className="visually-hidden">
            Question about this process
          </label>
          <input
            id={inputId}
            ref={inputRef}
            type="text"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ask about bottlenecks, variants, rework…"
            autoComplete="off"
            className="h-10 min-w-0 flex-1 rounded-card border border-rule bg-paper px-3 text-sm text-ink placeholder:text-muted"
          />
          <button
            type="submit"
            disabled={isWorking || !question.trim() || !analysisId}
            className={BTN_PRIMARY}
          >
            {isWorking ? (
              <RefreshCw className="h-4 w-4 motion-safe:animate-spin" aria-hidden />
            ) : (
              <Send className="h-4 w-4" aria-hidden />
            )}
            Ask
          </button>
        </form>

        {isWorking && (
          <div className="mt-4 space-y-3" aria-busy="true">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <p
                  role="status"
                  aria-live="polite"
                  className="flex items-center gap-2 text-sm font-bold text-ink"
                >
                  <RefreshCw className="h-4 w-4 text-accent motion-safe:animate-spin" aria-hidden />
                  Asking…
                </p>
                <p className="mt-1 text-sm text-muted">
                  {job?.step || 'Waiting for the answer…'}
                </p>
              </div>
              <button
                type="button"
                onClick={handleCancel}
                disabled={!canCancel}
                className={BTN_SECONDARY}
              >
                <X className="h-4 w-4" aria-hidden />
                Cancel
              </button>
            </div>
            {trace && trace.length > 0 && <JobTrace trace={trace} />}
          </div>
        )}

        {isCancelled && (
          <div className="mt-4 space-y-3">
            <div
              role="status"
              className="flex items-start gap-2.5 rounded-card border border-rule bg-paper px-4 py-3"
            >
              <CircleSlash className="mt-0.5 h-4 w-4 shrink-0 text-muted" aria-hidden />
              <p className="text-sm text-ink-2">Question cancelled.</p>
            </div>
            {canRetry && (
              <button
                type="button"
                onClick={() => submitQuestion(retryQuestion)}
                className={BTN_SECONDARY}
              >
                <RefreshCw className="h-4 w-4" aria-hidden />
                Try again
              </button>
            )}
          </div>
        )}

        {failedMessage && (
          <div className="mt-4 space-y-3">
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-card border border-error bg-paper px-4 py-3"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-error" aria-hidden />
              <div className="min-w-0">
                <p className="text-sm font-bold text-ink">Could not answer</p>
                <p className="mt-0.5 text-sm break-words text-muted">{failedMessage}</p>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              {canRetry && (
                <button
                  type="button"
                  onClick={() => submitQuestion(retryQuestion)}
                  className={BTN_SECONDARY}
                >
                  <RefreshCw className="h-4 w-4" aria-hidden />
                  Try again
                </button>
              )}
              {onOpenSettings &&
                (!aiReady ||
                  /ai is off|enable ai|no provider|no model|not configured|settings/i.test(
                    failedMessage,
                  )) && (
                  <button type="button" onClick={onOpenSettings} className={BTN_SECONDARY}>
                    <Settings className="h-4 w-4" aria-hidden />
                    Open settings
                  </button>
                )}
            </div>
          </div>
        )}

        {isDone && (
          <AskResult
            result={result}
            facts={facts}
            onSelectFact={onSelectFact}
            onFocusDiagramRefs={onFocusDiagramRefs}
            onRetry={() => submitQuestion(retryQuestion)}
            canRetry={canRetry}
          />
        )}
      </Panel>
    </div>
  )
}
