import { useCallback, useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  Bot,
  ChevronDown,
  ChevronRight,
  CircleSlash,
  MessageSquarePlus,
  RefreshCw,
  Send,
  Settings,
  Square,
  Trash2,
  Wrench,
} from 'lucide-react'
import {
  cancelAiJob,
  createChatConversation,
  deleteChatConversation,
  fetchAiJob,
  fetchChatConversation,
  fetchChatConversations,
  sendChatMessage,
} from '../api'
import { isAiConfigured, isAiReady } from './aiFacts'

const POLL_MS = 500
const SUGGESTIONS = [
  'Where do cases wait the longest, and why does it matter?',
  'Compare the main variant with a slower variant.',
  'Use run_python to compute the total waiting implied by the busiest edges.',
]

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))
const isActiveState = (state) => state === 'queued' || state === 'running'
const newId = () =>
  typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID()
    : `chat-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`

function timeLabel(iso) {
  const d = iso ? new Date(iso) : null
  if (!d || Number.isNaN(d.getTime())) return ''
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

// One tool call, trading-chat style: collapsed name row with ok/error badge,
// expandable to the (capped) input and result.
export function ToolItem({ tool }) {
  const [open, setOpen] = useState(false)
  const name = tool?.tool || tool?.name || 'tool'
  const label = tool?.label && tool.tool !== tool.label ? tool.label : ''
  const status = String(tool?.status ?? '').toLowerCase()
  const ok = status === 'completed' || status === 'done' || status === 'ok'
  const running = status === 'running' || status === 'queued' || status === 'pending'
  const hasInput = tool?.input !== undefined && tool?.input !== null
  const hasResult = tool?.result !== undefined && tool?.result !== null
  const detail = typeof tool?.detail === 'string' && tool.detail ? tool.detail : ''
  const render = (value) => (typeof value === 'string' ? value : JSON.stringify(value, null, 2))
  const preClass =
    'max-h-64 max-w-full overflow-auto whitespace-pre-wrap break-words px-3 py-2 font-outlier text-[11px] text-muted'
  return (
    <div className="min-w-0 max-w-full rounded-card border border-rule bg-paper">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full min-w-0 items-center gap-2 px-3 py-2 text-left text-xs text-ink-2"
      >
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden />
        )}
        <Wrench className="h-3.5 w-3.5 shrink-0 text-accent" aria-hidden />
        <span className="min-w-0 flex-1 truncate font-outlier font-bold text-accent">{name}</span>
        {label && <span className="hidden max-w-48 truncate text-muted sm:inline">{label}</span>}
        <span className="shrink-0">
          {running ? (
            <span className="rounded-pill border border-rule px-2 py-0.5 text-[11px] font-bold text-muted">
              running
            </span>
          ) : ok ? (
            <span className="rounded-pill border border-accent px-2 py-0.5 text-[11px] font-bold text-accent">
              ok
            </span>
          ) : (
            <span className="rounded-pill border border-error px-2 py-0.5 text-[11px] font-bold text-error">
              error
            </span>
          )}
        </span>
      </button>
      {open && (
        <div className="border-t border-rule">
          {hasResult ? (
            <>
              <div className="px-3 pt-2 pb-1 text-[11px] font-bold tracking-wide text-muted uppercase">
                Result
              </div>
              <pre className={preClass}>{render(tool.result)}</pre>
            </>
          ) : detail ? (
            <>
              <div className="px-3 pt-2 pb-1 text-[11px] font-bold tracking-wide text-muted uppercase">
                Result
              </div>
              <pre className={preClass}>{detail}</pre>
            </>
          ) : null}
          {hasInput && (
            <>
              <div className="px-3 pt-2 pb-1 text-[11px] font-bold tracking-wide text-muted uppercase">
                Input
              </div>
              <pre className={preClass}>{render(tool.input)}</pre>
            </>
          )}
          {!hasResult && !detail && !hasInput && <pre className={preClass}>{render(tool)}</pre>}
        </div>
      )}
    </div>
  )
}

