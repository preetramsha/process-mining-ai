import { OpenCode } from "@opencode/sdk"
import { AGENT_ID, createAiPlugin } from "./plugin.js"
import { config } from "./config.js"

const MODELS_TTL_MS = 30_000
const TEST_TIMEOUT_MS = 45_000
const PERMISSION_REPLY_TIMEOUT_MS = 10_000
const CREDENTIAL_LABEL = "Process Mining AI"

const PREFERRED_PROVIDER_ORDER = ["commandcode", "deepseek", "openrouter", "openai", "opencode", "google", "anthropic"]

let host = null
let initPromise = null
let hostInitError = null
let hostEpoch = 0
let modelsCache = null
let modelsCacheAt = 0
let permissionWatcher = null

/** Active plan runs keyed by request_id (single-threaded event loop, synchronous map access). */
const activePlans = new Map()
/** Per-session bound analysis contexts read by the registered agent tools. */
const contextStore = new Map()

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

const listData = (response) => {
  if (Array.isArray(response)) return response
  if (Array.isArray(response?.data)) return response.data
  return []
}

const numOrNull = (value) => (typeof value === "number" && Number.isFinite(value) ? value : null)

const isActiveModel = (m) => Boolean(m && m.providerID && m.id && m.enabled !== false && m.status !== "disabled")
const isChatModel = (m) => !m.type || m.type === "chat"

const providerDisplayName = (id, fallback) => {
  const label = String(fallback || id || "")
  if (!label) return id
  if (id === "commandcode" && /commandcode/i.test(label)) return "CommandCode"
  return label
}

const byName = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" })

/* ------------------------------------------------------------------ */
/* Permission auto-reject                                              */
/* ------------------------------------------------------------------ */

/** Reply "reject" to a pending permission request; bounded wait, never throws or leaks rejections. */
async function replyReject(opencode, sessionID, requestID) {
  let timer = null
  try {
    const replied = Promise.resolve()
      .then(() => opencode.permission.reply({ sessionID, requestID, decision: "reject" }))
      .then(
        () => true,
        () => false,
      )
    const timedOut = new Promise((resolve) => {
      timer = setTimeout(() => resolve(false), PERMISSION_REPLY_TIMEOUT_MS)
    })
    return (await Promise.race([replied, timedOut])) === true
  } catch {
    return false
  } finally {
    if (timer) clearTimeout(timer)
  }
}

/** Reject pending permission requests for one session, or for the sandbox location when omitted. */
async function rejectPendingPermissionsOn(opencode, sessionID = null) {
  if (!opencode?.permission) return 0
  let requests = []
  try {
    if (sessionID) {
      requests = listData(await opencode.permission.list({ sessionID }))
    } else {
      requests = listData(await opencode.permission.request.list({ location: { directory: config.sandboxDir } }))
    }
  } catch {
    return 0
  }
  let rejected = 0
  for (const request of requests) {
    if (!request || !request.id || !request.sessionID) continue
    if (sessionID && request.sessionID !== sessionID) continue
    const ok = await replyReject(opencode, request.sessionID, request.id)
    if (ok) rejected += 1
  }
  return rejected
}

export async function rejectPendingPermissions(sessionID = null) {
  if (!host) return 0
  return rejectPendingPermissionsOn(host, sessionID)
}

function stopPermissionWatcher() {
  const watcher = permissionWatcher
  permissionWatcher = null
  if (!watcher) return
  try {
    watcher.controller.abort()
  } catch {
    // ignore
  }
}

function startPermissionWatcher(opencode) {
  stopPermissionWatcher()
  const controller = new AbortController()
  const watcher = { controller, task: null }
  permissionWatcher = watcher
  const run = async () => {
    try {
      for await (const event of opencode.events.subscribe({ types: ["permission.asked"], signal: controller.signal })) {
        if (controller.signal.aborted) break
        if (!event || event.type !== "permission.asked") continue
        const data = event.data || {}
        const requestID = data.id
        const sessionID = data.sessionID
        if (!requestID || !sessionID) continue
        // Fire-and-forget with its own bounded timeout so the event stream never blocks.
        void replyReject(opencode, sessionID, requestID)
      }
    } catch (error) {
      if (!controller.signal.aborted && permissionWatcher === watcher) {
        console.error(`[ai-service] permission watcher stopped: ${error?.message || String(error)}`)
      }
    }
  }
  watcher.task = run()
  watcher.task.catch(() => {})
}

