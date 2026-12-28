import { Bot, History, LayoutDashboard, MessageSquare, Settings } from 'lucide-react'

// Left-side navbar: Dashboard / Chat / History / Settings, with the API
// state pinned at the bottom. Icon rail on small screens, labelled rail
// on large ones. Pure presentational; App owns the view state.
const ITEMS = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'chat', label: 'Chat', icon: MessageSquare },
  { id: 'history', label: 'History', icon: History },
  { id: 'settings', label: 'Settings', icon: Settings },
]

export default function LeftNav({ view, onNavigate, historyCount = 0, apiOnline = false }) {
  return (
    <nav
      aria-label="Primary"
      className="fixed inset-y-0 left-0 z-40 flex w-[76px] flex-col border-r border-rule bg-paper lg:w-56"
    >
      <div className="border-b border-rule px-2 py-4 lg:px-5">
        <span className="hidden text-base font-bold whitespace-nowrap text-ink lg:inline">
          Process Mining AI
        </span>
        <span aria-hidden className="flex justify-center lg:hidden">
          <Bot className="h-6 w-6 text-accent" />
        </span>
      </div>

      <div className="flex flex-col gap-1 p-2 lg:p-3" role="list">
        {ITEMS.map(({ id, label, icon: Icon }) => {
          const active = view === id
          return (
            <button
              key={id}
              type="button"
              role="listitem"
              onClick={() => onNavigate?.(id)}
              aria-current={active ? 'page' : undefined}
              aria-pressed={active}
              title={label}
              className={`relative flex items-center justify-center gap-2.5 rounded-card px-2 py-2.5 text-sm font-bold whitespace-nowrap transition-colors lg:justify-start lg:px-3 ${
                active
                  ? 'border border-accent bg-paper-3 text-accent'
                  : 'border border-transparent text-muted hover:border-rule hover:text-ink'
              }`}
            >
              <Icon className="h-5 w-5 shrink-0" aria-hidden />
              <span className="hidden lg:inline">{label}</span>
              <span className="sr-only lg:hidden">{label}</span>
              {id === 'history' && historyCount > 0 && (
                <span className="num absolute top-1 right-1 inline-flex h-5 min-w-5 items-center justify-center rounded-pill bg-accent px-1.5 text-xs font-bold text-accent-ink lg:static lg:ml-auto">
                  {historyCount}
                </span>
              )}
            </button>
          )
        })}
      </div>

      <div className="mt-auto border-t border-rule p-2 lg:p-3">
        <span
          role="status"
          className={`flex items-center justify-center gap-2 rounded-pill border px-2 py-1.5 text-xs font-medium whitespace-nowrap lg:justify-start lg:px-3 lg:text-sm ${
            apiOnline ? 'border-accent text-ink' : 'border-error text-error'
          }`}
          title={apiOnline ? 'API online' : 'API offline'}
        >
          <span className="relative flex h-2 w-2 shrink-0" aria-hidden>
            {apiOnline && (
              <span className="motion-safe:animate-ping absolute inline-flex h-full w-full rounded-pill bg-accent opacity-60" />
            )}
            <span
              className={`relative inline-flex h-2 w-2 rounded-pill ${apiOnline ? 'bg-accent' : 'bg-error'}`}
            />
          </span>
          <span className="hidden lg:inline">{apiOnline ? 'API online' : 'API offline'}</span>
          <span className="sr-only lg:hidden">{apiOnline ? 'API online' : 'API offline'}</span>
        </span>
      </div>
    </nav>
  )
}