function AssistantMessage({ message, onRetry, onStop, onOpenSettings }) {
  const streaming = message.status === 'streaming'
  const failed = message.status === 'error'
  const cancelled = message.status === 'cancelled'
  return (
    <div className="flex min-w-0 gap-2">
      <div className="mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-card border border-rule bg-paper-3">
        <Bot className="h-4 w-4 text-accent" aria-hidden />
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-bold text-ink">Analyst</span>
          <span className="text-[11px] text-muted">
            {streaming
              ? message.step || 'working…'
              : cancelled
                ? 'cancelled'
                : failed
                  ? 'failed'
                  : timeLabel(message.createdAt)}
          </span>
          {streaming && onStop && (
            <button
              type="button"
              onClick={onStop}
              className="inline-flex items-center gap-1 rounded-card border border-rule px-2 py-1 text-[11px] font-bold text-ink hover:border-error hover:text-error"
            >
              <Square className="h-3 w-3" aria-hidden />
              Stop generating
            </button>
          )}
        </div>

        {message.content ? (
          <div className="mt-2 rounded-card border border-rule bg-paper px-3.5 py-3">
            <p className="text-sm leading-relaxed break-words whitespace-pre-wrap text-ink-2">
              {message.content}
            </p>
            {message.fallbackReason && (
              <p className="mt-2 border-t border-rule pt-2 text-xs text-muted">
                {message.fallbackReason}
              </p>
            )}
          </div>
        ) : streaming ? (
          <p className="mt-2 flex items-center gap-2 text-sm text-muted">
            <RefreshCw className="h-3.5 w-3.5 motion-safe:animate-spin" aria-hidden />
            Thinking…
          </p>
        ) : null}

        {failed && (
          <div className="mt-2 space-y-2">
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-card border border-error bg-paper px-3.5 py-3"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-error" aria-hidden />
              <p className="text-sm break-words text-ink-2">
                {message.error || 'The reply could not be generated.'}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => onRetry?.(message)}
                className="inline-flex h-9 items-center gap-2 rounded-card border border-rule px-3 text-sm font-bold text-ink hover:border-accent hover:text-accent"
              >
                <RefreshCw className="h-4 w-4" aria-hidden />
                Try again
              </button>
              {onOpenSettings && /ai is off|enable ai|provider|model|settings/i.test(message.error || '') && (
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="inline-flex h-9 items-center gap-2 rounded-card border border-rule px-3 text-sm font-bold text-ink hover:border-accent hover:text-accent"
                >
                  <Settings className="h-4 w-4" aria-hidden />
                  Open settings
                </button>
              )}
            </div>
          </div>
        )}

        {cancelled && (
          <div className="mt-2 flex items-center gap-2">
            <CircleSlash className="h-4 w-4 text-muted" aria-hidden />
            <span className="text-sm text-muted">Reply cancelled.</span>
            <button
              type="button"
              onClick={() => onRetry?.(message)}
              className="inline-flex h-8 items-center gap-1.5 rounded-card border border-rule px-2.5 text-xs font-bold text-ink hover:border-accent hover:text-accent"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden />
              Try again
            </button>
          </div>
        )}

        {Array.isArray(message.tools) && message.tools.length > 0 && (
          <div className="mt-2 space-y-1.5" aria-label="Tool calls">
            {message.tools.map((tool, i) => (
              <ToolItem key={`${tool.callId || tool.tool || 'tool'}-${i}`} tool={tool} />
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

// Conversations persist server-side in SQLite (db/app.db): the list and
// messages come from /api/chat/*, sending appends the user turn there and
// starts a chat job, and on completion the thread is refetched so the
// persisted assistant reply (with its tool calls) replaces the placeholder.
export default function ChatPanel({ analysisId = null, aiStatus = null, onOpenSettings }) {
  const [conversations, setConversations] = useState([])
  const [activeId, setActiveId] = useState(null)
  const [messages, setMessages] = useState([])
  const [loadingConversations, setLoadingConversations] = useState(false)
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)

  const tokenRef = useRef(0)
  const activeJobRef = useRef(null)
  const analysisRef = useRef(analysisId)
  analysisRef.current = analysisId
  const activeIdRef = useRef(null)
  activeIdRef.current = activeId
  // Keep the ref in sync synchronously at selection time: loadMessages
  // compares against it after an await, and the render-time assignment
  // above only runs once React re-renders with the new state.
  const setActiveIdSynced = useCallback((id) => {
    activeIdRef.current = id
    setActiveId(id)
  }, [])
  const scrollRef = useRef(null)
  const inputRef = useRef(null)

  const active = conversations.find((c) => c.id === activeId) || null

  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTo({ top: el.scrollHeight })
  }, [messages, activeId])

  const stopPolling = useCallback(() => {
    tokenRef.current += 1
    const jobId = activeJobRef.current
    activeJobRef.current = null
    if (jobId) cancelAiJob(jobId).catch(() => {})
  }, [])

  useEffect(() => {
    return () => stopPolling()
  }, [stopPolling])

  const loadMessages = useCallback(async (conversationId) => {
    const body = await fetchChatConversation(conversationId)
    const conversation = body?.conversation
    if (!conversation) return null
    if (activeIdRef.current === conversationId) setMessages(conversation.messages || [])
    setConversations((prev) =>
      prev.map((c) =>
        c.id === conversation.id
          ? { ...c, title: conversation.title, updatedAt: conversation.updatedAt }
          : c,
      ),
    )
    return conversation
  }, [])

  const loadConversations = useCallback(async () => {
    if (!analysisId) return []
    setLoadingConversations(true)
    try {
      const body = await fetchChatConversations(analysisId)
      const list = Array.isArray(body?.conversations) ? body.conversations : []
      setConversations(list)
      return list
    } catch {
      setConversations([])
      return []
    } finally {
      setLoadingConversations(false)
    }
  }, [analysisId])

  // New analysis: drop the previous thread and load this log's conversations.
  useEffect(() => {
    stopPolling()
    setSending(false)
    setDraft('')
    setConversations([])
    setActiveIdSynced(null)
    setMessages([])
    if (!analysisId) return undefined
    let cancelled = false
    loadConversations().then((list) => {
      if (cancelled || !list[0]) return
      setActiveIdSynced(list[0].id)
      loadMessages(list[0].id).catch(() => {})
    })
    return () => {
      cancelled = true
    }
  }, [analysisId, loadConversations, loadMessages, stopPolling])

  function patchPlaceholder(placeholderId, patch) {
    setMessages((prev) =>
      prev.map((m) => (m.id === placeholderId ? { ...m, ...patch } : m)),
    )
  }

  const runTurn = useCallback(
    async (conversationId, placeholderId, job) => {
      tokenRef.current += 1
      const token = tokenRef.current
      let snap = job
      activeJobRef.current = snap?.job_id || null
      while (snap && isActiveState(snap.state) && tokenRef.current === token) {
        patchPlaceholder(placeholderId, {
          tools: Array.isArray(snap.trace) ? snap.trace : [],
          step: typeof snap.step === 'string' ? snap.step : null,
        })
        await sleep(POLL_MS)
        if (tokenRef.current !== token) return
        try {
          snap = await fetchAiJob(snap.job_id)
        } catch (e) {
          if (tokenRef.current !== token) return
          patchPlaceholder(placeholderId, {
            status: 'error',
            error: e?.message || 'Lost contact while waiting for the reply.',
          })
          activeJobRef.current = null
          setSending(false)
          return
        }
      }
      if (tokenRef.current !== token) return
      activeJobRef.current = null
      if (snap?.state === 'done') {
        // The runner persisted the reply + tool calls; refetch the thread.
        try {
          await loadMessages(conversationId)
        } catch {
          const result = snap.result && typeof snap.result === 'object' ? snap.result : null
          patchPlaceholder(placeholderId, {
            status: 'done',
            content: typeof result?.answer === 'string' ? result.answer : '',
            fallbackReason:
              typeof result?.meta?.fallback_reason === 'string' ? result.meta.fallback_reason : null,
            tools: Array.isArray(snap.trace) ? snap.trace : [],
            step: null,
          })
        }
        loadConversations()
      } else if (snap?.state === 'cancelled') {
        patchPlaceholder(placeholderId, { status: 'cancelled', step: null })
      } else {
        patchPlaceholder(placeholderId, {
          status: 'error',
          error:
            typeof snap?.error === 'string' && snap.error
              ? snap.error
              : 'The reply could not be generated.',
          step: null,
          tools: Array.isArray(snap?.trace) ? snap.trace : [],
        })
      }
      setSending(false)
    },
    [loadConversations, loadMessages],
  )

  const handleStop = useCallback(async () => {
    const jobId = activeJobRef.current
    if (!jobId) return
    try {
      await cancelAiJob(jobId)
    } catch {
      // The poll loop will surface the final state or an error.
    }
  }, [])

  async function sendText(raw) {
    const text = String(raw ?? '').trim()
    if (!text || !analysisId || sending) return
    setSending(true)
    const now = new Date().toISOString()
    let conversationId = activeIdRef.current
    if (!conversationId) {
      try {
        const body = await createChatConversation(
          analysisId,
          text.length > 42 ? `${text.slice(0, 42)}…` : text,
        )
        conversationId = body?.conversation?.id
        if (body?.conversation) {
          setConversations((prev) => [body.conversation, ...prev])
          setActiveIdSynced(conversationId)
        }
      } catch {
        conversationId = null
      }
    }
    const placeholder = {
      id: newId(),
      role: 'assistant',
      content: '',
      tools: [],
      status: 'streaming',
      step: 'Sending…',
      createdAt: now,
    }
    if (!conversationId) {
      setMessages((prev) => [
        ...prev,
        { id: newId(), role: 'user', content: text, createdAt: now },
        { ...placeholder, status: 'error', error: 'Could not create a conversation. Is the API running?' },
      ])
      setSending(false)
      return
    }
    const optimisticUser = { id: newId(), role: 'user', content: text, createdAt: now }
    setMessages((prev) => [...prev, optimisticUser, placeholder])
    setDraft('')
    let sent
    try {
      sent = await sendChatMessage(conversationId, text)
    } catch (e) {
      patchPlaceholder(placeholder.id, {
        status: 'error',
        error: e?.message || 'Could not send the message. Check that the API is running.',
      })
      setSending(false)
      return
    }
    if (sent?.user_message) {
      setMessages((prev) =>
        prev.map((m) => (m.id === optimisticUser.id ? sent.user_message : m)),
      )
    }
    if (!sent?.job?.job_id) {
      patchPlaceholder(placeholder.id, { status: 'error', error: 'The API returned no chat job.' })
      setSending(false)
      return
    }
    void runTurn(conversationId, placeholder.id, sent.job)
  }

  function retryMessage(message) {
    if (sending) return
    const idx = messages.findIndex((m) => m.id === message.id)
    const previousUser = [...messages.slice(0, idx)]
      .reverse()
      .find((m) => m.role === 'user')
    if (!previousUser) return
    setMessages((prev) => prev.filter((m) => m.id !== message.id))
    void sendText(previousUser.content)
  }

  async function newConversation() {
    if (!analysisId || sending) return
    try {
      const body = await createChatConversation(analysisId, 'New conversation')
      if (body?.conversation) {
        setConversations((prev) => [body.conversation, ...prev])
        setActiveIdSynced(body.conversation.id)
        setMessages([])
        setDraft('')
        requestAnimationFrame(() => inputRef.current?.focus())
      }
    } catch {
      // Leave the current thread untouched.
    }
  }

  async function selectConversation(conversationId) {
    if (sending || conversationId === activeId) return
    setActiveIdSynced(conversationId)
    setMessages([])
    try {
      await loadMessages(conversationId)
    } catch {
      // Keep the empty thread; the list entry is still selected.
    }
  }

  async function deleteConversation() {
    if (!active || sending) return
    if (!window.confirm(`Delete "${active.title}"?`)) return
    const deletedId = active.id
    try {
      await deleteChatConversation(deletedId)
    } catch {
      return
    }
    const remaining = conversations.filter((c) => c.id !== deletedId)
    setConversations(remaining)
    setMessages([])
    if (remaining[0]) {
      setActiveIdSynced(remaining[0].id)
      loadMessages(remaining[0].id).catch(() => {})
    } else {
      setActiveIdSynced(null)
    }
  }

  const aiConfigured = isAiConfigured(aiStatus)
  const aiReady = isAiReady(aiStatus)

  return (
    <div className="space-y-4">
      <div>
        <h1>Chat</h1>
        <p className="lead mt-3">
          Talk about this log with the AI analyst. It can inspect facts and run sandboxed Python
          calculations — every tool call is shown under its reply.
        </p>
      </div>

      {!analysisId && (
        <p
          role="alert"
          className="rounded-card border border-error bg-paper px-3 py-2 text-sm text-error"
        >
          Analysis id unavailable — restart the API to chat about this log.
        </p>
      )}
      {analysisId && aiStatus && !aiReady && (
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-card border border-rule bg-paper-2 px-3 py-2 text-sm text-muted">
          <AlertTriangle className="h-4 w-4 shrink-0 text-muted" aria-hidden />
          <span>
            {aiConfigured ? 'The AI sidecar is not ready.' : 'AI is off or no provider/model is selected.'}{' '}
            Chat needs AI enabled in Settings.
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

      <div className="grid min-w-0 items-start gap-3 lg:grid-cols-[260px_minmax(0,1fr)]">
        <aside className="flex max-h-52 min-w-0 flex-col rounded-card border border-rule bg-paper-2 lg:max-h-[70vh]">
          <div className="flex items-center justify-between border-b border-rule px-3 py-2">
            <span className="text-xs font-bold tracking-wide text-muted uppercase">Conversations</span>
            <button
              type="button"
              onClick={newConversation}
              disabled={!analysisId || sending}
              className="inline-flex items-center gap-1.5 rounded-card border border-rule px-2 py-1 text-xs font-bold text-ink hover:border-accent hover:text-accent disabled:opacity-50"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" aria-hidden />
              New
            </button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-2">
            {loadingConversations && conversations.length === 0 ? (
              <p className="p-3 text-xs text-muted">Loading conversations…</p>
            ) : conversations.length === 0 ? (
              <p className="p-3 text-xs text-muted">No conversations yet for this log.</p>
            ) : (
              conversations.map((c) => {
                const isActive = active?.id === c.id
                return (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => selectConversation(c.id)}
                    aria-current={isActive ? 'true' : undefined}
                    className={`mb-1 w-full rounded-card border px-3 py-2 text-left ${
                      isActive ? 'border-accent bg-paper-3' : 'border-transparent hover:bg-paper'
                    }`}
                  >
                    <div className="truncate text-sm font-bold text-ink">{c.title}</div>
                    <div className="truncate text-[11px] text-muted">
                      {c.lastMessage || 'no messages'}
                    </div>
                  </button>
                )
              })
            )}
          </div>
        </aside>

        <section className="flex min-h-[60vh] max-h-[75dvh] min-w-0 flex-col rounded-card border border-rule bg-paper-2 lg:max-h-[70vh]">
          <div className="flex items-center justify-between gap-2 border-b border-rule px-4 py-2">
            <div className="min-w-0">
              <div className="truncate text-sm font-bold text-ink">
                {active?.title || 'Select a conversation'}
              </div>
              <div className="truncate text-[11px] text-muted">
                {active?.updatedAt
                  ? `updated ${new Date(active.updatedAt).toLocaleString()}`
                  : '—'}
              </div>
            </div>
            {active && (
              <button
                type="button"
                onClick={deleteConversation}
                disabled={sending}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-card border border-rule px-2.5 py-1.5 text-xs font-bold text-error hover:border-error disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden />
                Delete
              </button>
            )}
          </div>

          <div ref={scrollRef} className="min-h-0 min-w-0 flex-1 space-y-5 overflow-y-auto px-4 py-4">
            {messages.length === 0 ? (
              <div className="rounded-card border border-dashed border-rule bg-paper px-4 py-5">
                <p className="text-sm font-bold text-ink">Ask about this process</p>
                <p className="mt-1 text-sm text-muted">
                  Try one of these, or type your own question below.
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  {SUGGESTIONS.map((suggestion) => (
                    <button
                      key={suggestion}
                      type="button"
                      disabled={!analysisId || sending}
                      onClick={() => sendText(suggestion)}
                      className="rounded-pill border border-rule bg-paper-2 px-3 py-1.5 text-xs font-medium text-ink-2 hover:border-accent hover:text-accent disabled:opacity-50"
                    >
                      {suggestion}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((msg) =>
                msg.role === 'user' ? (
                  <div key={msg.id} className="flex min-w-0 justify-end">
                    <div className="min-w-0 max-w-[85%] rounded-card border border-rule bg-paper-3 px-3.5 py-2.5">
                      <div className="text-sm break-words whitespace-pre-wrap text-ink">
                        {msg.content}
                      </div>
                      <div className="mt-1 text-[10px] text-muted">{timeLabel(msg.createdAt)}</div>
                    </div>
                  </div>
                ) : (
                  <AssistantMessage
                    key={msg.id}
                    message={msg}
                    onRetry={retryMessage}
                    onStop={sending ? handleStop : null}
                    onOpenSettings={onOpenSettings}
                  />
                ),
              )
            )}
            {sending && messages.at(-1)?.status !== 'streaming' && (
              <div className="flex items-center gap-2 text-xs text-muted">
                <RefreshCw className="h-3 w-3 motion-safe:animate-spin" aria-hidden />
                working…
              </div>
            )}
          </div>

          <div className="min-w-0 border-t border-rule p-3">
            <div className="flex min-w-0 items-end gap-2">
              <label htmlFor="chat-draft" className="visually-hidden">
                Message the analyst
              </label>
              <textarea
                id="chat-draft"
                ref={inputRef}
                className="max-h-40 min-h-[44px] min-w-0 flex-1 resize-y rounded-card border border-rule bg-paper px-3 py-2.5 text-sm text-ink placeholder:text-muted disabled:opacity-60"
                rows={2}
                placeholder={analysisId ? 'Ask about this process…' : 'No analysis loaded'}
                value={draft}
                disabled={!analysisId || sending}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    sendText(draft)
                  }
                }}
              />
              <button
                type="button"
                onClick={() => sendText(draft)}
                disabled={!analysisId || sending || !draft.trim()}
                className="inline-flex h-10 shrink-0 items-center gap-2 rounded-card bg-accent px-4 text-sm font-bold text-accent-ink hover:bg-accent-2 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Send className="h-4 w-4" aria-hidden />
                Send
              </button>
              {sending && (
                <button
                  type="button"
                  onClick={handleStop}
                  className="inline-flex h-10 shrink-0 items-center gap-2 rounded-card border border-rule px-3 text-sm font-bold text-ink hover:border-error hover:text-error"
                >
                  <Square className="h-4 w-4" aria-hidden />
                  Stop
                </button>
              )}
            </div>
            <p className="mt-1.5 text-[11px] text-muted">
              Enter to send · Shift+Enter for a new line. Conversations are stored in the local
              SQLite database (db/app.db), per analysis.
            </p>
          </div>
        </section>
      </div>
    </div>
  )
}