/* ------------------------------------------------------------------ */
/* Catalog                                                             */
/* ------------------------------------------------------------------ */

/** Poll until at least one active chat model is registered (or the deadline passes). */
async function waitForModels(opencode, timeoutMs = 45_000) {
  const deadline = Date.now() + timeoutMs
  let models = []
  while (Date.now() < deadline) {
    try {
      models = listData(await opencode.model.list())
    } catch {
      models = []
    }
    if (models.some((m) => isActiveModel(m) && isChatModel(m))) break
    await sleep(400)
  }
  return models
}

/**
 * Extract safe credential metadata only. Raw key/oauth values never leave this function and
 * are never logged, cached, or returned.
 */
async function credentialSummary(opencode) {
  const byIntegration = new Map()
  try {
    const rows = listData(await opencode.credential.list())
    for (const row of rows) {
      if (!row || !row.integrationID) continue
      const value = row.value && typeof row.value === "object" ? row.value : {}
      const key = value.type === "key" && typeof value.key === "string" ? value.key : null
      const meta = {
        id: row.id || null,
        integrationID: row.integrationID,
        label: row.label || "API key",
        active: Boolean(row.active),
        valueType: value.type || null,
        last4: key && key.length >= 4 ? key.slice(-4) : null,
      }
      if (!byIntegration.has(row.integrationID)) byIntegration.set(row.integrationID, [])
      byIntegration.get(row.integrationID).push(meta)
    }
  } catch {
    // Credentials can still be loading during provider bootstrap; treat as "none detected" for now.
  }
  return byIntegration
}

async function buildCatalog(opencode, fallbackModels = null) {
  let allModels = []
  try {
    allModels = listData(await opencode.model.list())
  } catch {
    allModels = []
  }
  if (allModels.length === 0 && Array.isArray(fallbackModels) && fallbackModels.length > 0) allModels = fallbackModels

  const active = allModels.filter(isActiveModel)
  const chatModels = active.filter(isChatModel)

  let providerRows = []
  try {
    providerRows = listData(await opencode.provider.list())
  } catch {
    providerRows = []
  }
  const providerNames = new Map()
  const providerIntegrations = new Map()
  for (const p of providerRows) {
    if (!p || !p.id) continue
    providerNames.set(p.id, p.name || p.id)
    providerIntegrations.set(p.id, p.integrationID || p.id)
  }

  let integrations = new Map()
  try {
    const rows = listData(await opencode.integration.list())
    integrations = new Map()
    for (const row of rows) {
      if (!row || !row.id) continue
      integrations.set(row.id, row)
    }
  } catch {
    // If integration.list fails, connected falls back to credential metadata only.
    integrations = new Map()
  }

  const credentialsByIntegration = await credentialSummary(opencode)

  const grouped = new Map()
  for (const m of chatModels) {
    if (!grouped.has(m.providerID)) grouped.set(m.providerID, [])
    const firstCost = Array.isArray(m.cost) && m.cost.length > 0 && m.cost[0] ? m.cost[0] : null
    const variants = Array.isArray(m.variants)
      ? m.variants.map((v) => (v && typeof v.id === "string" && v.id ? v.id : null)).filter(Boolean)
      : []
    grouped.get(m.providerID).push({
      id: m.id,
      modelID: m.modelID || m.id,
      providerID: m.providerID,
      ref: `${m.providerID}/${m.id}`,
      name: m.name || m.id,
      family: m.family || null,
      type: m.type || null,
      chat: true,
      tools: m.capabilities?.tools === true,
      context: numOrNull(m.limit?.context),
      output: numOrNull(m.limit?.output),
      inputCost: numOrNull(firstCost?.input),
      outputCost: numOrNull(firstCost?.output),
      status: m.status || null,
      variants,
    })
  }

  const providers = []
  for (const [id, list] of grouped.entries()) {
    if (list.length === 0) continue
    list.sort((a, b) => byName(a.name, b.name))

    const integrationID = providerIntegrations.get(id) || id
    const credentialRows = credentialsByIntegration.get(integrationID) || credentialsByIntegration.get(id) || []
    const activeCredential = credentialRows.find((c) => c.active && c.last4) || credentialRows.find((c) => c.active) || null
    const keyConfigured = Boolean(activeCredential)
    const keyLast4 = activeCredential && activeCredential.valueType === "key" ? activeCredential.last4 : null
    const keySource = activeCredential ? (activeCredential.label === CREDENTIAL_LABEL ? "ai-service" : "opencode-auth") : null

    const integration = integrations.get(integrationID) || integrations.get(id) || null
    const connections = integration && Array.isArray(integration.connections) ? integration.connections : []
    const hasLiveConnection = connections.some((c) => c && (!c.status || c.status.status !== "needs_auth"))
    const connected = hasLiveConnection || keyConfigured

    providers.push({
      id,
      name: providerDisplayName(id, providerNames.get(id) || id),
      integrationID,
      connected,
      keyConfigured,
      keyLast4,
      keySource,
      models: list,
    })
  }

  providers.sort((a, b) => {
    const ai = PREFERRED_PROVIDER_ORDER.indexOf(a.id)
    const bi = PREFERRED_PROVIDER_ORDER.indexOf(b.id)
    if (ai !== -1 || bi !== -1) return (ai === -1 ? 999 : ai) - (bi === -1 ? 999 : bi)
    return byName(a.name, b.name)
  })

  return {
    providers,
    totalModels: providers.reduce((sum, p) => sum + p.models.length, 0),
    refreshedAt: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
  }
}

