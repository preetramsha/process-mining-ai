import { useEffect, useMemo, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CircleCheck,
  Eye,
  Lock,
  PlugZap,
  RefreshCw,
  Save,
  Search,
  WifiOff,
  X,
} from 'lucide-react'
import {
  fetchAiProviders,
  fetchAiSettings,
  fetchAiStatus,
  previewAiPayload,
  refreshAiProviders,
  saveAiProviderKey,
  saveAiSettings,
  testAiConnection,
} from '../api'
import Panel from './Panel'

const fadeUp = {
  initial: { opacity: 0, y: 10 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -6 },
}

const DEFAULT_SETTINGS = {
  enabled: false,
  provider_id: '',
  model_id: '',
  auto_generate: false,
  timeout_seconds: 0,
  max_agent_steps: 8,
  sharing_level: 1,
  category_columns: [],
  sample_columns: [],
  sample_rows: 20,
  debug_logging: false,
}

const SHARING_LEVELS = [
  {
    value: 1,
    title: 'Level 1 — Aggregates',
    isDefault: true,
    description:
      'Activity names, edges, variants, counts, durations and attribute names. Cases are aliased (case_001) and mapped back locally. Never your case IDs, personal names or free text.',
  },
  {
    value: 2,
    title: 'Level 2 — Aggregates plus categories',
    description:
      'Also values of low-cardinality columns you tick below. Personal names, free text and case IDs stay blocked.',
  },
  {
    value: 3,
    title: 'Level 3 — Sample rows',
    description:
      'A limited number of raw rows from the columns you tick. This can include personal data — only tick columns you are allowed to send.',
  },
]

function finiteNumber(value) {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value === 'string' && value.trim() !== '') {
    const n = Number(value)
    return Number.isFinite(n) ? n : null
  }
  return null
}

function normalizeSettings(raw) {
  const s = raw && typeof raw === 'object' ? raw : {}
  const timeout = finiteNumber(s.timeout_seconds)
  const maxSteps = finiteNumber(s.max_agent_steps)
  const sampleRows = finiteNumber(s.sample_rows)
  const sharing = finiteNumber(s.sharing_level)
  return {
    ...DEFAULT_SETTINGS,
    ...s,
    enabled: Boolean(s.enabled),
    provider_id: typeof s.provider_id === 'string' ? s.provider_id : '',
    model_id: typeof s.model_id === 'string' ? s.model_id : '',
    auto_generate: Boolean(s.auto_generate),
    timeout_seconds: timeout === null ? DEFAULT_SETTINGS.timeout_seconds : Math.max(0, timeout),
    max_agent_steps: maxSteps === null ? DEFAULT_SETTINGS.max_agent_steps : maxSteps,
    sharing_level: sharing === 1 || sharing === 2 || sharing === 3 ? sharing : DEFAULT_SETTINGS.sharing_level,
    category_columns: Array.isArray(s.category_columns)
      ? s.category_columns.filter((c) => typeof c === 'string')
      : [],
    sample_columns: Array.isArray(s.sample_columns)
      ? s.sample_columns.filter((c) => typeof c === 'string')
      : [],
    sample_rows: sampleRows === null ? DEFAULT_SETTINGS.sample_rows : sampleRows,
    debug_logging: Boolean(s.debug_logging),
  }
}

function parseDraftNumber(raw) {
  const text = String(raw ?? '').trim()
  if (text === '') return null
  const n = Number(text)
  return Number.isFinite(n) ? n : null
}

function modelKey(model) {
  return model?.id || model?.modelID || model?.ref || ''
}

function modelMatchesId(model, id) {
  if (!model || !id) return false
  return model.id === id || model.modelID === id || model.ref === id
}

function findModel(provider, modelId) {
  if (!provider || !modelId || !Array.isArray(provider.models)) return null
  return provider.models.find((m) => modelMatchesId(m, modelId)) || null
}

function modelRef(model, providerId) {
  if (typeof model?.ref === 'string' && model.ref) return model.ref
  const provider = model?.providerID || providerId || ''
  const id = model?.modelID || model?.id || ''
  if (provider && id) return `${provider}/${id}`
  return id || provider || ''
}

function formatWhen(value) {
  if (value === null || value === undefined || value === '') return ''
  let date
  if (typeof value === 'number') {
    date = new Date(value < 1e12 ? value * 1000 : value)
  } else {
    const text = String(value).trim()
    if (/^\d+(\.\d+)?$/.test(text)) {
      const n = Number(text)
      date = new Date(n < 1e12 ? n * 1000 : n)
    } else {
      date = new Date(text)
    }
  }
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString()
}

function formatContext(n) {
  if (n >= 1_000_000) {
    const m = n / 1_000_000
    return `${Number.isInteger(m) ? m : m.toFixed(1)}M`
  }
  if (n >= 1000) return `${Math.round(n / 1000)}k`
  return String(n)
}

function formatPrice(n) {
  if (!Number.isFinite(n)) return '0'
  if (n === 0) return '0'
  if (Math.abs(n) < 0.01) return n.toFixed(6).replace(/0+$/, '').replace(/\.$/, '')
  return n.toFixed(2)
}

function formatModelCost(model) {
  const input = finiteNumber(model?.inputCost)
  const output = finiteNumber(model?.outputCost)
  if (input === null && output === null) return null
  if (input !== null && output !== null) {
    return `$${formatPrice(input)}/$${formatPrice(output)} per 1M`
  }
  return `$${formatPrice(input !== null ? input : output)} per 1M`
}

function formatCostUsd(cost) {
  if (cost > 0 && cost < 0.000001) return '<$0.000001'
  return `$${cost.toFixed(6)}`
}

function truncateText(value, max = 500) {
  const text = String(value ?? '').trim()
  if (text.length <= max) return text
  return `${text.slice(0, max).trimEnd()}…`
}

