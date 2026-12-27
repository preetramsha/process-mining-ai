import { AlertTriangle, ArrowRight, Check, RefreshCw, Sparkles, Undo2, X } from 'lucide-react'

const ROLE_LABELS = {
  case_id: 'Case ID',
  activity: 'Activity',
  timestamp: 'Timestamp',
  resource: 'Resource',
  cost: 'Cost',
  department: 'Department',
  start_timestamp: 'Start timestamp',
  end_timestamp: 'End timestamp',
  lifecycle: 'Lifecycle',
}

const REASON_LABELS = {
  missing_activity: 'Missing activity',
  missing_case_id: 'Missing Case ID',
  invalid_timestamp: 'Invalid timestamp',
}

const TYPE_META = {
  delimiter: {
    group: 'Delimiter suggestions',
    acceptAll: 'Accept all delimiter suggestions',
  },
  role: {
    group: 'Role suggestions',
    acceptAll: 'Accept all role suggestions',
  },
  exclude_column: {
    group: 'Column exclusion suggestions',
    acceptAll: 'Accept all column exclusion suggestions',
  },
  fill_activity: {
    group: 'Activity fill-in suggestions',
    acceptAll: 'Accept all activity fill-in suggestions',
  },
  exclude_row: {
    group: 'Row exclusion suggestions',
    acceptAll: 'Accept all row exclusion suggestions',
  },
  merge_activities: {
    group: 'Activity merge suggestions',
    acceptAll: 'Accept all activity merge suggestions',
  },
}

const TYPE_ORDER_BY_STEP = {
  1: ['delimiter'],
  2: ['role', 'exclude_column'],
  3: ['fill_activity', 'exclude_row', 'merge_activities'],
}

function roleLabel(role) {
  return ROLE_LABELS[role] ?? role ?? 'Unassigned'
}

function confidencePercent(confidence) {
  const n = typeof confidence === 'number' && Number.isFinite(confidence) ? confidence : 0
  return Math.max(0, Math.min(100, Math.round(n * 100)))
}

function confidenceLabel(confidence) {
  const p = confidencePercent(confidence)
  const band = p >= 80 ? 'High' : p >= 60 ? 'Medium' : 'Low'
  return `${band} confidence ${p}%`
}

function delimiterLabel(value) {
  if (value === undefined || value === null || value === '' || value === 'auto') return 'Auto-detect'
  if (value === '\t') return 'Tab (\\t)'
  if (value === ',') return 'Comma (,)'
  if (value === ';') return 'Semicolon (;)'
  if (value === '|') return 'Pipe (|)'
  return JSON.stringify(String(value))
}

function rawValueText(value) {
  if (value === undefined) return 'missing'
  if (value === null) return 'null (missing)'
  if (typeof value === 'string') {
    if (value.trim() === '') return `${JSON.stringify(value)} (blank)`
    return value
  }
  return JSON.stringify(value)
}

function DiffLabel({ children }) {
  return (
    <span className="text-[11px] font-medium tracking-wide text-muted uppercase">{children}</span>
  )
}

function ActivityCountList({ activities, emptyLabel }) {
  if (!activities?.length) {
    return <span className="text-xs text-muted">{emptyLabel}</span>
  }
  return (
    <ul className="flex flex-wrap gap-1">
      {activities.map((entry, i) => (
        <li
          key={`${entry?.activity ?? 'activity'}-${i}`}
          className="inline-flex items-center gap-1 rounded-pill border border-rule bg-paper px-2 py-0.5 text-xs text-ink-2"
        >
          <span>“{entry?.activity}”</span>
          <span className="num text-muted">×{entry?.count ?? 0}</span>
        </li>
      ))}
    </ul>
  )
}