/* ------------------------------------------------------------------ */
/* Host lifecycle                                                      */
/* ------------------------------------------------------------------ */

export async function initHost() {
  if (host) return host
  if (initPromise) return initPromise
  hostInitError = null
  const epoch = hostEpoch
  initPromise = (async () => {
    let instance = null
    try {
      instance = await OpenCode.create({
        database: { path: config.opencodeDb },
        plugins: [
          createAiPlugin({
            getContext: (sessionID) => contextStore.get(String(sessionID)) || null,
          }),
        ],
        log: { level: "error", emit: () => {} },
      })
      const initialModels = await waitForModels(instance)
      // Imported OpenCode credentials can settle slightly after the model registry; wait briefly
      // so the first catalog includes accurate key-status metadata.
      await sleep(1200)
      if (epoch !== hostEpoch) throw new Error("OpenCode host initialization was cancelled")
      const catalog = await buildCatalog(instance, initialModels)
      if (epoch !== hostEpoch) throw new Error("OpenCode host initialization was cancelled")
      modelsCache = catalog
      modelsCacheAt = Date.now()
      host = instance
      hostInitError = null
      startPermissionWatcher(instance)
      return host
    } catch (error) {
      hostInitError = error?.message || String(error)
      if (instance) {
        try {
          await instance.close()
        } catch {
          // ignore
        }
      }
      throw error
    }
  })()
  try {
    return await initPromise
  } catch (error) {
    initPromise = null
    throw error
  }
}

export function hostStatus() {
  return { ready: Boolean(host), error: host ? null : hostInitError }
}

export function getHost() {
  if (!host) throw new Error("OpenCode host is not initialized")
  return host
}

export async function refreshModels(force = false) {
  if (!host) throw new Error("OpenCode host is not initialized")
  if (!force && modelsCache && Date.now() - modelsCacheAt < MODELS_TTL_MS) return modelsCache
  const catalog = await buildCatalog(host)
  modelsCache = catalog
  modelsCacheAt = Date.now()
  return catalog
}

export async function getCatalog(force = false) {
  return refreshModels(force)
}

export async function findModel(providerID, modelID) {
  const catalog = await refreshModels(false)
  for (const p of catalog.providers) {
    if (p.id !== providerID) continue
    const model = p.models.find((m) => m.chat && (m.id === modelID || m.modelID === modelID))
    if (model) return { provider: p, model }
  }
  return null
}

