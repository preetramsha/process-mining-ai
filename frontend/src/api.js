async function parse(res) {
  const body = await res.json().catch(() => ({}))
  if (!res.ok || body.error) throw new Error(body.error || `Request failed (${res.status})`)
  return body
}

// ---- Session caches --------------------------------------------------------
// Re-uploading the same file in this session must not re-process it:
// preview / validate / import results are memoised by file content hash
// (SHA-256) plus the options that affect them. The API caches the same
// way, so a page reload still hits the server cache instead of re-running discovery.

const previewCache = new Map()
const validateCache = new Map()
const importCache = new Map()

function setCache(map, key, value, maxItems = 5) {
  map.delete(key)
  map.set(key, value)
  while (map.size > maxItems) map.delete(map.keys().next().value)
}

async function fileCacheKey(file) {
  try {
    if (globalThis.crypto?.subtle) {
      const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
      const hex = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('')
      return `sha256:${hex}`
    }
  } catch {
    // fall through to the identity key below
  }
  return `${file.name}:${file.size}:${file.lastModified}`
}

function optionsKey(payload) {
  return JSON.stringify(payload)
}

export async function fetchSample() {
  return parse(await fetch('/api/sample'))
}

export async function analyzeCsv(csv) {
  const res = await fetch('/api/analyze', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ csv }),
  })
  return parse(res)
}

export async function fetchHealth() {
  return parse(await fetch('/api/health'))
}

// ---- Import wizard -------------------------------------------------------

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error('Could not read the selected file'))
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1] ?? '')
    reader.readAsDataURL(file)
  })
}

// POST JSON via XHR so upload progress can be reported to the wizard.
function postJson(path, payload, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', path)
    xhr.setRequestHeader('Content-Type', 'application/json')
    if (onProgress) {
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100))
      }
    }
    xhr.onerror = () => reject(new Error('Network error while contacting the API'))
    xhr.onload = () => {
      let body = {}
      try {
        body = JSON.parse(xhr.responseText)
      } catch {
        body = {}
      }
      if (xhr.status >= 400 && !body.error) {
        reject(new Error(`Request failed (${xhr.status})`))
      } else {
        resolve(body)
      }
    }
    xhr.send(JSON.stringify(payload))
  })
}

export async function previewUpload(file, { onProgress, delimiter } = {}) {
  const cacheKey = `${await fileCacheKey(file)}:${delimiter && delimiter !== 'auto' ? delimiter : 'auto'}`
  const cached = previewCache.get(cacheKey)
  if (cached) {
    onProgress?.(100)
    return { ...cached, filename: file.name, cached: true }
  }
  const content_base64 = await fileToBase64(file)
  const payload = { filename: file.name, content_base64 }
  if (delimiter && delimiter !== 'auto') payload.delimiter = delimiter
  const body = await postJson('/api/import/preview', payload, onProgress)
  if (body.error) throw new Error(body.error)
  setCache(previewCache, cacheKey, body)
  return body
}

export async function validateUpload(
  uploadId,
  mapping,
  {
    excludedColumns = [],
    excludedRows = [],
    rowFixes = [],
    excludeAllInvalid = false,
    activityAliases = {},
  } = {},
) {
  const cacheKey = optionsKey({
    uploadId,
    mapping,
    excludedColumns,
    excludedRows,
    rowFixes,
    excludeAllInvalid,
    activityAliases,
  })
  const cached = validateCache.get(cacheKey)
  if (cached) return cached
  const body = await postJson('/api/import/validate', {
    upload_id: uploadId,
    mapping,
    excluded_columns: excludedColumns,
    excluded_rows: excludedRows,
    row_fixes: rowFixes,
    exclude_all_invalid: excludeAllInvalid,
    activity_aliases: activityAliases,
  })
  if (body.error) throw new Error(body.error)
  setCache(validateCache, cacheKey, body, 10)
  return body
}

export async function importUpload(
  uploadId,
  mapping,
  {
    onProgress,
    excludedColumns = [],
    excludedRows = [],
    rowFixes = [],
    excludeAllInvalid = false,
    activityAliases = {},
    aiFixes = [],
  } = {},
) {
  // Same file + mapping + row decisions already imported in this
  // session: return the cached result without contacting the API.
  const cacheKey = optionsKey({
    uploadId,
    mapping,
    excludedColumns,
    excludedRows,
    rowFixes,
    excludeAllInvalid,
    activityAliases,
    aiFixes,
  })
  const cached = importCache.get(cacheKey)
  if (cached) {
    onProgress?.(100)
    return { ...cached, cached: true }
  }
  // Returns the parsed body either way: on blocking errors it carries
  // { error, errors, warnings, stats } for the wizard to display.
  const body = await postJson(
    '/api/import',
    {
      upload_id: uploadId,
      mapping,
      excluded_columns: excludedColumns,
      excluded_rows: excludedRows,
      row_fixes: rowFixes,
      exclude_all_invalid: excludeAllInvalid,
      activity_aliases: activityAliases,
      ai_fixes: aiFixes,
    },
    onProgress,
  )
  if (!body.error) setCache(importCache, cacheKey, body)
  return body
}