function SuggestionDiff({ suggestion, currentDelimiter }) {
  const s = suggestion

  if (s.type === 'delimiter') {
    const before = currentDelimiter ?? s.before?.delimiter
    const after = s.delimiter ?? s.after?.delimiter
    return (
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="rounded-card border border-rule bg-paper px-2 py-1 text-ink-2">
          <DiffLabel>Current delimiter</DiffLabel>{' '}
          <span className="font-medium text-ink">{delimiterLabel(before)}</span>
        </span>
        <ArrowRight className="h-4 w-4 shrink-0 text-accent" aria-hidden />
        <span className="rounded-card border border-accent bg-paper px-2 py-1 text-ink-2">
          <DiffLabel>Suggested delimiter</DiffLabel>{' '}
          <span className="font-bold text-ink">{delimiterLabel(after)}</span>
        </span>
      </div>
    )
  }

  if (s.type === 'role') {
    const beforeRole = s.current_role ?? s.before?.role ?? null
    const afterRole = s.role ?? s.after?.role ?? null
    const heuristic = s.heuristic && typeof s.heuristic === 'object' ? s.heuristic : null
    return (
      <div className="space-y-1.5">
        <p className="text-sm text-ink">
          Column <span className="font-bold">“{s.column}”</span>
        </p>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="rounded-card border border-rule bg-paper px-2 py-1 text-ink-2">
            <DiffLabel>Current role</DiffLabel>{' '}
            <span className="font-medium text-ink">
              {beforeRole ? roleLabel(beforeRole) : 'Unassigned'}
            </span>
          </span>
          <ArrowRight className="h-4 w-4 shrink-0 text-accent" aria-hidden />
          <span className="rounded-card border border-accent bg-paper px-2 py-1 text-ink-2">
            <DiffLabel>Suggested role</DiffLabel>{' '}
            <span className="font-bold text-ink">{roleLabel(afterRole)}</span>
          </span>
        </div>
        {heuristic?.role ? (
          <p className="text-[11px] text-muted">
            Heuristic hint: {roleLabel(heuristic.role)}
            {heuristic.method ? ` via ${heuristic.method}` : ''}
            {typeof heuristic.confidence === 'number'
              ? ` (${Math.round(heuristic.confidence * 100)}%)`
              : ''}{' '}
            — not applied until you accept.
          </p>
        ) : null}
      </div>
    )
  }

  if (s.type === 'exclude_column') {
    const beforeExcluded = s.before?.excluded === true
    const afterExcluded = s.after?.excluded !== false
    return (
      <div className="space-y-1.5">
        <p className="text-sm text-ink">
          Column <span className="font-bold">“{s.column}”</span>
        </p>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="rounded-card border border-rule bg-paper px-2 py-1 text-ink-2">
            <DiffLabel>Before</DiffLabel>{' '}
            <span className="font-medium text-ink">
              {beforeExcluded ? 'Excluded from import' : 'Kept as custom attribute'}
            </span>
          </span>
          <ArrowRight className="h-4 w-4 shrink-0 text-accent" aria-hidden />
          <span className="rounded-card border border-accent bg-paper px-2 py-1 text-ink-2">
            <DiffLabel>After</DiffLabel>{' '}
            <span className="font-bold text-ink">
              {afterExcluded ? 'Excluded from import' : 'Kept as custom attribute'}
            </span>
          </span>
        </div>
      </div>
    )
  }

  if (s.type === 'fill_activity') {
    const neighbours = Array.isArray(s.neighbours) ? s.neighbours : []
    return (
      <div className="space-y-2">
        <p className="text-xs text-muted">
          Source row <span className="num font-bold text-ink">{s.source_row}</span>
          {s.case_id ? (
            <>
              {' '}
              · Case <span className="font-bold text-ink">{s.case_id}</span>
            </>
          ) : null}
        </p>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="rounded-card border border-rule bg-paper px-2 py-1 text-ink-2">
            <DiffLabel>Before</DiffLabel>{' '}
            <span className="font-medium text-ink">{rawValueText(s.before?.activity)}</span>
          </span>
          <ArrowRight className="h-4 w-4 shrink-0 text-accent" aria-hidden />
          <span className="rounded-card border border-accent bg-paper px-2 py-1 text-ink-2">
            <DiffLabel>After</DiffLabel>{' '}
            <span className="font-bold text-ink">{s.after?.activity ?? s.activity}</span>
          </span>
        </div>
        {neighbours.length > 0 ? (
          <div>
            <p className="text-xs font-medium text-muted">Neighbouring events in this case</p>
            <ul className="mt-1 flex flex-wrap gap-1.5">
              {neighbours.map((n, i) => (
                <li
                  key={`${n?.source_row ?? i}-${i}`}
                  className="inline-flex items-center gap-1 rounded-pill border border-rule bg-paper px-2 py-0.5 text-xs text-ink-2"
                >
                  <span className="text-muted">
                    {n?.relation === 'before' ? 'before' : 'after'}
                  </span>
                  <span className="num">row {n?.source_row}</span>
                  <span className="text-ink">“{n?.activity}”</span>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="text-xs text-muted">No neighbouring events in this case.</p>
        )}
      </div>
    )
  }

  if (s.type === 'exclude_row') {
    const reasons = Array.isArray(s.reasons) ? s.reasons : []
    return (
      <div className="space-y-1.5">
        <p className="text-xs text-muted">
          Source row <span className="num font-bold text-ink">{s.source_row}</span>
          {s.case_id ? (
            <>
              {' '}
              · Case <span className="font-bold text-ink">{s.case_id}</span>
            </>
          ) : null}
        </p>
        {reasons.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {reasons.map((reason) => (
              <span
                key={reason}
                className="inline-flex rounded-pill border border-error px-2 py-0.5 text-xs font-medium text-error"
              >
                {REASON_LABELS[reason] ?? reason}
              </span>
            ))}
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="rounded-card border border-rule bg-paper px-2 py-1 text-ink-2">
            <DiffLabel>Before</DiffLabel>{' '}
            <span className="font-medium text-ink">Included (invalid row)</span>
          </span>
          <ArrowRight className="h-4 w-4 shrink-0 text-accent" aria-hidden />
          <span className="rounded-card border border-accent bg-paper px-2 py-1 text-ink-2">
            <DiffLabel>After</DiffLabel>{' '}
            <span className="font-bold text-ink">Excluded from import</span>
          </span>
        </div>
      </div>
    )
  }

  if (s.type === 'merge_activities') {
    const aliases = Object.entries(s.aliases && typeof s.aliases === 'object' ? s.aliases : {})
    const before = Array.isArray(s.before?.activities) ? s.before.activities : []
    const after = Array.isArray(s.after?.activities) ? s.after.activities : []
    return (
      <div className="space-y-2">
        {aliases.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 text-xs text-ink-2">
            <DiffLabel>Merge</DiffLabel>
            {aliases.map(([from, to]) => (
              <span
                key={from}
                className="inline-flex items-center gap-1 rounded-card border border-accent bg-paper px-2 py-0.5"
              >
                “{from}” <ArrowRight className="h-3 w-3" aria-hidden /> “{to}”
              </span>
            ))}
          </div>
        )}
        <div className="grid gap-2 sm:grid-cols-2">
          <div className="rounded-card border border-rule bg-paper px-2.5 py-2">
            <DiffLabel>Before</DiffLabel>
            <div className="mt-1">
              <ActivityCountList activities={before} emptyLabel="No activities before" />
            </div>
          </div>
          <div className="rounded-card border border-accent bg-paper px-2.5 py-2">
            <DiffLabel>After</DiffLabel>
            <div className="mt-1">
              <ActivityCountList activities={after} emptyLabel="No activities after" />
            </div>
          </div>
        </div>
      </div>
    )
  }

  return null
}

function suggestionKey(suggestion) {
  return suggestion?.id ?? `${suggestion?.type ?? 'suggestion'}-${suggestion?.title ?? ''}`
}

function SuggestionCard({ item, accepted = false, onAccept, onDismiss, onUndo, busy }) {
  const s = item.suggestion
  const affected = typeof s.affected_rows === 'number' ? s.affected_rows : 1
  const hasConfidence = typeof s.confidence === 'number' && Number.isFinite(s.confidence)
  const pct = confidencePercent(s.confidence)
  const confText = hasConfidence ? confidenceLabel(s.confidence) : 'Confidence unavailable'
  const disabledReason = !accepted && !item.canApply ? item.reason : null
  const note = item.note

  return (
    <article
      className={`rounded-card border px-4 py-3 ${
        accepted ? 'border-success bg-paper' : 'border-rule bg-paper'
      }`}
      aria-label={`${TYPE_META[s.type]?.group ?? 'Fix'} card: ${s.title ?? s.type}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-bold text-ink">
            {s.title ?? s.type}
            {accepted && (
              <span className="ml-2 inline-flex items-center gap-1 rounded-pill border border-success px-2 py-0.5 text-[11px] font-medium text-success align-middle">
                <Check className="h-3 w-3" aria-hidden /> Accepted
              </span>
            )}
          </p>
          {s.why && <p className="mt-1 text-xs text-ink-2">{s.why}</p>}
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <span className="text-xs font-medium text-ink-2">{confText}</span>
          {hasConfidence && (
            <div className="h-1.5 w-24 overflow-hidden rounded-pill bg-paper-3" aria-hidden>
              <div
                className={`h-full rounded-pill ${accepted ? 'bg-success' : 'bg-accent'}`}
                style={{ width: `${pct}%` }}
              />
            </div>
          )}
        </div>
      </div>

      <p className="mt-2 text-xs text-muted">
        Affects <span className="num font-medium text-ink-2">{affected}</span> row
        {affected === 1 ? '' : 's'}
      </p>

      <div className="mt-2 rounded-card border border-rule bg-paper-2 px-3 py-2">
        <SuggestionDiff suggestion={s} currentDelimiter={item.currentDelimiter} />
      </div>

      {note && <p className="mt-2 text-xs text-muted">{note}</p>}

      {disabledReason && <p className="mt-2 text-xs text-error">{disabledReason}</p>}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {accepted ? (
          onUndo ? (
            <button
              type="button"
              onClick={() => onUndo(item.record)}
              disabled={busy}
              aria-label={`Undo accepted suggestion: ${s.title ?? s.type}`}
              className="inline-flex h-8 items-center gap-1.5 rounded-card border border-rule px-3 text-xs font-medium whitespace-nowrap text-ink hover:border-accent disabled:opacity-50"
            >
              <Undo2 className="h-3.5 w-3.5" aria-hidden /> Undo
            </button>
          ) : null
        ) : (
          <>
            <button
              type="button"
              onClick={() => onAccept(s)}
              disabled={busy || !item.canApply}
              aria-label={`Accept suggestion: ${s.title ?? s.type}`}
              className="inline-flex h-8 items-center gap-1.5 rounded-card bg-accent px-3 text-xs font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Check className="h-3.5 w-3.5" aria-hidden /> Accept
            </button>
            <button
              type="button"
              onClick={() => onDismiss(s)}
              aria-label={`Dismiss suggestion: ${s.title ?? s.type}`}
              className="inline-flex h-8 items-center gap-1.5 rounded-card border border-rule px-3 text-xs font-medium whitespace-nowrap text-ink hover:border-accent"
            >
              <X className="h-3.5 w-3.5" aria-hidden /> Dismiss
            </button>
          </>
        )}
      </div>
    </article>
  )
}

export default function FixSuggestionsPanel({
  step,
  items = [],
  acceptedItems = [],
  loading = false,
  error = null,
  meta = null,
  coverage = null,
  busy = false,
  hideWhenEmpty = false,
  emptyMessage = 'No fix suggestions for the current state.',
  onAccept,
  onDismiss,
  onAcceptAll,
  onUndo,
  onRefresh,
  onRetry,
  className = '',
}) {
  const typeOrder = TYPE_ORDER_BY_STEP[step] ?? []
  const groups = typeOrder
    .map((type) => ({
      type,
      meta: TYPE_META[type],
      items: items.filter((item) => item.suggestion?.type === type),
    }))
    .filter((group) => group.items.length > 0)

  if (hideWhenEmpty && !loading && !error && groups.length === 0 && acceptedItems.length === 0) {
    return null
  }

  const ruleReason = meta?.source === 'rule_based' ? meta?.fallback_reason ?? '' : ''
  const localOnlyReason = [
    'AI is off',
    'Auto-generation is off',
    'No provider or model selected',
  ].includes(ruleReason)
  const sourceLabel =
    meta?.source === 'ai'
      ? `AI${meta.model ? ` · ${meta.model}` : meta.model_id ? ` · ${meta.model_id}` : ''}`
      : meta?.source === 'rule_based'
        ? 'Rule-based'
        : null

  return (
    <section
      className={`rounded-card border border-rule bg-paper-2 px-4 py-3 ${className}`}
      aria-label="Suggested fixes"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="inline-flex items-center gap-1.5 text-sm font-bold text-ink">
            <Sparkles className="h-4 w-4 text-accent" aria-hidden /> Suggested fixes
          </h3>
          {sourceLabel && (
            <span className="rounded-pill border border-rule bg-paper px-2 py-0.5 text-[11px] text-muted">
              {sourceLabel}
            </span>
          )}
          {ruleReason && (
            <span className="text-[11px] text-muted">
              {localOnlyReason
                ? `Local suggestions (${ruleReason}) — use Refresh suggestions to ask AI`
                : `AI unavailable: ${ruleReason}`}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading || busy}
          className="inline-flex items-center gap-1.5 text-xs font-medium text-accent underline disabled:opacity-50"
        >
          <RefreshCw
            className={`h-3.5 w-3.5 ${loading ? 'motion-safe:animate-spin' : ''}`}
            aria-hidden
          />
          Refresh suggestions
        </button>
      </div>

      {step === 3 && coverage && (
        <p className="mt-1.5 text-xs text-muted">
          Invalid-row suggestions cover the first{' '}
          <span className="num">{coverage.reviewed}</span> invalid rows shown by the API (
          <span className="num">{coverage.total}</span> total).
          {coverage.truncated
            ? ` Additional invalid rows beyond those first ${coverage.reviewed} were not reviewed (the API returns at most 100 invalid rows).`
            : ''}{' '}
          Activity fill-in cards appear only for rows marked fixable (missing Activity only).
        </p>
      )}
      {step === 3 && !coverage && (
        <p className="mt-1.5 text-xs text-muted">
          Activity fill-in cards appear only for rows marked fixable (missing Activity only);
          invalid-row suggestions never cover rows beyond the API sample.
        </p>
      )}

      {loading && (
        <p role="status" className="mt-2 inline-flex items-center gap-2 text-xs text-muted">
          <RefreshCw className="h-3.5 w-3.5 motion-safe:animate-spin" aria-hidden />
          Suggesting fixes…
        </p>
      )}

      {!loading && error && (
        <div
          role="alert"
          className="mt-2 flex flex-wrap items-center gap-2 rounded-card border border-rule bg-paper px-3 py-2 text-xs text-ink-2"
        >
          <AlertTriangle className="h-4 w-4 shrink-0 text-accent" aria-hidden />
          <span>Fix suggestions unavailable: {error}</span>
          <button type="button" onClick={onRetry} className="font-medium text-accent underline">
            Retry
          </button>
        </div>
      )}

      {!loading && !error && groups.length === 0 && acceptedItems.length === 0 && (
        <p className="mt-2 text-xs text-muted">{emptyMessage}</p>
      )}

      {groups.length > 0 && (
        <div className="mt-3 space-y-4">
          {groups.map((group) => {
            const actionable = group.items.filter((item) => item.canApply).map((item) => item.suggestion)
            return (
              <div key={group.type}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs font-bold tracking-wide text-muted uppercase">
                    {group.meta.group}{' '}
                    <span className="num font-normal">({group.items.length})</span>
                  </p>
                  <button
                    type="button"
                    onClick={() => onAcceptAll(group.type, actionable)}
                    disabled={busy || actionable.length === 0}
                    className="inline-flex h-8 items-center rounded-card border border-accent px-2.5 text-xs font-medium whitespace-nowrap text-accent hover:bg-paper disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {group.meta.acceptAll}
                  </button>
                </div>
                <div className="mt-2 space-y-2">
                  {group.items.map((item) => (
                    <SuggestionCard
                      key={suggestionKey(item.suggestion)}
                      item={item}
                      onAccept={onAccept}
                      onDismiss={onDismiss}
                      busy={busy}
                    />
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {acceptedItems.length > 0 && (
        <div className="mt-4">
          <p className="text-xs font-bold tracking-wide text-muted uppercase">
            Accepted <span className="num font-normal">({acceptedItems.length})</span>
          </p>
          <div className="mt-2 space-y-2">
            {acceptedItems.map((item) => (
              <SuggestionCard
                key={`accepted-${suggestionKey(item.suggestion)}-${item.record?.step ?? ''}`}
                item={item}
                accepted
                onUndo={onUndo}
                busy={busy}
              />
            ))}
          </div>
        </div>
      )}
    </section>
  )
}