/**
 * Store an active API key for a provider in the embedded OpenCode credential store.
 * The key is never logged or returned; only its last 4 characters and provider metadata are exposed.
 * Creating a new active credential for an integration deactivates that integration's previous active key.
 */
export async function saveProviderApiKey(providerID, apiKey) {
  if (!host) throw new Error("OpenCode host is not ready yet")
  const pid = String(providerID ?? "").trim()
  const key = String(apiKey ?? "").trim()
  if (!pid) throw new Error("Provider is required")
  if (!key) throw new Error("API key is required")
  if (key.length < 8) throw new Error("API key looks too short (minimum 8 characters)")
  if (key.length > 4096) throw new Error("API key is too long")
  if (/[\r\n\t]/.test(key)) throw new Error("API key must be a single line")
  const providerRows = listData(await host.provider.list().catch(() => ({ data: [] })))
  const providerRow = providerRows.find((p) => p && p.id === pid)
  if (!providerRow) {
    const catalog = await refreshModels(false).catch(() => null)
    const known = catalog?.providers?.some((p) => p.id === pid)
    if (!known) throw new Error(`Unknown provider "${pid}"`)
    // Keyless providers (for example the built-in OpenCode free models) may not expose an
    // integration row; API keys cannot be attached to them here.
    throw new Error(`${pid} does not expose an API-key integration in this OpenCode host`)
  }
  const integrationID = providerRow.integrationID || providerRow.id || pid
  await host.credential.create({
    integrationID,
    label: CREDENTIAL_LABEL,
    value: { type: "key", key },
    activate: true,
  })
  await sleep(500)
  let catalog = null
  try {
    catalog = await refreshModels(true)
  } catch {
    catalog = modelsCache
  }
  return {
    saved: {
      providerID: pid,
      integrationID,
      label: CREDENTIAL_LABEL,
      last4: key.slice(-4),
    },
    catalog,
  }
}

/* ------------------------------------------------------------------ */
/* Connection test                                                     */
/* ------------------------------------------------------------------ */

const classifyError = (message = "") => {
  const m = String(message).toLowerCase()
  if (/401|403|api key|unauthor|auth|expired|invalid key|no credentials?|credential/.test(m)) return "auth"
  if (/quota|credit|billing|429|rate limit|usage limit|limit reached/.test(m)) return "quota"
  if (/no-route|model.*(?:unavailable|not found)|not available|unknown model|invalid model/.test(m)) return "model"
  if (/timeout|timed out|aborted/.test(m)) return "timeout"
  return "other"
}

