import { AlertTriangle, Check, Circle, LoaderCircle } from 'lucide-react'

export function traceStatusKind(status) {
  const value = String(status ?? '').toLowerCase()
  if (['done', 'ok', 'success', 'completed', 'complete', 'finished'].includes(value)) return 'done'
  if (['error', 'failed', 'failure', 'cancelled', 'canceled'].includes(value)) return 'error'
  if (['running', 'active', 'started', 'in_progress'].includes(value)) return 'running'
  return 'pending'
}

function TraceIcon({ kind }) {
  if (kind === 'done') return <Check className="h-4 w-4 text-success" aria-hidden />
  if (kind === 'error') return <AlertTriangle className="h-4 w-4 text-error" aria-hidden />
  if (kind === 'running') {
    return <LoaderCircle className="h-4 w-4 text-accent motion-safe:animate-spin" aria-hidden />
  }
  return <Circle className="h-3.5 w-3.5 text-muted" aria-hidden />
}

// Live activity trace published by a plan/ask job while it runs. Entries are
// plain strings from the API; nothing here uses dangerouslySetInnerHTML.
export function JobTrace({ trace }) {
  const items = Array.isArray(trace)
    ? trace.filter((entry) => entry && typeof entry === 'object')
    : []
  if (items.length === 0) return null
  return (
    <div
      className="rounded-card border border-rule bg-paper px-3 py-2.5"
      aria-live="polite"
      aria-label="Activity trace"
    >
      <ol className="space-y-2">
        {items.map((entry, index) => {
          const kind = traceStatusKind(entry.status)
          const label = typeof entry.label === 'string' && entry.label ? entry.label : entry.tool || 'Step'
          const statusWord =
            kind === 'done' ? 'done' : kind === 'error' ? 'failed' : kind === 'running' ? 'running' : 'pending'
          return (
            <li key={`${index}-${label}`} className="flex items-start gap-2.5 text-sm">
              <span className="mt-0.5 shrink-0">
                <TraceIcon kind={kind} />
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex flex-wrap items-baseline gap-x-2">
                  <span className={kind === 'pending' ? 'text-muted' : 'font-medium text-ink-2'}>
                    {label}
                  </span>
                  {entry.tool && entry.tool !== label && (
                    <span className="font-outlier text-xs text-muted">{entry.tool}</span>
                  )}
                  <span className="visually-hidden">: {statusWord}</span>
                </span>
                {entry.detail && (
                  <span className="mt-0.5 block text-xs break-words text-muted">{entry.detail}</span>
                )}
              </span>
            </li>
          )
        })}
      </ol>
    </div>
  )
}