// ---- Import history ---------------------------------------------------------

export async function fetchHistory() {
  let res
  try {
    res = await fetch('/api/import/history')
  } catch {
    throw new Error('History unavailable: the API is not reachable. Is it running on port 8080?')
  }
  if (res.status === 404) {
    throw new Error(
      'History endpoint not found (404) — the API server is running old code. Restart it (uv run python api.py) to load the latest backend.',
    )
  }
  return parse(res)
}

export async function loadHistoryItem(historyId) {
  const body = await postJson('/api/import/history/load', { history_id: historyId })
  if (body.error) throw new Error(body.error)
  return body
}

export async function clearHistory() {
  return parse(await fetch('/api/import/history/clear', { method: 'POST' }))
}

// ---- AI providers and settings ----------------------------------------------

function postAiJson(path, payload) {
  return fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export async function fetchAiStatus() {
  return parse(await fetch('/api/ai/status'))
}

export async function fetchAiProviders({ refresh = false } = {}) {
  return parse(await fetch(`/api/ai/providers${refresh ? '?refresh=1' : ''}`))
}

export async function refreshAiProviders() {
  return parse(await postAiJson('/api/ai/providers/refresh', {}))
}

export async function fetchAiSettings() {
  return parse(await fetch('/api/ai/settings'))
}

export async function saveAiSettings(settings) {
  return parse(await postAiJson('/api/ai/settings', settings))
}

// Resolves with the test payload even when result.ok is false: provider or
// sidecar failures are reported in-band (200) and only HTTP/body errors throw.
export async function testAiConnection({ provider_id, model_id }) {
  return parse(await postAiJson('/api/ai/test', { provider_id, model_id }))
}

export async function saveAiProviderKey(providerId, apiKey) {
  return parse(
    await postAiJson('/api/ai/provider-key', { provider_id: providerId, api_key: apiKey }),
  )
}

// ---- AI plans, jobs, preview, fixes and questions ---------------------------

export async function startAiPlan(analysisId, { force = false, auto = false } = {}) {
  return parse(
    await postAiJson('/api/ai/plan', { analysis_id: analysisId, force, auto }),
  )
}

export async function fetchAiJob(jobId) {
  return parse(await postAiJson('/api/ai/job', { job_id: jobId }))
}

export async function cancelAiJob(jobId) {
  return parse(await postAiJson('/api/ai/cancel', { job_id: jobId }))
}

export async function previewAiPayload(analysisId, overrides = {}) {
  return parse(await postAiJson('/api/ai/preview', { analysis_id: analysisId, ...overrides }))
}

export async function suggestAiFixes(payload) {
  return parse(await postAiJson('/api/ai/suggest-fixes', payload))
}

export async function askAi(analysisId, question) {
  return parse(await postAiJson('/api/ai/ask', { analysis_id: analysisId, question }))
}

// Conversational chat: send the recent [{role, content}] history; poll the
// returned job with fetchAiJob (its trace carries live tool calls).
export async function startAiChat(analysisId, messages) {
  return parse(await postAiJson('/api/ai/chat', { analysis_id: analysisId, messages }))
}

// Persistent chat conversations (SQLite in db/app.db server-side). Sending
// appends the user message server-side and returns the started job; poll it
// with fetchAiJob, then refetch the conversation for the persisted reply.
export async function fetchChatConversations(analysisId) {
  return parse(await postAiJson('/api/chat/conversations', { analysis_id: analysisId }))
}

export async function createChatConversation(analysisId, title) {
  return parse(await postAiJson('/api/chat/conversations/create', { analysis_id: analysisId, title }))
}

export async function fetchChatConversation(conversationId) {
  return parse(await postAiJson('/api/chat/conversations/get', { id: conversationId }))
}

export async function deleteChatConversation(conversationId) {
  return parse(await postAiJson('/api/chat/conversations/delete', { id: conversationId }))
}

export async function sendChatMessage(conversationId, content) {
  return parse(await postAiJson('/api/chat/send', { conversation_id: conversationId, content }))
}