export async function testConnection(providerID, modelID) {
  const pid = String(providerID ?? "").trim()
  const mid = String(modelID ?? "").trim()
  const current = host
  if (!current) {
    return { ok: false, kind: "host", message: "OpenCode host is not ready yet", latencyMs: 0, providerID: pid, modelID: mid }
  }

  let found = null
  try {
    found = await findModel(pid, mid)
  } catch (error) {
    const message = String(error?.message || error || "Could not load the model catalog")
    return { ok: false, kind: classifyError(message), message: message.slice(0, 300), latencyMs: 0, providerID: pid, modelID: mid }
  }
  if (!found) {
    return {
      ok: false,
      kind: "model",
      message: `Model ${pid}/${mid} is not available in the current OpenCode catalog.`,
      latencyMs: 0,
      providerID: pid,
      modelID: mid,
    }
  }

  const startedAt = Date.now()
  let sessionID = null
  let permissionTimer = null
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), TEST_TIMEOUT_MS)
  try {
    const session = await current.sessions.create({
      location: { directory: config.sandboxDir },
      title: "AI connection test",
      agent: AGENT_ID,
      model: { providerID: pid, id: found.model.id || mid },
    })
    sessionID = session.id

    // Guarantee pending permission requests cannot stall the test: reject them while we wait.
    let rejecting = false
    permissionTimer = setInterval(() => {
      if (rejecting) return
      rejecting = true
      rejectPendingPermissions(sessionID)
        .catch(() => {})
        .finally(() => {
          rejecting = false
        })
    }, 500)

    await current.sessions.prompt(
      { sessionID, text: "Reply with exactly: OK. Do not use any tools." },
      { signal: controller.signal },
    )
    await current.sessions.wait({ sessionID }, { signal: controller.signal })

    const messages = listData(await current.sessions.context({ sessionID }))
    const assistant = messages.filter((m) => m && m.type === "assistant")
    const errorEntry = assistant.find((m) => m.error)
    let errorMessage = ""
    if (errorEntry) {
      const err = errorEntry.error
      errorMessage = String((err && typeof err === "object" ? err.message || err.type : err) || "Provider error")
    }
    const text = assistant
      .flatMap((m) => (Array.isArray(m.content) ? m.content : []))
      .filter((p) => p && p.type === "text" && typeof p.text === "string" && p.text)
      .map((p) => p.text)
      .join(" ")
      .trim()

    const tokens = { input: 0, output: 0, reasoning: 0 }
    let cost = 0
    for (const m of assistant) {
      if (m.tokens) {
        tokens.input += Number(m.tokens.input || 0)
        tokens.output += Number(m.tokens.output || 0)
        tokens.reasoning += Number(m.tokens.reasoning || 0)
      }
      cost += Number(m.cost || 0)
    }

    const latencyMs = Date.now() - startedAt
    if (errorMessage) {
      return { ok: false, kind: classifyError(errorMessage), message: errorMessage.slice(0, 300), latencyMs, providerID: pid, modelID: mid }
    }
    if (!text) {
      return {
        ok: false,
        kind: "other",
        message: "The model returned no text. Check provider status and try again.",
        latencyMs,
        providerID: pid,
        modelID: mid,
      }
    }
    return {
      ok: true,
      kind: null,
      message: null,
      reply: text.slice(0, 200),
      latencyMs,
      providerID: pid,
      modelID: mid,
      providerName: found.provider.name,
      modelName: found.model.name,
      tokens,
      costUsd: Math.round(cost * 1_000_000) / 1_000_000,
    }
  } catch (error) {
    const aborted = controller.signal.aborted
    const message = aborted ? `Connection test timed out after ${Math.round(TEST_TIMEOUT_MS / 1000)}s` : String(error?.message || error)
    return {
      ok: false,
      kind: aborted ? "timeout" : classifyError(message),
      message: message.slice(0, 300),
      latencyMs: Date.now() - startedAt,
      providerID: pid,
      modelID: mid,
    }
  } finally {
    clearTimeout(timer)
    if (permissionTimer) clearInterval(permissionTimer)
    if (sessionID) {
      try {
        await current.sessions.remove({ sessionID })
      } catch {
        // Best-effort cleanup only; the test session can remain in the embedded host DB.
      }
    }
  }
}

/* ------------------------------------------------------------------ */
/* Plan runner                                                         */
/* ------------------------------------------------------------------ */

const clampInt = (value, min, max, fallback) => {
  const n = typeof value === "number" ? value : Number(value)
  if (!Number.isFinite(n)) return fallback
  return Math.min(max, Math.max(min, Math.trunc(n)))
}

const emptyTokens = () => ({ input: 0, output: 0, reasoning: 0, cache_read: 0 })

const httpError = (status, message) => {
  const error = new Error(message)
  error.status = status
  return error
}

function planResult(overrides = {}) {
  return {
    ok: false,
    cancelled: false,
    timed_out: false,
    limit_reached: false,
    kind: null,
    error: null,
    text: "",
    submitted_plan: null,
    trace: [],
    tokens: emptyTokens(),
    cost_usd: 0,
    latency_ms: 0,
    provider_id: "",
    model_id: "",
    session_id: null,
    ...overrides,
  }
}

function cloneTrace(trace) {
  if (!Array.isArray(trace)) return []
  return trace
    .filter((entry) => entry && typeof entry === "object")
    .map((entry) => ({
      tool: entry.tool,
      label: entry.label,
      status: entry.status,
      detail: entry.detail,
      // Only run_python entries carry input/result (capped in tools.js); absent otherwise.
      ...(entry.input !== undefined ? { input: entry.input } : {}),
      ...(entry.result !== undefined ? { result: entry.result } : {}),
    }))
}

