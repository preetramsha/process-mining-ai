import { timingSafeEqual } from "node:crypto"
import { config, prepareOpencodeEnvironment } from "./config.js"

// Isolate OpenCode config discovery (no global MCP servers/plugins) BEFORE loading @opencode/sdk.
// Existing OpenCode provider credentials remain available through the shared data directory.
prepareOpencodeEnvironment()

const {
  initHost,
  hostStatus,
  getCatalog,
  refreshModels,
  saveProviderApiKey,
  testConnection,
  runPlan,
  isPlanActive,
  getPlanStatus,
  cancelPlan,
  closeHost,
} = await import("./opencode-host.js")

const JSON_HEADERS = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" }
const TOKEN_BUFFER = Buffer.from(config.sidecarToken, "utf8")

const MAX_REQUEST_ID_CHARS = 200
const MAX_TEXT_CHARS = 400_000
const MAX_TIMEOUT_MS = 7 * 24 * 60 * 60 * 1000

const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: JSON_HEADERS })
const fail = (status, message) => json({ error: message }, status)

const emptyTokens = () => ({ input: 0, output: 0, reasoning: 0, cache_read: 0 })

function planErrorShape(kind, error, providerID, modelID) {
  return {
    ok: false,
    cancelled: false,
    timed_out: false,
    limit_reached: false,
    kind,
    error,
    text: "",
    submitted_plan: null,
    trace: [],
    tokens: emptyTokens(),
    cost_usd: 0,
    latency_ms: 0,
    provider_id: providerID,
    model_id: modelID,
    session_id: null,
  }
}

function isAuthorized(req) {
  const header = req.headers.get("authorization") || ""
  const match = /^Bearer[ ]+(.+)$/i.exec(header.trim())
  if (!match) return false
  const supplied = Buffer.from(match[1].trim(), "utf8")
  if (supplied.length === 0 || supplied.length !== TOKEN_BUFFER.length) return false
  try {
    return timingSafeEqual(supplied, TOKEN_BUFFER)
  } catch {
    return false
  }
}

async function readJsonBody(req) {
  let text = ""
  try {
    text = await req.text()
  } catch {
    return { ok: false }
  }
  if (!text.trim()) return { ok: true, body: {} }
  try {
    const parsed = JSON.parse(text)
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return { ok: false }
    return { ok: true, body: parsed }
  } catch {
    return { ok: false }
  }
}

/** Await host init; initHost retries automatically after a previous failure. */
async function ensureHost() {
  try {
    await initHost()
    return { ok: true, error: null }
  } catch (error) {
    return { ok: false, error: error?.message || String(error || "OpenCode host is not ready yet") }
  }
}