function formatPayloadSize(bytes) {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function sharingLevelLabel(level) {
  const match = SHARING_LEVELS.find((opt) => opt.value === Number(level))
  return match ? match.title : `Level ${level}`
}

function safeJson(value) {
  try {
    return JSON.stringify(value, null, 2) ?? ''
  } catch {
    return String(value ?? '')
  }
}

function Switch({ checked, onChange, label, describedBy }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      aria-describedby={describedBy}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-pill border p-0.5 transition-colors ${
        checked ? 'border-accent bg-accent' : 'border-rule bg-paper-3'
      }`}
    >
      <span
        aria-hidden
        className={`block h-4 w-4 rounded-pill transition-transform ${
          checked ? 'translate-x-[22px] bg-paper' : 'translate-x-0 bg-muted'
        }`}
      />
    </button>
  )
}

function SidecarPill({ reachable }) {
  if (reachable === null) {
    return (
      <span
        role="status"
        className="inline-flex items-center gap-2 rounded-pill border border-rule px-3 py-1.5 text-xs font-medium whitespace-nowrap text-muted"
      >
        <span className="h-2 w-2 rounded-pill bg-muted" aria-hidden />
        Checking sidecar…
      </span>
    )
  }
  if (reachable) {
    return (
      <span
        role="status"
        className="inline-flex items-center gap-2 rounded-pill border border-accent px-3 py-1.5 text-xs font-medium whitespace-nowrap text-ink"
      >
        <span className="relative flex h-2 w-2" aria-hidden>
          <span className="motion-safe:animate-ping absolute inline-flex h-full w-full rounded-pill bg-accent opacity-60" />
          <span className="relative inline-flex h-2 w-2 rounded-pill bg-accent" />
        </span>
        Sidecar reachable
      </span>
    )
  }
  return (
    <span
      role="status"
      className="inline-flex items-center gap-2 rounded-pill border border-error px-3 py-1.5 text-xs font-medium whitespace-nowrap text-error"
    >
      <span className="h-2 w-2 rounded-pill bg-error" aria-hidden />
      AI unavailable
    </span>
  )
}

export default function SettingsView({ data = null, analysisId = null, onBack }) {
  const [settings, setSettings] = useState(() => normalizeSettings(null))
  const [baseline, setBaseline] = useState(() => normalizeSettings(null))
  const [settingsLoaded, setSettingsLoaded] = useState(false)
  const [settingsLoading, setSettingsLoading] = useState(true)
  const [settingsError, setSettingsError] = useState(null)

  const [status, setStatus] = useState(null)
  const [statusLoading, setStatusLoading] = useState(true)
  const [statusError, setStatusError] = useState(null)

  const [providers, setProviders] = useState([])
  const [totalModels, setTotalModels] = useState(null)
  const [refreshedAt, setRefreshedAt] = useState(null)
  const [catalogLoaded, setCatalogLoaded] = useState(false)
  const [providersLoading, setProvidersLoading] = useState(true)
  const [providersError, setProvidersError] = useState(null)
  const [refreshing, setRefreshing] = useState(false)
  const [refreshError, setRefreshError] = useState(null)

  const [saving, setSaving] = useState(false)
  const [saveMsg, setSaveMsg] = useState(null)
  const [saveError, setSaveError] = useState(null)

  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState(null)
  const [testError, setTestError] = useState(null)

  const [keyInput, setKeyInput] = useState('')
  const [savingKey, setSavingKey] = useState(false)
  const [keyMsg, setKeyMsg] = useState(null)
  const [keyError, setKeyError] = useState(null)

  const [modelSearch, setModelSearch] = useState('')
  const [previewLoading, setPreviewLoading] = useState(false)
  const [previewResult, setPreviewResult] = useState(null)
  const [previewError, setPreviewError] = useState(null)

  const [timeoutDraft, setTimeoutDraft] = useState(String(DEFAULT_SETTINGS.timeout_seconds))
  const [stepsDraft, setStepsDraft] = useState(String(DEFAULT_SETTINGS.max_agent_steps))
  const [sampleRowsDraft, setSampleRowsDraft] = useState(String(DEFAULT_SETTINGS.sample_rows))

  const settingsRef = useRef(settings)
  useEffect(() => {
    settingsRef.current = settings
  }, [settings])

  const previewTokenRef = useRef(0)
  useEffect(
    () => () => {
      previewTokenRef.current += 1
    },
    [],
  )

  function syncDrafts(next) {
    setTimeoutDraft(String(next.timeout_seconds))
    setStepsDraft(String(next.max_agent_steps))
    setSampleRowsDraft(String(next.sample_rows))
  }

  function applyCatalog(body) {
    const rawProviders = Array.isArray(body?.providers) ? body.providers : []
    const nextProviders = rawProviders
      .filter((p) => p && typeof p === 'object')
      .map((p, i) => {
        const id =
          typeof p.id === 'string' && p.id
            ? p.id
            : p.id
              ? String(p.id)
              : typeof p.name === 'string' && p.name
                ? p.name
                : `provider-${i}`
        return {
          ...p,
          id,
          name: typeof p.name === 'string' && p.name ? p.name : id,
          connected: p.connected === true,
          keyConfigured: p.keyConfigured === true,
          models: Array.isArray(p.models) ? p.models.filter((m) => m && typeof m === 'object') : [],
        }
      })
    setProviders(nextProviders)
    setTotalModels(finiteNumber(body?.totalModels))
    setRefreshedAt(body?.refreshedAt ?? null)
    setCatalogLoaded(true)
  }

  async function loadStatus() {
    setStatusLoading(true)
    setStatusError(null)
    try {
      const body = await fetchAiStatus()
      setStatus(body && typeof body === 'object' ? body : null)
    } catch (e) {
      setStatus(null)
      setStatusError(e?.message || 'Could not read AI status.')
    } finally {
      setStatusLoading(false)
    }
  }

  async function loadSettings() {
    setSettingsLoading(true)
    setSettingsError(null)
    try {
      const body = await fetchAiSettings()
      const loaded = normalizeSettings(body?.settings)
      setSettings(loaded)
      setBaseline(loaded)
      syncDrafts(loaded)
      setSettingsLoaded(true)
    } catch (e) {
      setSettingsError(e?.message || 'Could not load AI settings.')
    } finally {
      setSettingsLoading(false)
    }
  }

  async function loadProviders() {
    setProvidersLoading(true)
    setProvidersError(null)
    try {
      const body = await fetchAiProviders()
      applyCatalog(body)
      setRefreshError(null)
    } catch (e) {
      setProvidersError(e?.message || 'Could not load AI providers from the local sidecar.')
    } finally {
      setProvidersLoading(false)
    }
  }

  useEffect(() => {
    loadStatus()
    loadSettings()
    loadProviders()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const dirty = JSON.stringify(settings) !== JSON.stringify(baseline)

  const statusReachable =
    status && typeof status.sidecar_reachable === 'boolean' ? status.sidecar_reachable : null
  const catalogOk = catalogLoaded && !providersError

  let sidecarReachable = null
  if (statusReachable === false || providersError) sidecarReachable = false
  else if (statusReachable === true || catalogOk) sidecarReachable = true
  else if (providersLoading || statusLoading) sidecarReachable = null
  else sidecarReachable = false

  const connectedCount = providers.filter((p) => p.connected).length
  const catalogChatCount = providers.reduce(
    (n, p) => n + p.models.filter((m) => m.chat !== false).length,
    0,
  )
  const shownModelCount = totalModels !== null ? totalModels : catalogChatCount

  const selectedProvider = providers.find((p) => p.id === settings.provider_id) || null
  const selectedModel = findModel(selectedProvider, settings.model_id)
  const savedMissing =
    catalogOk && Boolean(settings.provider_id) && Boolean(settings.model_id) && !selectedModel
  const selectedModelRef = selectedModel ? modelRef(selectedModel, settings.provider_id) : ''

  const providerModels = useMemo(() => {
    if (!selectedProvider) return []
    return selectedProvider.models.filter((m) => m.chat !== false)
  }, [selectedProvider])

  const modelQuery = modelSearch.trim().toLowerCase()
  const filteredModels = useMemo(() => {
    if (!modelQuery) return providerModels
    return providerModels.filter((m) =>
      [m.name, m.id, m.modelID, m.ref].some(
        (v) => typeof v === 'string' && v.toLowerCase().includes(modelQuery),
      ),
    )
  }, [providerModels, modelQuery])

  const attributeList = useMemo(() => {
    const raw = Array.isArray(data?.attributes) ? data.attributes : []
    return raw.filter((a) => typeof a === 'string' && a.trim() !== '')
  }, [data])

  const providerStatement = selectedProvider
    ? `${selectedProvider.name || selectedProvider.id}${settings.provider_id ? ` (${settings.provider_id})` : ''}`
    : settings.provider_id || ''

  const okResult = testResult && testResult.ok === true ? testResult : null
  const failResult = testResult && testResult.ok !== true ? testResult : null
  const okProviderName = okResult
    ? okResult.providerName || selectedProvider?.name || okResult.providerID || settings.provider_id
    : ''
  const okModelName = okResult
    ? okResult.modelName || selectedModel?.name || okResult.modelID || settings.model_id
    : ''
  const okLatency = okResult ? finiteNumber(okResult.latencyMs) : null
  const okTokens =
    okResult && okResult.tokens && typeof okResult.tokens === 'object' ? okResult.tokens : null
  const okTokIn = okTokens ? finiteNumber(okTokens.input) : null
  const okTokOut = okTokens ? finiteNumber(okTokens.output) : null
  const okTokReasoning = okTokens ? finiteNumber(okTokens.reasoning) : null
  const okHasTokens =
    okTokens !== null &&
    (okTokIn !== null || okTokOut !== null || okTokReasoning !== null)
  const okCost = okResult ? finiteNumber(okResult.costUsd) : null
  const okReply = okResult && typeof okResult.reply === 'string' ? truncateText(okResult.reply, 500) : ''
  const okTestedAt = okResult?.testedAt ? formatWhen(okResult.testedAt) : ''
  const failKind = failResult?.kind ? String(failResult.kind) : ''
  const failTestedAt = failResult?.testedAt ? formatWhen(failResult.testedAt) : ''

  function updateSettings(patch) {
    setSettings((prev) => ({
      ...prev,
      ...(typeof patch === 'function' ? patch(prev) : patch),
    }))
    setSaveMsg(null)
    setSaveError(null)
  }

  function retryProviders() {
    if (providersLoading) return
    loadStatus()
    loadProviders()
  }

  async function handleRefresh() {
    if (refreshing) return
    setRefreshing(true)
    setRefreshError(null)
    try {
      const body = await refreshAiProviders()
      applyCatalog(body)
      setProvidersError(null)
      loadStatus()
    } catch (e) {
      setRefreshError(e?.message || 'Could not refresh providers.')
    } finally {
      setRefreshing(false)
    }
  }

  function handleSelectProvider(provider) {
    const id = provider?.id
    if (!id || settings.provider_id === id) return
    updateSettings((prev) => ({
      provider_id: id,
      model_id: findModel(provider, prev.model_id) ? prev.model_id : '',
    }))
    setModelSearch('')
    setTestResult(null)
    setTestError(null)
    setKeyInput('')
    setKeyMsg(null)
    setKeyError(null)
  }

  function handleSelectModel(model) {
    const key = modelKey(model)
    if (!key || settings.model_id === key) return
    updateSettings({ model_id: key })
    setTestResult(null)
    setTestError(null)
  }

  async function handleSaveKey() {
    const provider = selectedProvider
    const key = keyInput.trim()
    if (!provider || !key || savingKey) return
    setSavingKey(true)
    setKeyError(null)
    setKeyMsg(null)
    try {
      const body = await saveAiProviderKey(provider.id, key)
      setKeyInput('')
      if (body?.catalog && typeof body.catalog === 'object') {
        applyCatalog(body.catalog)
        setProvidersError(null)
        setRefreshError(null)
      } else {
        await loadProviders()
      }
      loadStatus()
      const last4 = body?.saved?.last4 ? String(body.saved.last4) : ''
      const providerName = provider.name || provider.id
      setKeyMsg(
        last4
          ? `Key saved for ${providerName} (ends ••••${last4}).`
          : `Key saved for ${providerName}.`,
      )
    } catch (e) {
      setKeyError(e?.message || 'Could not save the API key.')
    } finally {
      setSavingKey(false)
    }
  }

  async function handleTest() {
    if (testing) return
    const providerId = settings.provider_id
    const modelId = settings.model_id
    if (!providerId || !modelId) return
    setTesting(true)
    setTestResult(null)
    setTestError(null)
    try {
      const body = await testAiConnection({ provider_id: providerId, model_id: modelId })
      const current = settingsRef.current
      if (current.provider_id !== providerId || current.model_id !== modelId) return
      if (!body || typeof body !== 'object') {
        setTestResult({
          ok: false,
          kind: 'invalid_response',
          message: 'The API returned an empty test result.',
        })
      } else {
        setTestResult(body)
      }
    } catch (e) {
      const current = settingsRef.current
      if (current.provider_id !== providerId || current.model_id !== modelId) return
      setTestError(e?.message || 'Could not reach the API to test the connection.')
    } finally {
      setTesting(false)
    }
  }

  async function handleSave() {
    if (saving || !dirty || !settingsLoaded) return
    setSaving(true)
    setSaveMsg(null)
    setSaveError(null)
    const payload = settings
    const sentJson = JSON.stringify(payload)
    try {
      const body = await saveAiSettings(payload)
      const saved = normalizeSettings(body?.settings ?? payload)
      setBaseline(saved)
      if (JSON.stringify(settingsRef.current) === sentJson) {
        setSettings(saved)
        syncDrafts(saved)
        setSaveMsg('Settings saved.')
      } else {
        setSaveMsg('Settings saved — you have newer unsaved edits.')
      }
    } catch (e) {
      setSaveError(e?.message || 'Could not save settings.')
    } finally {
      setSaving(false)
    }
  }

  function handleTimeoutChange(raw) {
    setTimeoutDraft(raw)
    const n = parseDraftNumber(raw)
    updateSettings({ timeout_seconds: n === null ? 0 : Math.max(0, Math.round(n)) })
  }

  function handleStepsChange(raw) {
    setStepsDraft(raw)
    const n = parseDraftNumber(raw)
    if (n !== null) updateSettings({ max_agent_steps: Math.min(50, Math.max(1, Math.round(n))) })
  }

  function handleSampleRowsChange(raw) {
    setSampleRowsDraft(raw)
    const n = parseDraftNumber(raw)
    if (n !== null) updateSettings({ sample_rows: Math.min(50, Math.max(1, Math.round(n))) })
  }

  function handleSharingLevelChange(level) {
    const next = Number(level)
    if (next !== 1 && next !== 2 && next !== 3) return
    if (settings.sharing_level === next) return
    updateSettings({ sharing_level: next })
  }

  function toggleColumn(field, column) {
    updateSettings((prev) => {
      const list = Array.isArray(prev[field]) ? prev[field] : []
      return {
        [field]: list.includes(column) ? list.filter((c) => c !== column) : [...list, column],
      }
    })
  }

  async function handlePreview() {
    if (!analysisId || previewLoading) return
    previewTokenRef.current += 1
    const token = previewTokenRef.current
    setPreviewLoading(true)
    setPreviewError(null)
    setPreviewResult(null)
    try {
      const result = await previewAiPayload(analysisId, {
        sharing_level: settings.sharing_level,
        category_columns: settings.category_columns,
        sample_columns: settings.sample_columns,
        sample_rows: settings.sample_rows,
      })
      if (previewTokenRef.current !== token) return
      setPreviewResult(result && typeof result === 'object' ? result : null)
    } catch (e) {
      if (previewTokenRef.current !== token) return
      setPreviewError(e?.message || 'Could not build the payload preview.')
    } finally {
      if (previewTokenRef.current === token) setPreviewLoading(false)
    }
  }

  function closePreview() {
    previewTokenRef.current += 1
    setPreviewResult(null)
    setPreviewError(null)
    setPreviewLoading(false)
  }

  return (
    <div className="space-y-6">
      {/* Title and always-visible way back */}
      <motion.section
        {...fadeUp}
        transition={{ duration: 0.3, ease: 'easeOut' }}
        className="space-y-4"
      >
        <button
          type="button"
          onClick={() => onBack?.()}
          className="inline-flex h-9 items-center gap-2 rounded-card border border-rule bg-paper-2 px-3 text-sm font-medium whitespace-nowrap text-ink hover:border-accent hover:text-accent"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden />
          Back to dashboard
        </button>
        <div>
          <h1>Settings</h1>
          <p className="lead mt-3">
            Choose how the AI analyst connects, behaves, and what data it may see. With AI off
            everything else keeps working exactly as before.
          </p>
        </div>
      </motion.section>

      {statusReachable === false && (
        <motion.div
          {...fadeUp}
          transition={{ duration: 0.3, ease: 'easeOut' }}
          role="alert"
          className="flex items-start gap-3 rounded-card border border-error bg-paper-2 px-4 py-3.5"
        >
          <WifiOff className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
          <div className="min-w-0">
            <p className="text-sm font-bold text-ink">AI unavailable — sidecar not reachable</p>
            <p className="mt-0.5 text-sm break-words text-muted">
              Start the sidecar with{' '}
              <code className="font-outlier text-ink-2">uv run python scripts/dev.py</code> from the
              repo root, or run{' '}
              <code className="font-outlier text-ink-2">cd ai-service && bun run server.js</code>.
              You can still edit and save AI settings while it is offline.
            </p>
            {status?.sidecar_error && (
              <p className="mt-1 text-xs break-words text-muted">{status.sidecar_error}</p>
            )}
          </div>
        </motion.div>
      )}

      {!settingsLoaded && settingsLoading && (
        <Panel title="Loading settings…" subtitle="Fetching AI settings from the local API.">
          <p role="status" className="text-sm text-muted">
            Loading AI settings…
          </p>
        </Panel>
      )}

      {!settingsLoaded && !settingsLoading && (
        <Panel
          title="Settings unavailable"
          subtitle="AI settings could not be loaded. The provider catalog below still works."
          actions={
            <button
              type="button"
              onClick={loadSettings}
              disabled={settingsLoading}
              className="inline-flex h-9 items-center gap-2 rounded-card border border-rule px-3 text-sm font-medium whitespace-nowrap text-ink hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
            >
              <RefreshCw className="h-4 w-4" aria-hidden />
              Retry
            </button>
          }
        >
          <div
            role="alert"
            className="flex items-start gap-3 rounded-card border border-error bg-paper px-4 py-3"
          >
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
            <p className="text-sm break-words text-ink">
              {settingsError || 'Could not load AI settings.'}
            </p>
          </div>
        </Panel>
      )}

      {/* 1 · AI */}
      {settingsLoaded && (
        <Panel
          title="1 · AI"
          subtitle="Turn the AI analyst on or off. Nothing runs until you ask it to."
          actions={<SidecarPill reachable={sidecarReachable} />}
        >
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0 flex-1 basis-64">
              <p id="ai-enabled-label" className="text-sm font-bold text-ink">
                Enable AI features
              </p>
              <p id="ai-enabled-help" className="mt-1 text-sm text-muted">
                Off by default. The dashboard, import wizard and charts work fully with AI off.
              </p>
            </div>
            <Switch
              checked={settings.enabled}
              onChange={(next) => updateSettings({ enabled: next })}
              label="Enable AI features"
              describedBy="ai-enabled-help"
            />
          </div>

          {status && status.sidecar_reachable === true && status.sidecar_ready === false && (
            <p className="mt-4 border-t border-rule pt-4 text-sm text-muted">
              <span className="font-medium text-ink-2">Sidecar reachable, OpenCode not ready yet.</span>
              {status.sidecar_error ? ` ${status.sidecar_error}` : ''}
            </p>
          )}
          {statusError && (
            <p className="mt-4 border-t border-rule pt-4 text-sm break-words text-muted">
              Could not read sidecar status: <span className="text-error">{statusError}</span>
            </p>
          )}
        </Panel>
      )}

      {/* 2 · Provider */}
      <Panel
        title="2 · Provider"
        subtitle="Live providers and connection state from the local OpenCode instance."
        actions={
          <button
            type="button"
            onClick={handleRefresh}
            disabled={refreshing || providersLoading}
            className="inline-flex h-9 items-center gap-2 rounded-card border border-rule px-3 text-sm font-medium whitespace-nowrap text-ink hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RefreshCw
              className={refreshing ? 'h-4 w-4 motion-safe:animate-spin' : 'h-4 w-4'}
              aria-hidden
            />
            {refreshing ? 'Refreshing…' : 'Refresh models'}
          </button>
        }
      >
        {refreshError && (
          <div
            role="alert"
            className="mb-4 flex items-start gap-3 rounded-card border border-error bg-paper px-4 py-3"
          >
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
            <div className="min-w-0">
              <p className="text-sm font-bold text-ink">Could not refresh models</p>
              <p className="mt-0.5 text-sm break-words text-muted">{refreshError}</p>
            </div>
          </div>
        )}

        {providersError ? (
          <div role="alert" className="rounded-card border border-error bg-paper px-4 py-3.5">
            <div className="flex items-start gap-3">
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-bold text-ink">AI unavailable</p>
                <p className="mt-1 text-sm break-words text-ink-2">{providersError}</p>
                <div className="mt-3 space-y-2 text-sm text-muted">
                  <p>Start everything from the repo root with one command:</p>
                  <pre className="overflow-x-auto rounded-card border border-rule bg-paper-2 px-3 py-2 font-outlier text-xs text-ink-2">
                    <code>uv run python scripts/dev.py</code>
                  </pre>
                  <p>Or start only the AI sidecar:</p>
                  <pre className="overflow-x-auto rounded-card border border-rule bg-paper-2 px-3 py-2 font-outlier text-xs text-ink-2">
                    <code>cd ai-service && bun run server.js</code>
                  </pre>
                  <p>You can still edit and save AI settings while the sidecar is offline.</p>
                </div>
                <button
                  type="button"
                  onClick={retryProviders}
                  disabled={providersLoading}
                  className="mt-3 inline-flex h-9 items-center gap-2 rounded-card border border-rule px-3 text-sm font-medium whitespace-nowrap text-ink hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <RefreshCw
                    className={providersLoading ? 'h-4 w-4 motion-safe:animate-spin' : 'h-4 w-4'}
                    aria-hidden
                  />
                  Retry
                </button>
              </div>
            </div>
          </div>
        ) : !catalogLoaded ? (
          <p role="status" className="text-sm text-muted">
            {providersLoading
              ? 'Loading providers from the local OpenCode instance…'
              : 'No provider catalog loaded yet.'}
          </p>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-sm text-muted">
              <p>
                <span className="num font-bold text-ink">{connectedCount}</span> of{' '}
                <span className="num font-bold text-ink">{providers.length}</span> providers
                connected · <span className="num font-bold text-ink">{shownModelCount}</span> chat
                models total
              </p>
              {refreshedAt && <p className="text-xs">Catalog refreshed {formatWhen(refreshedAt)}</p>}
            </div>

            {providers.length === 0 ? (
              <div className="mt-3 rounded-card border border-dashed border-rule bg-paper px-4 py-4">
                <p className="text-sm font-bold text-ink">No providers connected yet.</p>
                <p className="mt-1 text-sm text-muted">
                  Save an API key below, or run the OpenCode CLI commands below, then click Refresh
                  models.
                </p>
              </div>
            ) : (
              <>
                {connectedCount === 0 && (
                  <p
                    role="status"
                    className="mt-3 rounded-card border border-rule bg-paper px-4 py-3 text-sm text-ink-2"
                  >
                    <span className="font-bold text-ink">No providers connected yet.</span> Save an
                    API key below or run the OpenCode CLI commands below, then click Refresh models.
                  </p>
                )}
                <div
                  className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-3"
                  role="group"
                  aria-label="Providers"
                >
                  {providers.map((p, i) => {
                    const isSelected = p.id === settings.provider_id
                    const modelCount = p.models.filter((m) => m.chat !== false).length
                    return (
                      <button
                        key={`${p.id}-${i}`}
                        type="button"
                        aria-pressed={isSelected}
                        onClick={() => handleSelectProvider(p)}
                        className={`flex flex-col items-start gap-2.5 rounded-card border p-4 text-left transition-colors ${
                          isSelected
                            ? 'border-accent bg-paper-3'
                            : 'border-rule bg-paper hover:border-accent'
                        }`}
                      >
                        <span className="flex w-full items-start justify-between gap-3">
                          <span className="min-w-0">
                            <span className="block truncate text-sm font-bold text-ink">
                              {p.name}
                            </span>
                            <span className="mt-0.5 block truncate font-outlier text-xs text-muted">
                              {p.id}
                            </span>
                          </span>
                          {isSelected && (
                            <Check className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden />
                          )}
                        </span>
                        <span className="flex flex-wrap items-center gap-1.5">
                          <span
                            className={`inline-flex items-center rounded-pill border px-2 py-0.5 text-xs font-medium whitespace-nowrap ${
                              p.connected
                                ? 'border-accent text-accent'
                                : 'border-rule text-muted'
                            }`}
                          >
                            {p.connected ? 'Connected' : 'Not connected'}
                          </span>
                          {(p.keyLast4 || p.keyConfigured) && (
                            <span
                              className="inline-flex items-center rounded-pill border border-rule px-2 py-0.5 font-outlier text-xs font-medium whitespace-nowrap text-muted"
                              title={p.keySource ? `Key source: ${p.keySource}` : undefined}
                            >
                              {p.keyLast4 ? `••••${p.keyLast4}` : 'Key configured'}
                            </span>
                          )}
                          <span className="text-xs text-muted">
                            <span className="num">{modelCount}</span> chat{' '}
                            {modelCount === 1 ? 'model' : 'models'}
                          </span>
                        </span>
                      </button>
                    )
                  })}
                </div>
              </>
            )}

            {/* API key connect for the selected provider */}
            <div className="mt-5 rounded-card border border-rule bg-paper p-4">
              <h3 className="text-sm font-bold text-ink">Connect with an API key</h3>
              <p className="mt-1 text-sm text-muted">
                {selectedProvider ? (
                  <>
                    Save an API key for{' '}
                    <span className="font-bold text-ink-2">{selectedProvider.name}</span>. OpenCode
                    stores it in its credential store and never returns it to the browser.
                  </>
                ) : (
                  'Select a provider card above, then paste its API key here.'
                )}
              </p>
              <div className="mt-3 flex flex-col gap-2 sm:flex-row">
                <input
                  id="ai-provider-api-key"
                  type="password"
                  value={keyInput}
                  onChange={(e) => {
                    setKeyInput(e.target.value)
                    if (keyMsg) setKeyMsg(null)
                    if (keyError) setKeyError(null)
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      handleSaveKey()
                    }
                  }}
                  autoComplete="new-password"
                  autoCapitalize="off"
                  autoCorrect="off"
                  spellCheck={false}
                  aria-label="Provider API key"
                  placeholder={
                    selectedProvider ? `Paste your ${selectedProvider.name} API key` : 'Select a provider first'
                  }
                  disabled={!selectedProvider || savingKey}
                  className="h-10 min-w-0 flex-1 rounded-card border border-rule bg-paper-2 px-3 text-sm text-ink placeholder:text-muted disabled:opacity-60"
                />
                <button
                  type="button"
                  onClick={handleSaveKey}
                  disabled={!selectedProvider || keyInput.trim() === '' || savingKey}
                  className="inline-flex h-10 items-center justify-center gap-2 rounded-card bg-accent px-4 text-sm font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {savingKey && <RefreshCw className="h-4 w-4 motion-safe:animate-spin" aria-hidden />}
                  {savingKey ? 'Saving…' : 'Save API key'}
                </button>
              </div>
              {keyMsg && (
                <p role="status" className="mt-2.5 flex items-start gap-2 text-sm text-success">
                  <Check className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
                  <span className="break-words">{keyMsg}</span>
                </p>
              )}
              {keyError && (
                <p role="alert" className="mt-2.5 flex items-start gap-2 text-sm text-error">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
                  <span className="break-words">{keyError}</span>
                </p>
              )}
              {selectedProvider?.keyConfigured && (
                <p className="mt-2.5 text-xs break-words text-muted">
                  A key is already configured for this provider
                  {selectedProvider.keyLast4 ? ` (ends ••••${selectedProvider.keyLast4})` : ''}
                  {selectedProvider.keySource ? ` · source: ${selectedProvider.keySource}` : ''}.
                </p>
              )}
            </div>
          </>
        )}

        {/* CLI alternative */}
        <div className="mt-5 rounded-card border border-rule bg-paper p-4">
          <h3 className="text-sm font-bold text-ink">Connect with the OpenCode CLI</h3>
          <p className="mt-1 text-sm text-muted">
            Use the OpenCode CLI for OAuth or other credential methods, then click Refresh models.
          </p>
          <pre className="mt-3 overflow-x-auto rounded-card border border-rule bg-paper-2 px-3 py-2.5 font-outlier text-xs leading-relaxed text-ink-2">
            <code>{'opencode auth login\nopencode auth list'}</code>
          </pre>
        </div>
      </Panel>

      {/* 3 · Model */}
      {settingsLoaded && (
        <Panel
          title="3 · Model"
          subtitle={
            selectedProvider
              ? `Chat models available from ${selectedProvider.name}.`
              : 'Pick the chat model the AI analyst should use.'
          }
        >
          {savedMissing && (
            <div
              role="alert"
              className="mb-4 flex items-start gap-3 rounded-card border border-error bg-paper px-4 py-3"
            >
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
              <p className="text-sm break-words text-ink">
                Saved model{' '}
                <span className="font-outlier">
                  {settings.provider_id}/{settings.model_id}
                </span>{' '}
                is no longer available — pick another model.
              </p>
            </div>
          )}

          {!settings.provider_id ? (
            <p className="text-sm text-muted">Choose a provider first.</p>
          ) : !selectedProvider ? (
            <p className="text-sm text-muted">
              {catalogOk ? (
                <>
                  Provider{' '}
                  <span className="font-outlier text-ink-2">{settings.provider_id}</span> is not in
                  the current catalog. Choose a provider in section 2.
                </>
              ) : providersError ? (
                'The provider catalog is unavailable while the sidecar is offline. Retry in section 2 to load models.'
              ) : (
                'Loading models…'
              )}
            </p>
          ) : (
            <>
              {providerModels.length === 0 ? (
                <p className="text-sm text-muted">No chat models available for this provider.</p>
              ) : (
                <>
                  <div className="relative">
                    <Search
                      className="pointer-events-none absolute top-1/2 left-3 h-4 w-4 -translate-y-1/2 text-muted"
                      aria-hidden
                    />
                    <input
                      type="search"
                      value={modelSearch}
                      onChange={(e) => setModelSearch(e.target.value)}
                      placeholder="Search models by name, ID or ref"
                      aria-label="Search models"
                      className="h-10 w-full rounded-card border border-rule bg-paper pr-3 pl-9 text-sm text-ink placeholder:text-muted"
                    />
                  </div>
                  <p className="mt-2 text-xs text-muted">
                    Showing <span className="num">{filteredModels.length}</span> of{' '}
                    <span className="num">{providerModels.length}</span> chat models
                  </p>
                  {filteredModels.length === 0 ? (
                    <p className="mt-3 rounded-card border border-dashed border-rule bg-paper px-4 py-6 text-center text-sm text-muted">
                      No chat models match “{modelSearch.trim()}”.
                    </p>
                  ) : (
                    <div
                      role="listbox"
                      aria-label="Available models"
                      className="mt-3 max-h-80 space-y-1.5 overflow-y-auto rounded-card border border-rule bg-paper p-1.5"
                    >
                      {filteredModels.map((m, i) => {
                        const key = modelKey(m) || `model-${i}`
                        const isSelected = modelMatchesId(m, settings.model_id)
                        const ctx = finiteNumber(m.context)
                        const costLabel = formatModelCost(m)
                        const refLabel = modelRef(m, settings.provider_id)
                        const statusText = typeof m.status === 'string' ? m.status.trim() : ''
                        const showStatus = ['deprecated', 'beta', 'alpha'].includes(
                          statusText.toLowerCase(),
                        )
                        return (
                          <button
                            key={key}
                            type="button"
                            role="option"
                            aria-selected={isSelected}
                            onClick={() => handleSelectModel(m)}
                            className={`flex w-full flex-col gap-2 rounded-card border px-3 py-2.5 text-left transition-colors ${
                              isSelected
                                ? 'border-accent bg-paper-3'
                                : 'border-transparent hover:border-rule hover:bg-paper-2'
                            }`}
                          >
                            <span className="flex w-full items-start justify-between gap-3">
                              <span className="min-w-0">
                                <span className="block truncate text-sm font-bold text-ink">
                                  {m.name || m.id || m.modelID || 'Unnamed model'}
                                </span>
                                {refLabel && (
                                  <span className="mt-0.5 block truncate font-outlier text-xs text-muted">
                                    {refLabel}
                                  </span>
                                )}
                              </span>
                              {isSelected && (
                                <Check className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden />
                              )}
                            </span>
                            <span className="flex flex-wrap items-center gap-1.5">
                              {m.tools === true && (
                                <span
                                  title="Supports tool calls"
                                  className="inline-flex items-center rounded-pill border border-accent px-2 py-0.5 text-xs font-medium text-accent"
                                >
                                  Tools
                                </span>
                              )}
                              {ctx !== null && ctx > 0 && (
                                <span className="inline-flex items-center rounded-pill border border-rule px-2 py-0.5 text-xs font-medium text-muted">
                                  <span className="num">{formatContext(ctx)}</span>&nbsp;ctx
                                </span>
                              )}
                              {costLabel && (
                                <span className="num inline-flex items-center rounded-pill border border-rule px-2 py-0.5 text-xs font-medium text-muted">
                                  {costLabel}
                                </span>
                              )}
                              {showStatus && (
                                <span
                                  className={`inline-flex items-center rounded-pill border px-2 py-0.5 text-xs font-medium ${
                                    statusText.toLowerCase() === 'deprecated'
                                      ? 'border-error text-error'
                                      : 'border-accent text-accent'
                                  }`}
                                >
                                  {statusText}
                                </span>
                              )}
                            </span>
                          </button>
                        )
                      })}
                    </div>
                  )}
                </>
              )}

              <div className="mt-4 border-t border-rule pt-4">
                <p className="text-xs font-medium text-muted">Selected model</p>
                {selectedModel ? (
                  <p className="mt-1 text-sm break-words text-ink">
                    <span className="font-bold">{selectedModel.name || modelKey(selectedModel)}</span>
                    {selectedModelRef && (
                      <span className="ml-2 font-outlier text-xs text-muted">{selectedModelRef}</span>
                    )}
                  </p>
                ) : settings.model_id ? (
                  <p className="mt-1 text-sm break-words text-muted">
                    Saved selection{' '}
                    <span className="font-outlier text-ink-2">
                      {settings.provider_id}/{settings.model_id}
                    </span>{' '}
                    is not in the current catalog.
                  </p>
                ) : (
                  <p className="mt-1 text-sm text-muted">
                    No model selected yet. Pick a chat model from the list.
                  </p>
                )}
              </div>
            </>
          )}

          <p className="mt-3 text-xs text-muted">
            Structured output support is not reported by this OpenCode API.
          </p>
        </Panel>
      )}

      {/* 4 · Behaviour */}
      {settingsLoaded && (
        <Panel title="4 · Behaviour" subtitle="How the AI analyst runs when you ask it to.">
          <div className="space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0 flex-1 basis-64">
                <p id="ai-auto-generate-label" className="text-sm font-bold text-ink">
                  Auto-generate after each analysis
                </p>
                <p id="ai-auto-generate-help" className="mt-1 text-sm text-muted">
                  Off by default. When off, AI only runs when you click Generate.
                </p>
              </div>
              <Switch
                checked={settings.auto_generate}
                onChange={(next) => updateSettings({ auto_generate: next })}
                label="Auto-generate after each analysis"
                describedBy="ai-auto-generate-help"
              />
            </div>

            <div className="grid gap-5 border-t border-rule pt-5 sm:grid-cols-2">
              <div>
                <label htmlFor="ai-timeout-seconds" className="block text-sm font-bold text-ink">
                  Timeout (seconds)
                </label>
                <input
                  id="ai-timeout-seconds"
                  type="number"
                  min={0}
                  step={5}
                  inputMode="numeric"
                  value={timeoutDraft}
                  onChange={(e) => handleTimeoutChange(e.target.value)}
                  onBlur={() => setTimeoutDraft(String(settings.timeout_seconds))}
                  aria-describedby="ai-timeout-help"
                  className="mt-1.5 h-10 w-full rounded-card border border-rule bg-paper px-3 text-sm text-ink"
                />
                <p id="ai-timeout-help" className="mt-1.5 text-sm text-muted">
                  0 = no timeout (infinite). Leave at 0 unless you want a hard cap.
                </p>
              </div>
              <div>
                <label htmlFor="ai-max-agent-steps" className="block text-sm font-bold text-ink">
                  Maximum agent steps
                </label>
                <input
                  id="ai-max-agent-steps"
                  type="number"
                  min={1}
                  max={50}
                  step={1}
                  inputMode="numeric"
                  value={stepsDraft}
                  onChange={(e) => handleStepsChange(e.target.value)}
                  onBlur={() => setStepsDraft(String(settings.max_agent_steps))}
                  aria-describedby="ai-max-steps-help"
                  className="mt-1.5 h-10 w-full rounded-card border border-rule bg-paper px-3 text-sm text-ink"
                />
                <p id="ai-max-steps-help" className="mt-1.5 text-sm text-muted">
                  Upper bound for agentic investigations (Phase 5).
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-start justify-between gap-4 border-t border-rule pt-5">
              <div className="min-w-0 flex-1 basis-64">
                <p id="ai-debug-label" className="text-sm font-bold text-ink">
                  Debug logging
                </p>
                <p id="ai-debug-help" className="mt-1 text-sm text-muted">
                  Off by default. Writes verbose AI diagnostics to the local log.
                </p>
              </div>
              <Switch
                checked={Boolean(settings.debug_logging)}
                onChange={(next) => updateSettings({ debug_logging: next })}
                label="Debug logging"
                describedBy="ai-debug-help"
              />
            </div>
          </div>
        </Panel>
      )}

      {/* 5 · Data sharing */}
      {settingsLoaded && (
        <Panel title="5 · Data sharing" subtitle="What leaves this machine when AI runs.">
          <fieldset>
            <legend className="text-sm font-bold text-ink">Data-sharing level</legend>
            <div className="mt-3 space-y-2.5">
              {SHARING_LEVELS.map((opt) => {
                const checked = Number(settings.sharing_level) === opt.value
                return (
                  <label
                    key={opt.value}
                    className={`flex cursor-pointer items-start gap-3 rounded-card border p-4 transition-colors ${
                      checked ? 'border-accent bg-paper-3' : 'border-rule bg-paper hover:border-accent'
                    }`}
                  >
                    <input
                      type="radio"
                      name="sharing-level"
                      value={opt.value}
                      checked={checked}
                      aria-label={opt.title}
                      onChange={() => handleSharingLevelChange(opt.value)}
                      className="mt-1 h-4 w-4 shrink-0"
                      style={{ accentColor: 'var(--color-accent)' }}
                    />
                    <span className="min-w-0">
                      <span className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-bold text-ink">{opt.title}</span>
                        {opt.isDefault && (
                          <span className="inline-flex items-center rounded-pill border border-rule px-2 py-0.5 text-xs font-medium text-muted">
                            Default
                          </span>
                        )}
                      </span>
                      <span className="mt-1 block text-sm text-muted">{opt.description}</span>
                    </span>
                  </label>
                )
              })}
            </div>
          </fieldset>

          {settings.sharing_level === 2 && (
            <div className="mt-4 rounded-card border border-rule bg-paper p-4">
              <h3 className="text-sm font-bold text-ink">Columns to share as categories</h3>
              <p className="mt-1 text-sm text-muted">
                Values of the low-cardinality columns you tick are included. Case-ID, name and
                free-text columns are blocked by the server even if ticked at levels 1–2.
              </p>
              {attributeList.length === 0 ? (
                <p className="mt-3 text-sm text-muted">Analyse a log first to choose columns.</p>
              ) : (
                <div className="mt-3 grid gap-1.5 sm:grid-cols-2">
                  {attributeList.map((attr) => (
                    <label
                      key={attr}
                      className="flex cursor-pointer items-center gap-2 rounded-card border border-rule bg-paper-2 px-3 py-2 text-sm text-ink-2 hover:border-accent"
                    >
                      <input
                        type="checkbox"
                        checked={settings.category_columns.includes(attr)}
                        onChange={() => toggleColumn('category_columns', attr)}
                        className="h-4 w-4 shrink-0"
                        style={{ accentColor: 'var(--color-accent)' }}
                      />
                      <span className="min-w-0 truncate font-outlier text-xs">{attr}</span>
                    </label>
                  ))}
                </div>
              )}
            </div>
          )}

          {settings.sharing_level === 3 && (
            <div className="mt-4 rounded-card border border-rule bg-paper p-4">
              <h3 className="text-sm font-bold text-ink">Columns and rows to share</h3>
              <p
                role="note"
                className="mt-3 flex items-start gap-2.5 rounded-card border border-error bg-paper-2 px-3 py-2.5 text-sm text-ink-2"
              >
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-error" aria-hidden />
                <span>
                  Sample rows contain raw cell values and may include personal data. Only tick
                  columns you are allowed to share.
                </span>
              </p>
              {attributeList.length === 0 ? (
                <p className="mt-3 text-sm text-muted">Analyse a log first to choose columns.</p>
              ) : (
                <div className="mt-3 grid gap-1.5 sm:grid-cols-2">
                  {attributeList.map((attr) => (
                    <label
                      key={attr}
                      className="flex cursor-pointer items-center gap-2 rounded-card border border-rule bg-paper-2 px-3 py-2 text-sm text-ink-2 hover:border-accent"
                    >
                      <input
                        type="checkbox"
                        checked={settings.sample_columns.includes(attr)}
                        onChange={() => toggleColumn('sample_columns', attr)}
                        className="h-4 w-4 shrink-0"
                        style={{ accentColor: 'var(--color-accent)' }}
                      />
                      <span className="min-w-0 truncate font-outlier text-xs">{attr}</span>
                    </label>
                  ))}
                </div>
              )}
              <div className="mt-4">
                <label htmlFor="ai-sample-rows" className="block text-sm font-bold text-ink">
                  Sample rows
                </label>
                <input
                  id="ai-sample-rows"
                  type="number"
                  min={1}
                  max={50}
                  step={1}
                  inputMode="numeric"
                  value={sampleRowsDraft}
                  onChange={(e) => handleSampleRowsChange(e.target.value)}
                  onBlur={() => setSampleRowsDraft(String(settings.sample_rows))}
                  aria-describedby="ai-sample-rows-help"
                  className="mt-1.5 h-10 w-full max-w-48 rounded-card border border-rule bg-paper-2 px-3 text-sm text-ink"
                />
                <p id="ai-sample-rows-help" className="mt-1.5 text-sm text-muted">
                  How many raw rows to include (1–50).
                </p>
              </div>
            </div>
          )}

          <p className="mt-4 rounded-card border border-rule bg-paper px-4 py-3 text-sm text-ink-2">
            When enabled, selected data is sent via the local OpenCode sidecar to:{' '}
            {providerStatement ? (
              <span className="font-bold text-ink">{providerStatement}</span>
            ) : (
              <span className="font-bold text-ink">No provider selected</span>
            )}
            .
          </p>

          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handlePreview}
              disabled={!analysisId || previewLoading}
              aria-busy={previewLoading}
              className="inline-flex h-10 items-center gap-2 rounded-card border border-rule px-4 text-sm font-bold whitespace-nowrap text-ink hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50"
            >
              {previewLoading ? (
                <RefreshCw className="h-4 w-4 motion-safe:animate-spin" aria-hidden />
              ) : (
                <Eye className="h-4 w-4" aria-hidden />
              )}
              {previewLoading ? 'Building preview…' : 'Preview what will be sent'}
            </button>
            {!analysisId && (
              <span className="text-sm text-muted">
                Analyse a log first to preview the exact payload.
              </span>
            )}
          </div>

          {previewError && (
            <div
              role="alert"
              className="mt-3 flex items-start gap-2.5 rounded-card border border-error bg-paper px-4 py-3"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-error" aria-hidden />
              <div className="min-w-0">
                <p className="text-sm font-bold text-ink">Could not build the preview</p>
                <p className="mt-0.5 text-sm break-words text-muted">{previewError}</p>
              </div>
            </div>
          )}

          {previewResult && (
            <section
              role="region"
              aria-label="Payload preview"
              className="mt-4 rounded-card border border-rule bg-paper"
            >
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-rule px-4 py-3">
                <div className="min-w-0">
                  <h3 className="text-sm font-bold text-ink">Payload preview</h3>
                  <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
                    {typeof previewResult.size_bytes === 'number' && (
                      <span className="num">{formatPayloadSize(previewResult.size_bytes)}</span>
                    )}
                    {previewResult.sharing_level !== undefined &&
                      previewResult.sharing_level !== null && (
                        <span>
                          Sharing level:{' '}
                          <span className="font-medium text-ink-2">
                            {sharingLevelLabel(previewResult.sharing_level)}
                          </span>
                        </span>
                      )}
                    {previewResult.provider_id && (
                      <span>
                        Provider: <span className="font-medium text-ink-2">{previewResult.provider_id}</span>
                      </span>
                    )}
                    {previewResult.model_id && (
                      <span>
                        Model: <span className="font-medium text-ink-2">{previewResult.model_id}</span>
                      </span>
                    )}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={closePreview}
                  aria-label="Close payload preview"
                  className="rounded-card border border-rule p-1.5 text-muted hover:text-ink"
                >
                  <X className="h-4 w-4" aria-hidden />
                </button>
              </div>
              <pre
                tabIndex={0}
                aria-label="Payload JSON"
                className="max-h-96 overflow-auto rounded-b-card bg-paper-2 p-4 font-outlier text-xs leading-relaxed break-words whitespace-pre text-ink-2"
              >{safeJson(previewResult.payload)}</pre>
            </section>
          )}

          <p className="mt-4 flex items-start gap-2 border-t border-rule pt-4 text-xs text-muted">
            <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
            <span>
              Non-secret settings are saved locally to ai-settings.json. API keys live only in
              OpenCode's credential store and are never returned to the browser.
            </span>
          </p>
        </Panel>
      )}

      {/* 6 · Test & save */}
      {settingsLoaded && (
        <Panel
          title="6 · Test & save"
          subtitle="Check the current selection, then save your settings."
          actions={
            dirty ? (
              <span className="inline-flex items-center rounded-pill border border-accent px-2.5 py-1 text-xs font-medium whitespace-nowrap text-accent">
                Unsaved changes
              </span>
            ) : null
          }
        >
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={handleTest}
              disabled={testing || !settings.provider_id || !settings.model_id}
              aria-describedby="ai-test-help"
              className="inline-flex h-10 items-center gap-2 rounded-card border border-accent px-4 text-sm font-bold whitespace-nowrap text-ink hover:bg-paper-3 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {testing ? (
                <RefreshCw className="h-4 w-4 text-accent motion-safe:animate-spin" aria-hidden />
              ) : (
                <PlugZap className="h-4 w-4 text-accent" aria-hidden />
              )}
              {testing ? 'Testing…' : 'Test connection'}
            </button>
            <button
              type="button"
              onClick={handleSave}
              disabled={!dirty || saving}
              className="inline-flex h-10 items-center gap-2 rounded-card bg-accent px-4 text-sm font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {saving ? (
                <RefreshCw className="h-4 w-4 motion-safe:animate-spin" aria-hidden />
              ) : (
                <Save className="h-4 w-4" aria-hidden />
              )}
              {saving ? 'Saving…' : 'Save settings'}
            </button>
          </div>
          <p id="ai-test-help" className="mt-2 text-sm text-muted">
            {settings.provider_id && settings.model_id
              ? 'The connection test uses the current provider and model selection, including unsaved changes.'
              : 'Select a provider and model above to test the connection.'}
          </p>

          {saveMsg && (
            <p role="status" className="mt-3 flex items-start gap-2 text-sm font-medium text-success">
              <CircleCheck className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
              <span>{saveMsg}</span>
            </p>
          )}
          {saveError && (
            <div
              role="alert"
              className="mt-3 flex items-start gap-2.5 rounded-card border border-error bg-paper px-4 py-3"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-error" aria-hidden />
              <div className="min-w-0">
                <p className="text-sm font-bold text-ink">Could not save settings</p>
                <p className="mt-0.5 text-sm break-words text-muted">{saveError}</p>
              </div>
            </div>
          )}

          {okResult && (
            <div role="status" className="mt-4 rounded-card border border-success bg-paper px-4 py-3.5">
              <div className="flex items-start gap-3">
                <CircleCheck className="mt-0.5 h-5 w-5 shrink-0 text-success" aria-hidden />
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-bold text-ink">Connection OK</p>
                  <p className="mt-0.5 text-sm break-words text-ink-2">
                    {[okProviderName, okModelName].filter(Boolean).join(' / ') || 'Model responded'}
                  </p>
                  {okReply && (
                    <div className="mt-2.5 rounded-card border border-rule bg-paper-2 px-3 py-2">
                      <p className="text-xs font-medium text-muted">Reply</p>
                      <p className="mt-1 font-outlier text-xs leading-relaxed break-words whitespace-pre-wrap text-ink-2">
                        {okReply}
                      </p>
                    </div>
                  )}
                  {(okLatency !== null ||
                    okHasTokens ||
                    (okCost !== null && okCost > 0) ||
                    okTestedAt !== '') && (
                    <div className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
                      {okLatency !== null && (
                        <span>
                          Latency:{' '}
                          <span className="num font-medium text-ink-2">
                            {Math.round(okLatency)} ms
                          </span>
                        </span>
                      )}
                      {okHasTokens && (
                        <span className="num">
                          Tokens: {okTokIn ?? 0} in + {okTokOut ?? 0} out
                          {okTokReasoning !== null && okTokReasoning > 0
                            ? ` + ${okTokReasoning} reasoning`
                            : ''}
                        </span>
                      )}
                      {okCost !== null && okCost > 0 && (
                        <span className="num">Cost: {formatCostUsd(okCost)}</span>
                      )}
                      {okTestedAt !== '' && <span>Tested {okTestedAt}</span>}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {failResult && (
            <div role="alert" className="mt-4 rounded-card border border-error bg-paper px-4 py-3.5">
              <div className="flex items-start gap-3">
                <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="text-sm font-bold text-ink">Connection failed</p>
                    {failKind && (
                      <span className="inline-flex items-center rounded-pill border border-error px-2 py-0.5 font-outlier text-xs font-medium text-error">
                        {failKind}
                      </span>
                    )}
                  </div>
                  <p className="mt-1 text-sm break-words text-ink-2">
                    {failResult.message
                      ? String(failResult.message)
                      : 'The test did not succeed and returned no further detail.'}
                  </p>
                  {failTestedAt && <p className="mt-2 text-xs text-muted">Tested {failTestedAt}</p>}
                </div>
              </div>
            </div>
          )}

          {testError && (
            <div role="alert" className="mt-4 rounded-card border border-error bg-paper px-4 py-3.5">
              <div className="flex items-start gap-3">
                <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
                <div className="min-w-0">
                  <p className="text-sm font-bold text-ink">Connection test failed</p>
                  <p className="mt-1 text-sm break-words text-ink-2">{testError}</p>
                </div>
              </div>
            </div>
          )}
        </Panel>
      )}
    </div>
  )
}