function interruptSession(opencode, sessionID) {
  if (!opencode?.sessions?.interrupt || !sessionID) return
  try {
    Promise.resolve(opencode.sessions.interrupt({ sessionID, resume: false })).catch(() => {})
  } catch {
    // best-effort
  }
}

/** Bind the analysis context for one embedded OpenCode session. */
export function bindContext(sessionID, context) {
  if (sessionID === undefined || sessionID === null || !context) return
  contextStore.set(String(sessionID), context)
}

/** Remove the bound analysis context for a session. */
export function unbindContext(sessionID) {
  if (sessionID === undefined || sessionID === null) return
  contextStore.delete(String(sessionID))
}

/**
 * Run one generic plan/ask request through the embedded OpenCode host.
 * Input is normalized by server.js: { request_id, provider_id, model_id, text, tool_context?,
 * max_steps?, timeout_ms?, title? }. Never logs prompt or response text.
 */
export async function runPlan(request) {
  const requestID = String(request?.request_id ?? "").trim()
  const pid = String(request?.provider_id ?? "").trim()
  const mid = String(request?.model_id ?? "").trim()
  const text = typeof request?.text === "string" ? request.text : ""

  if (!requestID) throw httpError(400, "request_id is required")
  if (activePlans.has(requestID)) throw httpError(409, "Request already running")

  const current = host
  if (!current) {
    return planResult({ kind: "host", error: "OpenCode host is not ready yet", provider_id: pid, model_id: mid })
  }

  const startedAt = Date.now()
  const controller = new AbortController()
  const context = {
    analysis_id: request?.analysis_id ?? null,
    toolContext:
      request?.tool_context && typeof request.tool_context === "object" && !Array.isArray(request.tool_context)
        ? request.tool_context
        : null,
    maxSteps: clampInt(request?.max_steps, 1, 50, 8),
    toolCalls: 0,
    trace: [],
    step: "Preparing request…",
    submittedPlan: null,
    limitReached: false,
  }
  const active = {
    controller,
    sessionID: null,
    cancelled: false,
    timedOut: false,
    context,
    startedAt,
    host: current,
    providerID: pid,
    modelID: mid,
  }
  // Register synchronously before the first await so duplicate request_ids are rejected.
  activePlans.set(requestID, active)

  let sessionID = null
  let timeoutTimer = null
  let watchdog = null
  let timeoutMs = 0
  let assistantText = ""
  let transcriptError = ""
  let promptError = ""
  const tokens = emptyTokens()
  let cost = 0

  const finish = () => {
    const base = {
      text: assistantText,
      submitted_plan: context.submittedPlan ?? null,
      trace: cloneTrace(context.trace),
      tokens: { ...tokens },
      cost_usd: Math.round(cost * 1_000_000) / 1_000_000,
      latency_ms: Date.now() - startedAt,
      provider_id: pid,
      model_id: mid,
      session_id: sessionID,
    }
    const flags = {
      cancelled: Boolean(active.cancelled),
      timed_out: Boolean(active.timedOut),
      limit_reached: Boolean(context.limitReached),
    }
    if (flags.cancelled) {
      return planResult({ ...base, ...flags, ok: false, kind: "cancelled", error: "Cancelled" })
    }
    if (flags.timed_out) {
      const seconds = timeoutMs / 1000
      const secondsLabel = Number.isInteger(seconds) ? String(seconds) : seconds.toFixed(1)
      return planResult({
        ...base,
        ...flags,
        ok: false,
        kind: "timeout",
        error: `Request timed out after ${secondsLabel}s`,
      })
    }
    if (flags.limit_reached) {
      return planResult({ ...base, ...flags, ok: false, kind: "limit", error: "Step limit reached" })
    }
    const errorMessage = transcriptError || promptError
    if (errorMessage) {
      return planResult({
        ...base,
        ...flags,
        ok: false,
        kind: classifyError(errorMessage),
        error: errorMessage.slice(0, 400),
      })
    }
    if (!assistantText && context.submittedPlan === null) {
      return planResult({ ...base, ...flags, ok: false, kind: "other", error: "The model returned no text." })
    }
    return planResult({ ...base, ...flags, ok: true, kind: null, error: null })
  }

  try {
    let found = null
    let catalogError = ""
    try {
      found = await findModel(pid, mid)
    } catch (error) {
      catalogError = String(error?.message || error || "Could not load the model catalog")
    }
    if (active.cancelled) return finish()
    if (catalogError) {
      return planResult({
        kind: classifyError(catalogError),
        error: catalogError.slice(0, 400),
        latency_ms: Date.now() - startedAt,
        provider_id: pid,
        model_id: mid,
      })
    }
    if (!found) {
      return planResult({
        kind: "model",
        error: `Model ${pid}/${mid} is not available in the current OpenCode catalog.`,
        provider_id: pid,
        model_id: mid,
      })
    }
    if (host !== current) {
      return planResult({ kind: "host", error: "OpenCode host is not ready yet", provider_id: pid, model_id: mid })
    }

    try {
      const session = await current.sessions.create({
        location: { directory: config.sandboxDir },
        title:
          typeof request?.title === "string" && request.title.trim()
            ? request.title.trim().slice(0, 200)
            : "AI request",
        agent: AGENT_ID,
        model: { providerID: pid, id: found.model.id || mid },
      })
      sessionID = session?.id || null
    } catch (error) {
      if (active.cancelled) return finish()
      const message = String(error?.message || error || "Could not create OpenCode session")
      return planResult({
        kind: classifyError(message),
        error: message.slice(0, 400),
        latency_ms: Date.now() - startedAt,
        provider_id: pid,
        model_id: mid,
      })
    }
    if (!sessionID) {
      if (active.cancelled) return finish()
      return planResult({
        kind: "other",
        error: "Could not create OpenCode session",
        latency_ms: Date.now() - startedAt,
        provider_id: pid,
        model_id: mid,
      })
    }

    active.sessionID = sessionID
    bindContext(sessionID, context)
    context.step = "Thinking…"
    if (active.cancelled) return finish()

    // Timeout only when timeout_ms is a positive number; null/0/undefined means unlimited.
    const rawTimeout = request?.timeout_ms
    timeoutMs = typeof rawTimeout === "number" && Number.isFinite(rawTimeout) && rawTimeout > 0 ? Math.trunc(rawTimeout) : 0
    if (timeoutMs > 0) {
      timeoutTimer = setTimeout(() => {
        if (active.cancelled || active.timedOut) return
        active.timedOut = true
        try {
          controller.abort()
        } catch {
          // ignore
        }
        interruptSession(current, sessionID)
      }, timeoutMs)
    }

    // Lightweight watchdog: reject every pending permission request and enforce the tool step limit.
    let rejectingPermissions = false
    let limitTriggered = false
    watchdog = setInterval(() => {
      if (context.limitReached && !limitTriggered && !active.cancelled && !active.timedOut) {
        limitTriggered = true
        try {
          controller.abort()
        } catch {
          // ignore
        }
        interruptSession(current, sessionID)
      }
      if (rejectingPermissions) return
      rejectingPermissions = true
      rejectPendingPermissions(sessionID)
        .catch(() => {})
        .finally(() => {
          rejectingPermissions = false
        })
    }, 400)

    let promptSent = false
    try {
      await current.sessions.prompt({ sessionID, text }, { signal: controller.signal })
      promptSent = true
    } catch (error) {
      const aborted = controller.signal.aborted || active.cancelled || active.timedOut || context.limitReached
      if (!aborted) promptError = String(error?.message || error || "Prompt failed")
    }

    if (promptSent && !active.cancelled && !active.timedOut && !context.limitReached) {
      try {
        await current.sessions.wait({ sessionID }, { signal: controller.signal })
      } catch {
        // Abort/transient wait errors are expected after cancel/timeout/limit; inspect transcript below.
      }
    }

    let messages = []
    try {
      messages = listData(await current.sessions.context({ sessionID }))
    } catch {
      messages = []
    }
    const assistant = messages.filter((m) => m && m.type === "assistant")
    const errorEntry = assistant.find((m) => m.error)
    if (errorEntry) {
      const err = errorEntry.error
      transcriptError = String((err && typeof err === "object" ? err.message || err.type : err) || "Provider error")
    }
    assistantText = assistant
      .flatMap((m) => (Array.isArray(m.content) ? m.content : []))
      .filter((p) => p && p.type === "text" && typeof p.text === "string" && p.text)
      .map((p) => p.text.trim())
      .filter(Boolean)
      .join("\n")
      .trim()
    for (const m of assistant) {
      if (m.tokens) {
        for (const key of ["input", "output", "reasoning"]) {
          const n = Number(m.tokens[key])
          if (Number.isFinite(n)) tokens[key] += n
        }
        const cacheRead = Number(m.tokens.cache?.read)
        if (Number.isFinite(cacheRead)) tokens.cache_read += cacheRead
      }
      const entryCost = Number(m.cost)
      if (Number.isFinite(entryCost)) cost += entryCost
    }
    return finish()
  } catch (error) {
    const message = String(error?.message || error || "AI request failed")
    return planResult({
      ok: false,
      cancelled: Boolean(active.cancelled),
      timed_out: Boolean(active.timedOut),
      limit_reached: Boolean(context.limitReached),
      kind: classifyError(message),
      error: message.slice(0, 400),
      latency_ms: Date.now() - startedAt,
      provider_id: pid,
      model_id: mid,
      session_id: sessionID,
      trace: cloneTrace(context.trace),
      tokens: { ...tokens },
      cost_usd: Math.round(cost * 1_000_000) / 1_000_000,
    })
  } finally {
    if (timeoutTimer) clearTimeout(timeoutTimer)
    if (watchdog) clearInterval(watchdog)
    if (sessionID) unbindContext(sessionID)
    if (activePlans.get(requestID) === active) activePlans.delete(requestID)
    if (current && sessionID) {
      try {
        await current.sessions.remove({ sessionID })
      } catch {
        // Best-effort session cleanup per privacy requirement.
      }
    }
  }
}