async function handleRequest(req, url) {
  const method = req.method.toUpperCase()
  const path = url.pathname

  if (!isAuthorized(req)) return fail(401, "Unauthorized")

  if (method === "GET" && path === "/health") {
    return json({ ok: true, host: hostStatus(), version: "1" })
  }

  if (method === "GET" && path === "/providers") {
    const ready = await ensureHost()
    if (!ready.ok) return fail(503, ready.error || "OpenCode host is not ready yet")
    try {
      const catalog = url.searchParams.get("refresh") === "1" ? await refreshModels(true) : await getCatalog(false)
      return json(catalog)
    } catch (error) {
      return fail(503, error?.message || "Model catalog is not ready")
    }
  }

  if (method === "POST" && path === "/providers/refresh") {
    const ready = await ensureHost()
    if (!ready.ok) return fail(503, ready.error || "OpenCode host is not ready yet")
    try {
      return json(await refreshModels(true))
    } catch (error) {
      return fail(503, error?.message || "Could not refresh models")
    }
  }

  if (method === "POST" && path === "/providers/key") {
    const parsed = await readJsonBody(req)
    if (!parsed.ok) return fail(400, "Invalid JSON body")
    const body = parsed.body
    const providerID = typeof body.provider_id === "string" ? body.provider_id.trim() : ""
    const apiKey = typeof body.api_key === "string" ? body.api_key : ""
    if (!providerID) return fail(400, "provider_id is required")
    if (!apiKey.trim()) return fail(400, "api_key is required")
    const ready = await ensureHost()
    if (!ready.ok) return fail(503, ready.error || "OpenCode host is not ready yet")
    try {
      const result = await saveProviderApiKey(providerID, apiKey)
      return json({ saved: result.saved, catalog: result.catalog })
    } catch (error) {
      const message = error?.message || "Could not save API key"
      if (/host is not (?:ready|initialized)/i.test(message)) return fail(503, message)
      return fail(400, message)
    }
  }

  if (method === "POST" && path === "/test") {
    const parsed = await readJsonBody(req)
    if (!parsed.ok) return fail(400, "Invalid JSON body")
    const body = parsed.body
    const providerID = typeof body.provider_id === "string" ? body.provider_id.trim() : ""
    const modelID = typeof body.model_id === "string" ? body.model_id.trim() : ""
    if (!providerID || !modelID) return fail(400, "provider_id and model_id are required")
    const ready = await ensureHost()
    if (!ready.ok) {
      const detail = ready.error ? `OpenCode host is not ready yet: ${ready.error}` : "OpenCode host is not ready yet"
      return json({ ok: false, kind: "host", message: detail.slice(0, 300), latencyMs: 0, providerID, modelID })
    }
    try {
      const result = await testConnection(providerID, modelID)
      return json(result)
    } catch (error) {
      const message = String(error?.message || error || "Connection test failed")
      return json({ ok: false, kind: "other", message: message.slice(0, 300), latencyMs: 0, providerID, modelID })
    }
  }

  if (method === "POST" && path === "/plan") {
    const parsed = await readJsonBody(req)
    if (!parsed.ok) return fail(400, "Invalid JSON body")
    const body = parsed.body

    const requestID = typeof body.request_id === "string" ? body.request_id.trim() : ""
    if (!requestID) return fail(400, "request_id is required")
    if (requestID.length > MAX_REQUEST_ID_CHARS) return fail(400, "request_id is too long")

    const providerID = typeof body.provider_id === "string" ? body.provider_id.trim() : ""
    const modelID = typeof body.model_id === "string" ? body.model_id.trim() : ""
    if (!providerID || !modelID) return fail(400, "provider_id and model_id are required")
    if (providerID.length > 200 || modelID.length > 200) return fail(400, "provider_id or model_id is too long")

    if (typeof body.text !== "string" || !body.text.trim()) return fail(400, "text is required")
    if (body.text.length > MAX_TEXT_CHARS) return fail(413, "text is too long")

    let maxSteps = 8
    if (body.max_steps !== undefined && body.max_steps !== null) {
      if (
        typeof body.max_steps !== "number" ||
        !Number.isInteger(body.max_steps) ||
        body.max_steps < 1 ||
        body.max_steps > 50
      ) {
        return fail(400, "max_steps must be an integer between 1 and 50")
      }
      maxSteps = body.max_steps
    }

    let timeoutMs = null
    if (body.timeout_ms !== undefined && body.timeout_ms !== null) {
      if (
        typeof body.timeout_ms !== "number" ||
        !Number.isFinite(body.timeout_ms) ||
        !Number.isInteger(body.timeout_ms) ||
        body.timeout_ms < 0
      ) {
        return fail(400, "timeout_ms must be a positive integer or null")
      }
      if (body.timeout_ms > MAX_TIMEOUT_MS) return fail(400, "timeout_ms is too large")
      timeoutMs = body.timeout_ms === 0 ? null : body.timeout_ms
    }

    let toolContext = null
    if (body.tool_context !== undefined && body.tool_context !== null) {
      if (typeof body.tool_context !== "object" || Array.isArray(body.tool_context)) {
        return fail(400, "tool_context must be an object or null")
      }
      toolContext = body.tool_context
    }

    let title = null
    if (body.title !== undefined && body.title !== null) {
      if (typeof body.title !== "string") return fail(400, "title must be a string")
      const trimmedTitle = body.title.trim()
      if (trimmedTitle.length > 200) return fail(400, "title is too long")
      title = trimmedTitle || null
    }

    const ready = await ensureHost()
    if (!ready.ok) {
      const detail = ready.error
        ? `OpenCode host is not ready yet: ${ready.error}`
        : "OpenCode host is not ready yet"
      return json(planErrorShape("host", detail.slice(0, 400), providerID, modelID))
    }

    // Duplicate check + runPlan start happen synchronously in one tick so no other request can
    // interleave; runPlan registers the active request before its first await.
    if (isPlanActive(requestID)) return fail(409, "Request already running")
    let planPromise
    try {
      planPromise = runPlan({
        request_id: requestID,
        provider_id: providerID,
        model_id: modelID,
        text: body.text,
        tool_context: toolContext,
        max_steps: maxSteps,
        timeout_ms: timeoutMs,
        title,
      })
    } catch (error) {
      if (error?.status === 409) return fail(409, "Request already running")
      if (error?.status === 400) return fail(400, error.message || "Invalid request")
      const message = String(error?.message || error || "AI request failed")
      return json(planErrorShape("other", message.slice(0, 400), providerID, modelID))
    }

    // Stream leading-whitespace keepalives (valid JSON whitespace) while the plan runs so Bun's
    // connection idle timeout never drops long model/agent calls. The final JSON result follows.
    const encoder = new TextEncoder()
    let settled = false
    let keepAlive = null
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(" "))
        keepAlive = setInterval(() => {
          if (settled) return
          try {
            controller.enqueue(encoder.encode(" "))
          } catch {
            if (keepAlive) clearInterval(keepAlive)
          }
        }, 5000)
        const finishStream = (payload) => {
          settled = true
          if (keepAlive) clearInterval(keepAlive)
          try {
            controller.enqueue(encoder.encode(payload))
            controller.close()
          } catch {
            // Client already disconnected.
          }
        }
        planPromise.then(
          (result) => finishStream(JSON.stringify(result)),
          (error) => {
            const message = String(error?.message || error || "AI request failed")
            finishStream(JSON.stringify(planErrorShape("other", message.slice(0, 400), providerID, modelID)))
          },
        )
      },
      cancel() {
        if (settled) return
        settled = true
        if (keepAlive) clearInterval(keepAlive)
        // The HTTP client went away; stop the orphaned model run.
        try {
          cancelPlan(requestID)
        } catch {
          // best-effort
        }
      },
    })
    return new Response(stream, { status: 200, headers: JSON_HEADERS })
  }

  if (method === "GET" && path === "/plan/status") {
    const requestID = (url.searchParams.get("request_id") || "").trim()
    if (!requestID) return fail(400, "request_id is required")
    if (requestID.length > MAX_REQUEST_ID_CHARS) return fail(400, "request_id is too long")
    return json(getPlanStatus(requestID))
  }

  if (method === "POST" && path === "/cancel") {
    const parsed = await readJsonBody(req)
    if (!parsed.ok) return fail(400, "Invalid JSON body")
    const requestID = typeof parsed.body.request_id === "string" ? parsed.body.request_id.trim() : ""
    if (!requestID) return fail(400, "request_id is required")
    if (requestID.length > MAX_REQUEST_ID_CHARS) return fail(400, "request_id is too long")
    return json(cancelPlan(requestID))
  }

  return fail(404, "Not found")
}

