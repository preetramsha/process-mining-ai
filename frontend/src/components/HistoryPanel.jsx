import { ArrowRight, Check, Link2, X } from 'lucide-react'
import Panel from './Panel'

// Recent uploads (served from the API cache). Reopening one restores its
// analysis without re-processing the file; the link button copies a
// bookmarkable URL (?upload=<uuid>). Shown as its own view from the
// left navbar.
export default function HistoryPanel({
  items = [],
  loading = false,
  error = null,
  loadingId = null,
  copiedId = null,
  onOpen,
  onCopy,
  onClear,
  onClose,
}) {
  return (
    <Panel
      title="Recent uploads"
      subtitle="Cached imports — reopening one restores its data without re-processing the file. Use a row's link button to copy a bookmarkable URL (?upload=<uuid>)."
      actions={
        <div className="flex items-center gap-2">
          {items.length > 0 && (
            <button
              type="button"
              onClick={onClear}
              className="text-sm font-medium text-error hover:underline"
            >
              Clear history
            </button>
          )}
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              aria-label="Close history"
              className="rounded-card border border-rule p-1.5 text-muted hover:text-ink"
            >
              <X className="h-4 w-4" aria-hidden />
            </button>
          )}
        </div>
      }
    >
      {error && (
        <p role="alert" className="text-sm text-error">
          {error}
        </p>
      )}
      {loading && items.length === 0 && <p className="text-sm text-muted">Loading history…</p>}
      {!loading && !error && items.length === 0 && (
        <p className="text-sm text-muted">
          No files have been imported yet. Upload an event log and it will appear here.
        </p>
      )}
      {items.length > 0 && (
        <ul className="divide-y divide-rule">
          {items.map((item) => (
            <li key={item.id} className="flex items-center gap-2 py-1">
              <button
                type="button"
                disabled={loadingId === item.id}
                onClick={() => onOpen?.(item)}
                className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-1 py-2 text-left disabled:opacity-60"
              >
                <span className="min-w-0 flex-1 basis-56">
                  <span className="block truncate text-sm font-bold text-ink">{item.filename}</span>
                  <span className="mt-0.5 block text-xs text-muted">
                    {item.format} · {new Date(item.imported_at).toLocaleString()} ·{' '}
                    <span className="num">{item.rows}</span> rows
                  </span>
                </span>
                <span className="num text-xs whitespace-nowrap text-muted">
                  {item.cases} cases · {item.events} events · {item.activities} activities
                </span>
                <span className="inline-flex items-center gap-1 text-sm font-bold whitespace-nowrap text-accent">
                  {loadingId === item.id ? 'Loading…' : 'Load data'}
                  <ArrowRight className="h-4 w-4" aria-hidden />
                </span>
              </button>
              <button
                type="button"
                onClick={() => onCopy?.(item)}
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
  )
}