/** True while a plan request with this request_id is active. */
export function isPlanActive(requestID) {
  return activePlans.has(String(requestID ?? "").trim())
}

/** Live status for an active plan request. Never exposes prompt/response text. */
export function getPlanStatus(requestID) {
  const id = String(requestID ?? "").trim()
  const active = activePlans.get(id)
  if (!active) {
    return {
      active: false,
      request_id: id,
      step: null,
      trace: [],
      tool_calls: 0,
      elapsed_ms: 0,
      cancelled: false,
      timed_out: false,
      limit_reached: false,
    }
  }
  const context = active.context || {}
  return {
    active: true,
    request_id: id,
    step: typeof context.step === "string" ? context.step : null,
    trace: cloneTrace(context.trace),
    tool_calls: Number.isFinite(context.toolCalls) ? context.toolCalls : 0,
    elapsed_ms: Math.max(0, Date.now() - active.startedAt),
    cancelled: Boolean(active.cancelled),
    timed_out: Boolean(active.timedOut),
    limit_reached: Boolean(context.limitReached),
  }
}

/** Cancel an active plan request. Idempotent; returns cancelled:false when nothing is active. */
export function cancelPlan(requestID) {
  const id = String(requestID ?? "").trim()
  const active = activePlans.get(id)
  if (!active) return { ok: true, cancelled: false, request_id: id }
  try {
    active.cancelled = true
    if (active.context && typeof active.context === "object") active.context.step = "Cancelling…"
    try {
      active.controller.abort()
    } catch {
      // ignore
    }
    interruptSession(active.host, active.sessionID)
  } catch {
    // best-effort
  }
  return { ok: true, cancelled: true, request_id: id }
}

export async function closeHost() {
  hostEpoch += 1
  stopPermissionWatcher()
  for (const active of activePlans.values()) {
    try {
      active.cancelled = true
      if (active.context && typeof active.context === "object") active.context.step = "Cancelling…"
      active.controller.abort()
      interruptSession(active.host, active.sessionID)
    } catch {
      // best-effort
    }
  }
  activePlans.clear()
  contextStore.clear()
  const current = host
  host = null
  initPromise = null
  modelsCache = null
  modelsCacheAt = 0
  hostInitError = null
  if (!current) return
  try {
    await rejectPendingPermissionsOn(current)
  } catch {
    // best-effort
  }
  try {
    await current.close()
  } catch {
    // ignore
  }
}