const fetchHandler = async (req) => {
  const url = new URL(req.url)
  const started = Date.now()
  let res
  try {
    res = await handleRequest(req, url)
  } catch (error) {
    console.error(`[ai-service] ${req.method} ${url.pathname} failed: ${error?.message || String(error)}`)
    res = fail(500, "Internal server error")
  }
  // Lightweight request log: method, path (no query string), status and duration only.
  if (url.pathname !== "/health") {
    console.log(`${req.method} ${url.pathname} ${res.status} ${Date.now() - started}ms`)
  }
  return res
}

let server = null
try {
  server = Bun.serve({
    hostname: config.host,
    port: config.port,
    idleTimeout: 255,
    maxRequestBodySize: 2_000_000,
    fetch: fetchHandler,
  })
} catch (error) {
  console.error(`Failed to start AI sidecar: ${error?.message || String(error)}`)
  try {
    await closeHost()
  } catch {
    // ignore
  }
  process.exit(1)
}
console.log(`AI sidecar listening at http://${config.host}:${server.port}`)

// Start the embedded OpenCode host eagerly without blocking the HTTP server.
initHost()
  .then(() => {
    if (hostStatus().ready) console.log("OpenCode host ready.")
  })
  .catch((error) => {
    console.error(`OpenCode host init failed: ${error?.message || String(error)}`)
  })

let shuttingDown = false
async function shutdown(signal) {
  if (shuttingDown) return
  shuttingDown = true
  console.log(`${signal} received — shutting down.`)
  try {
    if (server) server.stop(true)
  } catch {
    // ignore
  }
  try {
    await Promise.race([
      closeHost().catch(() => {}),
      new Promise((resolve) => setTimeout(resolve, 6000)),
    ])
  } catch {
    // ignore
  }
  process.exit(0)
}

process.on("SIGINT", () => {
  void shutdown("SIGINT")
})
process.on("SIGTERM", () => {
  void shutdown("SIGTERM")
})
process.on("unhandledRejection", (reason) => {
  console.error(`[ai-service] unhandled rejection: ${reason?.message || String(reason)}`)
})
process.on("uncaughtException", (error) => {
  console.error(`[ai-service] uncaught exception: ${error?.message || String(error)}`)
})
