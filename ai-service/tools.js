/**
 * Bounded, read-only process-mining tools for the embedded OpenCode agent.
 *
 * All analysis data comes from `bound.toolContext` (already built, redacted and capped by
 * the Python app). Every handler validates its input defensively, never throws, updates the
 * bound session context (step / trace / tool-call count) and size-caps its JSON output.
 *
 * `run_python` (adapted from trading-ai-agent's tool) runs calculations in the shared
 * `python-use/` uv venv under `python-use/sandbox_runner.py`'s audit hook, with the bound
 * redacted context written as `context.json` inside a throwaway workspace. The source is
 * screened first (network/subprocess/secret/path escapes rejected) and workspace is deleted
 * after each run.
 */
import { spawn } from "node:child_process"
import { existsSync, mkdtempSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

export const TOOL_NAMES = [
  "list_facts",
  "get_fact",
  "get_edge_stats",
  "get_variant",
  "compare_variants",
  "get_case_summary",
  "segment",
  "run_python",
  "submit_plan",
]

const REPO_ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
export const PYTHON_USE_DIR = join(REPO_ROOT, "python-use")

/** Screen run_python source: reject obvious escape hatches before anything runs. */
const PYTHON_FORBIDDEN = [
  /\bimport\s+(?:[\w.]+\s*,\s*)*(?:os|sys|pathlib|shutil|glob|importlib|builtins|ctypes|cffi|socket|ssl|http|urllib|urllib3|requests|httpx|aiohttp|ftplib|smtplib|telnetlib|sqlite3|subprocess|multiprocessing|threading|signal|pty|fcntl|resource|pickle|marshal|shelve|code|codeop|tempfile|webbrowser|xmlrpc|asyncio|select|selectors)\b/i,
  /\bfrom\s+(?:os|sys|pathlib|shutil|glob|importlib|builtins|ctypes|cffi|socket|ssl|http|urllib|urllib3|requests|httpx|aiohttp|ftplib|smtplib|telnetlib|sqlite3|subprocess|multiprocessing|threading|signal|pty|fcntl|resource|pickle|marshal|shelve|code|codeop|tempfile|webbrowser|xmlrpc|asyncio|select|selectors)(?:\.|\s+)/i,
  /\b__builtins__\b/,
  /\b__import__\s*\(/,
  /\b(?:getattr|setattr|globals|locals|vars|compile|breakpoint)\s*\(/,
  /\bsocket\b/i,
  /\burllib\b/i,
  /\brequests\b/i,
  /\bhttp\.client\b/i,
  /\bftplib\b/i,
  /\bsmtplib\b/i,
  /\bsubprocess\b/i,
  /\bos\.(?:system|popen|environ|exec|spawn|fork|listdir|scandir|remove|unlink|rename|replace|open|read|walk|kill|setuid|setgid)\b/i,
  /\b(?:sys|pathlib)\./i,
  /\bos\./i,
  /\bpopen\b/i,
  /\bsqlite3\b/i,
  /\bexec\s*\(/i,
  /\beval\s*\(/i,
  /\.\.[\\/]/,
  /\/(Users|home|root|etc|private|var|proc|sys|dev)\//,
  /[A-Za-z]:[\\/]/,
  /\.env\b/i,
  /\.sqlite3?\b/i,
]

export function pythonCodeViolation(code) {
  const source = String(code || "")
  return PYTHON_FORBIDDEN.some((pattern) => pattern.test(source)) ? "forbidden" : null
}

function pythonUsePython() {
  const candidates = [
    process.env.PYTHON_USE_PYTHON,
    join(PYTHON_USE_DIR, ".venv", "Scripts", "python.exe"),
    join(PYTHON_USE_DIR, ".venv", "bin", "python"),
  ].filter(Boolean)
  return candidates.find((p) => existsSync(p)) || null
}

export const NO_CONTEXT_ERROR =
  "No analysis context is bound to this session. Return the final answer as JSON text."

export const MAX_TOOL_OUTPUT_CHARS = 20_000

const MAX_FACT_CHARS = 16_000
const MAX_LIST_FACTS = 50
const MAX_VARIANT_STEPS = 30
const MAX_CASE_ACTIVITIES = 30
const MAX_CASE_STRING = 200
const MAX_SEGMENT_GROUPS = 20
const MAX_DETAIL_CHARS = 240
const MAX_ARG_CHARS = 200
const MAX_TYPE_CHARS = 100
const MAX_METRIC_CHARS = 40
const CASE_ALIAS_RE = /^case_[0-9]{3,6}$/
const SEGMENT_METRICS = { duration: "avg_hours", rework: "rework_rate", variant_mix: "variant_share" }

const TOOL_DESCRIPTIONS = {
  list_facts:
    "List available analysis fact summaries (id, type, sample_size, score). Optionally filter by exact fact type. Read-only.",
  get_fact:
    "Read one analysis fact by its id from the supplied analysis context. Read-only.",
  get_edge_stats:
    "Read transition statistics (count, avg_hours, max_hours, median, p90) for a directed edge between two activities. Read-only.",
  get_variant:
    "Inspect one process variant (activities and summary metrics) by variant id (for example \"v0\" or an index). Read-only.",
  compare_variants:
    "Compare two process variants: counts, share, average duration, shared steps and steps unique to each variant. Read-only.",
  get_case_summary:
    "Inspect one case summary by case_alias (format case_000 to case_999999). Read-only.",
  segment:
    "Compare groups of one attribute for a metric: duration (avg_hours), rework (rework_rate) or variant_mix (variant_share). Read-only.",
  run_python:
    "Run a Python calculation in the shared python-use/ uv venv (numpy, pandas, polars, scipy, scikit-learn, statsmodels, networkx). The bound redacted analysis context is loaded from context.json in the working directory (json.load(open('context.json')) gives {facts, edges, variants, cases, segments}); print results to stdout. Sandboxed: no network, subprocesses, secrets or paths outside the workspace; code using them is rejected. Fresh process per call, 20s default timeout (max 60s).",
  submit_plan:
    "Submit the final structured plan object exactly once. Only call this when the instructions ask you to submit a plan through the tool.",
}

/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */

const isPlainObject = (value) => Boolean(value) && typeof value === "object" && !Array.isArray(value)

const numOrNull = (value) => (typeof value === "number" && Number.isFinite(value) ? value : null)
const numOrZero = (value) => (typeof value === "number" && Number.isFinite(value) ? value : 0)

const round6 = (value) => Math.round(value * 1_000_000) / 1_000_000

const truncate = (value, max) => {
  const s = String(value ?? "")
  if (s.length <= max) return s
  return `${s.slice(0, Math.max(0, max - 1))}…`
}

/** Deep-clone JSON-safe data with depth/size limits; never throws, never mutates the source. */
function sanitizeDeep(value, opts, depth = 0, stack = new WeakSet()) {
  const maxString = opts.maxString ?? 2000
  const maxArray = opts.maxArray ?? 200
  const maxDepth = opts.maxDepth ?? 8
  const maxKeys = opts.maxKeys ?? 200
  if (value === null) return null
  const type = typeof value
  if (type === "string") return truncate(value, maxString)
  if (type === "number") return Number.isFinite(value) ? value : null
  if (type === "boolean") return value
  if (type === "bigint") return truncate(value.toString(), maxString)
  if (type !== "object") return null
  if (depth >= maxDepth) return "[truncated]"
  if (stack.has(value)) return "[circular]"
  stack.add(value)
  try {
    if (Array.isArray(value)) {
      const out = []
      const limit = Math.min(value.length, maxArray)
      for (let i = 0; i < limit; i += 1) out.push(sanitizeDeep(value[i], opts, depth + 1, stack))
      if (value.length > limit) out.push(`… ${value.length - limit} more`)
      return out
    }
    const out = {}
    let count = 0
    for (const key of Object.keys(value)) {
      if (count >= maxKeys) break
      if (key === "__proto__") continue
      const raw = value[key]
      const rawType = typeof raw
      if (rawType === "undefined" || rawType === "function" || rawType === "symbol") continue
      const safeKey = key.length > 120 ? `${key.slice(0, 119)}…` : key
      out[safeKey] = sanitizeDeep(raw, opts, depth + 1, stack)
      count += 1
    }
    return out
  } finally {
    stack.delete(value)
  }
}

function deepCloneJson(value, depth = 0, stack = new WeakSet()) {
  if (value === null) return null
  const type = typeof value
  if (type === "string" || type === "boolean") return value
  if (type === "number") return Number.isFinite(value) ? value : null
  if (type !== "object") return undefined
  if (depth > 32) return undefined
  if (stack.has(value)) return undefined
  stack.add(value)
  try {
    if (Array.isArray(value)) {
      const out = []
      for (const item of value) {
        const cloned = deepCloneJson(item, depth + 1, stack)
        out.push(cloned === undefined ? null : cloned)
      }
      return out
    }
    const out = {}
    for (const [key, raw] of Object.entries(value)) {
      if (key === "__proto__") continue
      const cloned = deepCloneJson(raw, depth + 1, stack)
      if (cloned !== undefined) out[key] = cloned
    }
    return out
  } finally {
    stack.delete(value)
  }
}

function jsonLength(value) {
  try {
    return JSON.stringify(value).length
  } catch {
    return Infinity
  }
}

/** Build a valid JSON string with {ok:true, truncated:true, preview} that fits within maxChars. */
export function truncatedPreviewJson(str, maxChars = MAX_TOOL_OUTPUT_CHARS) {
  const source = typeof str === "string" ? str : ""
  let n = Math.min(source.length, maxChars)
  for (let i = 0; i < 24 && n > 0; i += 1) {
    const candidate = JSON.stringify({ ok: true, truncated: true, preview: source.slice(0, n) })
    if (candidate.length <= maxChars) return candidate
    const excess = candidate.length - maxChars
    n -= Math.max(1, excess)
  }
  return JSON.stringify({ ok: true, truncated: true, preview: "" })
}

/** Return `result` unchanged if its JSON fits; otherwise return a size-capped preview wrapper. */
export function fitResultSize(result, maxChars = MAX_TOOL_OUTPUT_CHARS) {
  let str
  try {
    str = JSON.stringify(result)
  } catch {
    return { ok: false, error: "Result could not be serialized." }
  }
  if (typeof str !== "string") return { ok: false, error: "Result could not be serialized." }
  if (str.length <= maxChars) return result
  try {
    return JSON.parse(truncatedPreviewJson(str, maxChars))
  } catch {
    return { ok: true, truncated: true, preview: "" }
  }
}

/* ------------------------------------------------------------------ */
/* Input validation                                                    */
/* ------------------------------------------------------------------ */

function unknownKeysError(input, allowed) {
  for (const key of Object.keys(input)) {
    if (!allowed.includes(key)) return `Unknown input field: ${truncate(key, 40)}.`
  }
  return null
}

function readString(input, field, { required = true, max = MAX_ARG_CHARS } = {}) {
  const raw = input[field]
  if (raw === undefined || raw === null) {
    return required ? { error: `${field} is required.` } : { value: null }
  }
  if (typeof raw !== "string") return { error: `${field} must be a string.` }
  const value = raw.trim()
  if (!value) return required ? { error: `${field} is required.` } : { value: null }
  if (value.length > max) return { error: `${field} is too long.` }
  return { value }
}

/* ------------------------------------------------------------------ */
/* Tool labels                                                         */
/* ------------------------------------------------------------------ */

const FIXED_LABELS = {
  list_facts: "Listing facts…",
  get_fact: "Reading a fact…",
  get_edge_stats: "Checking an edge…",
  get_variant: "Inspecting a variant…",
  compare_variants: "Comparing variants…",
  get_case_summary: "Inspecting a case…",
  segment: "Comparing segments…",
  run_python: "Running a Python calculation…",
  submit_plan: "Submitting the plan…",
}

function labelFor(name, input) {
  if (name === "list_facts") {
    const safe = isPlainObject(input) ? input : {}
    const t = readString(safe, "type", { required: false, max: MAX_TYPE_CHARS })
    if (!t.error && t.value) return `Listing ${truncate(t.value, 60)} facts…`
    return "Listing facts…"
  }
  return FIXED_LABELS[name] || `Running ${name}…`
}

/* ------------------------------------------------------------------ */
/* Data accessors (defensive about container shapes)                   */
/* ------------------------------------------------------------------ */

function factsList(data) {
  const raw = data?.facts
  if (Array.isArray(raw)) return raw.filter(isPlainObject)
  if (isPlainObject(raw)) {
    const out = []
    for (const [key, fact] of Object.entries(raw)) {
      if (!isPlainObject(fact)) continue
      out.push({ ...fact, id: fact.id !== undefined && fact.id !== null ? fact.id : key })
    }
    return out
  }
  return []
}

const factId = (fact) => (fact && fact.id !== undefined && fact.id !== null ? String(fact.id) : null)

function factScore(fact) {
  const score = numOrNull(fact?.score)
  return score === null ? Number.NEGATIVE_INFINITY : score
}

function compareFacts(a, b) {
  const sa = factScore(a)
  const sb = factScore(b)
  if (sa !== sb) return sb > sa ? 1 : -1
  return String(factId(a) ?? "").localeCompare(String(factId(b) ?? ""))
}

function factSummary(fact) {
  return {
    id: factId(fact),
    type: typeof fact.type === "string" ? fact.type : null,
    sample_size: numOrNull(fact.sample_size),
    score: numOrNull(fact.score),
  }
}

const FACT_PASSES = [
  { maxString: 4000, maxArray: 100, maxDepth: 8, maxKeys: 100 },
  { maxString: 1500, maxArray: 60, maxDepth: 7, maxKeys: 100 },
  { maxString: 600, maxArray: 40, maxDepth: 6, maxKeys: 80 },
  { maxString: 240, maxArray: 24, maxDepth: 5, maxKeys: 60 },
  { maxString: 120, maxArray: 12, maxDepth: 4, maxKeys: 40 },
  { maxString: 60, maxArray: 6, maxDepth: 3, maxKeys: 20 },
]

function capFactResult(fact) {
  for (const opts of FACT_PASSES) {
    const result = { ok: true, fact: sanitizeDeep(fact, opts) }
    if (jsonLength(result) <= MAX_FACT_CHARS) return result
  }
  const minimal = { ok: true, fact: sanitizeDeep(fact, FACT_PASSES[FACT_PASSES.length - 1]) }
  return fitResultSize(minimal, MAX_FACT_CHARS)
}

function edgesList(data) {
  const raw = data?.edges
  if (Array.isArray(raw)) return raw.filter(isPlainObject)
  if (isPlainObject(raw)) return Object.values(raw).filter(isPlainObject)
  return []
}

function variantEntries(data) {
  const raw = data?.variants
  if (Array.isArray(raw)) {
    const out = []
    raw.forEach((variant, index) => {
      if (isPlainObject(variant)) out.push({ variant, index, keyId: null })
    })
    return out
  }
  if (isPlainObject(raw)) {
    const out = []
    let index = 0
    for (const [key, variant] of Object.entries(raw)) {
      if (!isPlainObject(variant)) continue
      out.push({ variant, index, keyId: key })
      index += 1
    }
    return out
  }
  return []
}

function variantIdentity(entry) {
  const v = entry.variant
  const primary = []
  const secondary = []
  if (v.id !== undefined && v.id !== null && String(v.id) !== "") primary.push(String(v.id))
  if (v.variant_id !== undefined && v.variant_id !== null && String(v.variant_id) !== "") primary.push(String(v.variant_id))
  if (entry.keyId !== null && entry.keyId !== undefined && String(entry.keyId) !== "") primary.push(String(entry.keyId))
  if (v.variant_index !== undefined && v.variant_index !== null) secondary.push(String(v.variant_index))
  if (v.index !== undefined && v.index !== null) secondary.push(String(v.index))
  secondary.push(String(entry.index))
  return { primary, secondary, id: primary[0] ?? String(entry.index) }
}

function findVariant(data, variantID) {
  const entries = variantEntries(data)
  for (const entry of entries) {
    const ident = variantIdentity(entry)
    if (ident.primary.includes(variantID)) return { entry, resolvedId: ident.id }
  }
  for (const entry of entries) {
    const ident = variantIdentity(entry)
    if (ident.secondary.includes(variantID)) return { entry, resolvedId: ident.id }
  }
  return null
}

const variantActivities = (variant) => (Array.isArray(variant?.activities) ? variant.activities : [])

function activityLabel(step) {
  if (typeof step === "string") return step.trim()
  if (typeof step === "number" || typeof step === "boolean") return String(step)
  if (isPlainObject(step)) {
    for (const key of ["activity", "name", "label", "step"]) {
      if (typeof step[key] === "string" && step[key].trim()) return step[key].trim()
    }
    try {
      return JSON.stringify(sanitizeDeep(step, { maxString: 120, maxArray: 10, maxDepth: 3, maxKeys: 10 }))
    } catch {
      return ""
    }
  }
  return ""
}

function diffStepLists(a, b) {
  const remainingB = new Map()
  for (const step of b) remainingB.set(step, (remainingB.get(step) || 0) + 1)
  const shared = []
  const onlyA = []
  for (const step of a) {
    const left = remainingB.get(step) || 0
    if (left > 0) {
      shared.push(step)
      remainingB.set(step, left - 1)
    } else {
      onlyA.push(step)
    }
  }
  const leftoverB = new Map()
  for (const step of b) leftoverB.set(step, (leftoverB.get(step) || 0) + 1)
  for (const step of shared) leftoverB.set(step, (leftoverB.get(step) || 0) - 1)
  const onlyB = []
  for (const step of b) {
    const left = leftoverB.get(step) || 0
    if (left > 0) {
      onlyB.push(step)
      leftoverB.set(step, left - 1)
    }
  }
  return { shared_steps: shared, only_in_a: onlyA, only_in_b: onlyB }
}

function casesList(data) {
  const raw = data?.cases
  if (Array.isArray(raw)) return raw.filter(isPlainObject)
  if (isPlainObject(raw)) {
    const out = []
    for (const [key, item] of Object.entries(raw)) {
      if (!isPlainObject(item)) continue
      out.push({ ...item, case_alias: item.case_alias !== undefined && item.case_alias !== null ? item.case_alias : key })
    }
    return out
  }
  return []
}

function segmentEntry(data, attribute) {
  const raw = data?.segments
  if (isPlainObject(raw)) {
    if (!Object.prototype.hasOwnProperty.call(raw, attribute)) return null
    const entry = raw[attribute]
    return isPlainObject(entry) ? entry : null
  }
  if (Array.isArray(raw)) {
    const found = raw.find(
      (entry) => isPlainObject(entry) && String(entry.attribute ?? entry.name ?? "") === attribute,
    )
    return found || null
  }
  return null
}

function segmentGroups(entry) {
  if (!isPlainObject(entry)) return []
  const groups = entry.groups
  if (isPlainObject(groups)) {
    return Object.entries(groups)
      .filter(([, stats]) => isPlainObject(stats))
      .map(([key, stats]) => ({ key, stats }))
  }
  if (Array.isArray(groups)) {
    return groups
      .map((stats, index) => (isPlainObject(stats) ? { key: String(stats.group ?? stats.name ?? stats.value ?? stats.key ?? index), stats } : null))
      .filter(Boolean)
  }
  // Defensive fallback: the entry itself is a groups map.
  return Object.entries(entry)
    .filter(([key, stats]) => !["attribute", "metric", "groups", "name"].includes(key) && isPlainObject(stats))
    .map(([key, stats]) => ({ key, stats }))
}

/* ------------------------------------------------------------------ */
/* Handlers                                                            */
/* ------------------------------------------------------------------ */

function handleListFacts(input, data) {
  const unknown = unknownKeysError(input, ["type"])
  if (unknown) return { ok: false, error: unknown }
  const t = readString(input, "type", { required: false, max: MAX_TYPE_CHARS })
  if (t.error) return { ok: false, error: t.error }
  const type = t.value
  let facts = factsList(data)
  if (type !== null) facts = facts.filter((fact) => typeof fact.type === "string" && fact.type === type)
  const sorted = facts.slice().sort(compareFacts)
  const total = sorted.length
  const limited = sorted.slice(0, MAX_LIST_FACTS).map(factSummary)
  return { ok: true, facts: limited, total, truncated: total > MAX_LIST_FACTS }
}

function handleGetFact(input, data) {
  const unknown = unknownKeysError(input, ["id"])
  if (unknown) return { ok: false, error: unknown }
  const id = readString(input, "id", { required: true, max: MAX_ARG_CHARS })
  if (id.error) return { ok: false, error: id.error }
  const fact = factsList(data).find((item) => factId(item) === id.value)
  if (!fact) return { ok: false, error: "Unknown fact id." }
  return capFactResult(fact)
}

function handleGetEdgeStats(input, data) {
  const unknown = unknownKeysError(input, ["source", "target"])
  if (unknown) return { ok: false, error: unknown }
  const source = readString(input, "source", { required: true, max: MAX_ARG_CHARS })
  if (source.error) return { ok: false, error: source.error }
  const target = readString(input, "target", { required: true, max: MAX_ARG_CHARS })
  if (target.error) return { ok: false, error: target.error }
  const edge = edgesList(data).find(
    (item) => String(item.source ?? "").trim() === source.value && String(item.target ?? "").trim() === target.value,
  )
  if (!edge) return { ok: false, error: "Unknown edge." }
  return fitResultSize({ ok: true, edge: sanitizeDeep(edge, { maxString: 500, maxArray: 100, maxDepth: 6, maxKeys: 120 }) }, 18_000)
}

function handleGetVariant(input, data) {
  const unknown = unknownKeysError(input, ["variant_id"])
  if (unknown) return { ok: false, error: unknown }
  const variantID = readString(input, "variant_id", { required: true, max: MAX_ARG_CHARS })
  if (variantID.error) return { ok: false, error: variantID.error }
  const match = findVariant(data, variantID.value)
  if (!match) return { ok: false, error: "Unknown variant." }
  const variant = match.entry.variant
  const sanitized = sanitizeDeep(variant, { maxString: 500, maxArray: 100, maxDepth: 6, maxKeys: 120 })
  if (isPlainObject(sanitized) && Array.isArray(variant.activities)) {
    sanitized.activities = sanitizeDeep(variant.activities.slice(0, MAX_VARIANT_STEPS), {
      maxString: 500,
      maxArray: MAX_VARIANT_STEPS,
      maxDepth: 6,
      maxKeys: 40,
    })
  }
  return fitResultSize({ ok: true, variant: sanitized }, 18_000)
}

function handleCompareVariants(input, data) {
  const unknown = unknownKeysError(input, ["a", "b"])
  if (unknown) return { ok: false, error: unknown }
  const a = readString(input, "a", { required: true, max: MAX_ARG_CHARS })
  if (a.error) return { ok: false, error: a.error }
  const b = readString(input, "b", { required: true, max: MAX_ARG_CHARS })
  if (b.error) return { ok: false, error: b.error }
  const matchA = findVariant(data, a.value)
  if (!matchA) return { ok: false, error: "Unknown variant a." }
  const matchB = findVariant(data, b.value)
  if (!matchB) return { ok: false, error: "Unknown variant b." }

  const va = matchA.entry.variant
  const vb = matchB.entry.variant
  const stepsA = variantActivities(va).slice(0, MAX_VARIANT_STEPS).map(activityLabel)
  const stepsB = variantActivities(vb).slice(0, MAX_VARIANT_STEPS).map(activityLabel)
  const summary = (variant, id, steps) => ({
    id,
    count: numOrZero(variant.count),
    share_pct: numOrNull(variant.share_pct),
    avg_hours: numOrNull(variant.avg_hours),
    steps: steps.length,
  })
  const countA = numOrZero(va.count)
  const countB = numOrZero(vb.count)
  const shareA = numOrNull(va.share_pct)
  const shareB = numOrNull(vb.share_pct)
  const avgA = numOrNull(va.avg_hours)
  const avgB = numOrNull(vb.avg_hours)
  const diff = diffStepLists(stepsA, stepsB)
  const comparison = {
    a: summary(va, matchA.resolvedId, stepsA),
    b: summary(vb, matchB.resolvedId, stepsB),
    shared_steps: diff.shared_steps,
    only_in_a: diff.only_in_a,
    only_in_b: diff.only_in_b,
    count_diff: round6(countB - countA),
    share_pct_diff: shareA !== null && shareB !== null ? round6(shareB - shareA) : null,
    avg_hours_diff: avgA !== null && avgB !== null ? round6(avgB - avgA) : null,
  }
  return fitResultSize({ ok: true, comparison }, 18_000)
}

function handleGetCaseSummary(input, data) {
  const unknown = unknownKeysError(input, ["case_alias"])
  if (unknown) return { ok: false, error: unknown }
  const alias = readString(input, "case_alias", { required: true, max: 64 })
  if (alias.error) return { ok: false, error: alias.error }
  if (!CASE_ALIAS_RE.test(alias.value)) return { ok: false, error: "Invalid case alias." }
  const found = casesList(data).find((item) => String(item.case_alias ?? "") === alias.value)
  if (!found) return { ok: false, error: "Unknown case alias." }
  const clone = sanitizeDeep(found, { maxString: MAX_CASE_STRING, maxArray: 100, maxDepth: 6, maxKeys: 100 })
  if (isPlainObject(clone) && Array.isArray(found.activities)) {
    clone.activities = sanitizeDeep(found.activities.slice(0, MAX_CASE_ACTIVITIES), {
      maxString: MAX_CASE_STRING,
      maxArray: MAX_CASE_ACTIVITIES,
      maxDepth: 4,
      maxKeys: 40,
    })
  }
  return fitResultSize({ ok: true, case: clone }, 18_000)
}

function handleSegment(input, data) {
  const unknown = unknownKeysError(input, ["attribute", "metric"])
  if (unknown) return { ok: false, error: unknown }
  const attribute = readString(input, "attribute", { required: true, max: MAX_ARG_CHARS })
  if (attribute.error) return { ok: false, error: attribute.error }
  const metric = readString(input, "metric", { required: true, max: MAX_METRIC_CHARS })
  if (metric.error) return { ok: false, error: metric.error }
  const metricField = SEGMENT_METRICS[metric.value]
  if (!metricField || !Object.prototype.hasOwnProperty.call(SEGMENT_METRICS, metric.value)) {
    return { ok: false, error: "Unknown segment metric." }
  }
  const entry = segmentEntry(data, attribute.value)
  if (!entry) return { ok: false, error: "Unknown segment attribute." }
  const rows = segmentGroups(entry).map(({ key, stats }) => ({
    group: truncate(key, 200),
    cases: numOrZero(stats.cases),
    value: numOrNull(stats[metricField]),
  }))
  rows.sort((x, y) => {
    if (x.value === null && y.value === null) return x.group.localeCompare(y.group)
    if (x.value === null) return 1
    if (y.value === null) return -1
    if (y.value !== x.value) return y.value - x.value
    return x.group.localeCompare(y.group)
  })
  return fitResultSize(
    { ok: true, attribute: attribute.value, metric: metric.value, groups: rows.slice(0, MAX_SEGMENT_GROUPS) },
    18_000,
  )
}

const MAX_PYTHON_CODE_CHARS = 32_000

function spawnPython(python, runner, workspace, script, timeoutMs) {
  return new Promise((resolve) => {
    let child = null
    let stdout = ""
    let stderr = ""
    let timedOut = false
    let settled = false
    let timer = null
    const finish = (exitCode) => {
      if (settled) return
      settled = true
      if (timer) clearTimeout(timer)
      resolve({ exitCode, stdout, stderr, timedOut })
    }
    try {
      child = spawn(python, ["-I", runner, workspace, script], {
        cwd: workspace,
        env: {
          PATH: process.env.PATH || "",
          HOME: workspace,
          LANG: "C.UTF-8",
          PYTHONNOUSERSITE: "1",
          PYTHONDONTWRITEBYTECODE: "1",
          TMPDIR: workspace,
          TMP: workspace,
          TEMP: workspace,
          MPLCONFIGDIR: workspace,
        },
      })
    } catch (error) {
      resolve({ exitCode: null, stdout: "", stderr: String(error?.message || error), timedOut: false })
      return
    }
    timer = setTimeout(() => {
      timedOut = true
      try {
        child.kill("SIGKILL")
      } catch {
        // best effort
      }
    }, timeoutMs)
    child.stdout?.on("data", (chunk) => {
      if (stdout.length < 60_000) stdout += chunk.toString()
    })
    child.stderr?.on("data", (chunk) => {
      if (stderr.length < 30_000) stderr += chunk.toString()
    })
    child.on("error", () => finish(null))
    child.on("close", (code) => finish(code))
  })
}

async function handleRunPython(input, data) {
  const unknown = unknownKeysError(input, ["code", "timeoutSec"])
  if (unknown) return { ok: false, error: unknown }
  const code = typeof input.code === "string" ? input.code : ""
  if (!code.trim()) return { ok: false, error: "code is required." }
  if (code.length > MAX_PYTHON_CODE_CHARS) return { ok: false, error: "code is too long." }
  if (pythonCodeViolation(code)) {
    return {
      ok: false,
      error:
        "run_python is for calculations on the supplied context only: code may not use the network, subprocesses, secrets, or paths outside the workspace.",
    }
  }
  const timeoutSec = Number.isFinite(Number(input.timeoutSec)) && input.timeoutSec !== undefined && input.timeoutSec !== null
    ? Math.min(60, Math.max(1, Math.trunc(Number(input.timeoutSec)) || 20))
    : 20
  const python = pythonUsePython()
  if (!python) {
    return { ok: false, error: "python-use/.venv is missing. Run `uv sync --project python-use` first." }
  }
  const runner = join(PYTHON_USE_DIR, "sandbox_runner.py")
  if (!existsSync(runner)) {
    return { ok: false, error: "python-use/sandbox_runner.py is missing; run_python cannot start without its audit sandbox." }
  }
  let workspace = null
  try {
    workspace = mkdtempSync(join(tmpdir(), "pm-python-"))
    writeFileSync(join(workspace, "context.json"), JSON.stringify(data), "utf8")
    const script = join(workspace, "script.py")
    writeFileSync(script, code, "utf8")
    const result = await spawnPython(python, runner, workspace, script, timeoutSec * 1000)
    const cap = (text, max) => (text.length > max ? `${text.slice(0, max)}…[truncated]` : text)
    if (result.timedOut) {
      return {
        ok: false,
        error: `run_python timed out after ${timeoutSec}s.`,
        exitCode: result.exitCode,
        timed_out: true,
        stdout: cap(result.stdout, 20_000),
        stderr: cap(result.stderr, 10_000),
      }
    }
    return {
      ok: result.exitCode === 0,
      exitCode: result.exitCode,
      stdout: cap(result.stdout, 20_000),
      stderr: cap(result.stderr, 10_000),
      ...(result.exitCode === 0 ? {} : { error: `Python exited with code ${result.exitCode}.` }),
    }
  } catch {
    return { ok: false, error: "run_python failed to start." }
  } finally {
    if (workspace) {
      try {
        rmSync(workspace, { recursive: true, force: true })
      } catch {
        // best effort
      }
    }
  }
}

function handleSubmitPlan(input, bound) {
  const unknown = unknownKeysError(input, ["plan"])
  if (unknown) return { ok: false, error: unknown }
  const plan = input.plan
  if (plan === undefined || plan === null) return { ok: false, error: "plan is required." }
  if (!isPlainObject(plan)) return { ok: false, error: "plan must be an object." }
  if (bound.submittedPlan !== null && bound.submittedPlan !== undefined) {
    return { ok: false, error: "Plan already submitted." }
  }
  const cloned = deepCloneJson(plan)
  if (!isPlainObject(cloned)) return { ok: false, error: "plan must be an object." }
  bound.submittedPlan = cloned
  return { ok: true, submitted: true }
}

function runHandler(name, input, bound, data) {
  switch (name) {
    case "list_facts":
      return handleListFacts(input, data)
    case "get_fact":
      return handleGetFact(input, data)
    case "get_edge_stats":
      return handleGetEdgeStats(input, data)
    case "get_variant":
      return handleGetVariant(input, data)
    case "compare_variants":
      return handleCompareVariants(input, data)
    case "get_case_summary":
      return handleGetCaseSummary(input, data)
    case "segment":
      return handleSegment(input, data)
    case "submit_plan":
      return handleSubmitPlan(input, bound)
    default:
      return { ok: false, error: "Unknown tool." }
  }
}

/* ------------------------------------------------------------------ */
/* Trace details                                                       */
/* ------------------------------------------------------------------ */

function successDetail(name, result, input) {
  const safe = isPlainObject(input) ? input : {}
  try {
    switch (name) {
      case "list_facts": {
        if (result?.truncated && !Array.isArray(result.facts)) return "Result truncated"
        const total = numOrZero(result.total)
        const shown = Array.isArray(result.facts) ? result.facts.length : 0
        return total > shown ? `Returned ${shown} of ${total} facts` : `Returned ${shown} fact${shown === 1 ? "" : "s"}`
      }
      case "get_fact":
        return `Read fact ${String(safe.id ?? "").trim()}`
      case "get_edge_stats":
        return `Edge ${String(safe.source ?? "").trim()} → ${String(safe.target ?? "").trim()}`
      case "get_variant":
        return `Variant ${String(result?.variant?.variant_id ?? result?.variant?.id ?? safe.variant_id ?? "").trim()}`
      case "compare_variants":
        return `${String(result?.comparison?.a?.id ?? safe.a ?? "").trim()} vs ${String(result?.comparison?.b?.id ?? safe.b ?? "").trim()}`
      case "get_case_summary":
        return `Case ${String(safe.case_alias ?? "").trim()}`
      case "segment":
        return `${String(safe.attribute ?? "").trim()} · ${String(safe.metric ?? "").trim()} · ${Array.isArray(result?.groups) ? result.groups.length : 0} groups`
      case "run_python":
        return result?.timed_out
          ? "Python timed out"
          : result?.exitCode === 0
            ? "Python finished"
            : `Python exited ${result?.exitCode ?? "with an error"}`
      case "submit_plan":
        return "Plan submitted"
      default:
        return "Completed"
    }
  } catch {
    return "Completed"
  }
}

/* ------------------------------------------------------------------ */
/* Toolkit                                                             */
/* ------------------------------------------------------------------ */

const TOOL_SCHEMAS = {
  list_facts: {
    type: "object",
    properties: {
      type: { type: "string", description: "Optional exact fact type to filter by." },
    },
    additionalProperties: false,
  },
  get_fact: {
    type: "object",
    properties: {
      id: { type: "string", description: "Fact id from list_facts." },
    },
    required: ["id"],
    additionalProperties: false,
  },
  get_edge_stats: {
    type: "object",
    properties: {
      source: { type: "string", description: "Source activity name." },
      target: { type: "string", description: "Target activity name." },
    },
    required: ["source", "target"],
    additionalProperties: false,
  },
  get_variant: {
    type: "object",
    properties: {
      variant_id: { type: "string", description: "Variant id (for example \"v0\") or variant index." },
    },
    required: ["variant_id"],
    additionalProperties: false,
  },
  compare_variants: {
    type: "object",
    properties: {
      a: { type: "string", description: "First variant id." },
      b: { type: "string", description: "Second variant id." },
    },
    required: ["a", "b"],
    additionalProperties: false,
  },
  get_case_summary: {
    type: "object",
    properties: {
      case_alias: { type: "string", description: "Case alias in the format case_000 to case_999999." },
    },
    required: ["case_alias"],
    additionalProperties: false,
  },
  segment: {
    type: "object",
    properties: {
      attribute: { type: "string", description: "Case attribute to segment by." },
      metric: { type: "string", enum: ["duration", "rework", "variant_mix"], description: "Metric to compare groups by." },
    },
    required: ["attribute", "metric"],
    additionalProperties: false,
  },
  run_python: {
    type: "object",
    properties: {
      code: { type: "string", description: "Python source to execute. Load the bound context with json.load(open('context.json')) and print results to stdout." },
      timeoutSec: { type: "number", description: "Timeout in seconds, 1-60 (default 20)." },
    },
    required: ["code"],
    additionalProperties: false,
  },
  submit_plan: {
    type: "object",
    properties: {
      plan: { type: "object", description: "Structured plan object to submit." },
    },
    required: ["plan"],
    additionalProperties: false,
  },
}

function resolveGetter(bridgeOrGetter) {
  if (typeof bridgeOrGetter === "function") return bridgeOrGetter
  if (bridgeOrGetter && typeof bridgeOrGetter.getContext === "function") {
    return (sessionID) => bridgeOrGetter.getContext(sessionID)
  }
  return () => null
}

/**
 * Build the 8 registered tools plus a direct `executeTool(name, input, sessionID)` entry point.
 * `bridgeOrGetter` is either `(sessionID) => boundContext | null` or `{ getContext(sessionID) }`.
 */
export function createToolkit(bridgeOrGetter = null) {
  const getContext = resolveGetter(bridgeOrGetter)

  function safeGetContext(sessionID) {
    if (sessionID === undefined || sessionID === null) return null
    try {
      const bound = getContext(String(sessionID))
      return isPlainObject(bound) ? bound : null
    } catch {
      return null
    }
  }

  function recordTrace(bound, entry) {
    if (!Array.isArray(bound.trace)) bound.trace = []
    bound.trace.push({
      tool: String(entry.tool),
      label: truncate(entry.label, MAX_DETAIL_CHARS),
      status: entry.status === "completed" ? "completed" : "error",
      detail: truncate(entry.detail, MAX_DETAIL_CHARS),
    })
  }

  async function executeTool(name, rawInput, sessionID) {
    const toolName = typeof name === "string" ? name : ""
    if (!Object.prototype.hasOwnProperty.call(TOOL_SCHEMAS, toolName)) {
      return { ok: false, error: "Unknown tool." }
    }
    const bound = safeGetContext(sessionID)
    if (!bound) return { ok: false, error: NO_CONTEXT_ERROR }

    const candidate = rawInput === undefined || rawInput === null ? {} : rawInput
    const inputIsObject = isPlainObject(candidate)
    const input = inputIsObject ? candidate : {}
    const label = labelFor(toolName, input)

    const maxSteps = Number.isFinite(bound.maxSteps) ? Math.max(1, Math.trunc(bound.maxSteps)) : 8
    const calls = Number.isFinite(bound.toolCalls) ? bound.toolCalls : 0
    if (calls >= maxSteps) {
      bound.limitReached = true
      recordTrace(bound, { tool: toolName, label, status: "error", detail: "Step limit reached" })
      bound.step = "Thinking…"
      return { ok: false, error: "Step limit reached." }
    }

    bound.toolCalls = calls + 1
    bound.step = label
    let result
    // run_python gets a live "running" trace entry (with its input) that is
    // completed in place with the capped result, so the chat UI can show the
    // call while it runs. Other tools keep the exact {tool,label,status,detail}
    // trace shape recorded below.
    let pythonTraceEntry = null
    try {
      if (!inputIsObject) {
        result = { ok: false, error: "Invalid tool input." }
      } else {
        const data = isPlainObject(bound.toolContext) ? bound.toolContext : null
        if (!data) {
          result = { ok: false, error: NO_CONTEXT_ERROR }
        } else if (toolName === "run_python") {
          if (!Array.isArray(bound.trace)) bound.trace = []
          pythonTraceEntry = {
            tool: toolName,
            label: truncate(label, MAX_DETAIL_CHARS),
            status: "running",
            detail: "Running…",
            input: sanitizeDeep(
              { code: truncate(typeof input.code === "string" ? input.code : "", 4000), timeoutSec: input.timeoutSec ?? null },
              { maxString: 4000, maxArray: 20, maxDepth: 4, maxKeys: 20 },
            ),
          }
          bound.trace.push(pythonTraceEntry)
          result = await handleRunPython(input, data)
        } else {
          result = runHandler(toolName, input, bound, data)
        }
      }
    } catch {
      result = { ok: false, error: "Tool execution failed." }
    }
    if (!isPlainObject(result)) result = { ok: false, error: "Tool execution failed." }
    result = fitResultSize(result, MAX_TOOL_OUTPUT_CHARS)
    const ok = result.ok === true
    const detail = ok ? successDetail(toolName, result, input) : typeof result.error === "string" && result.error ? result.error : "Tool call failed."
    if (pythonTraceEntry) {
      pythonTraceEntry.status = ok ? "completed" : "error"
      pythonTraceEntry.detail = truncate(detail, MAX_DETAIL_CHARS)
      pythonTraceEntry.result = sanitizeDeep(result, { maxString: 4000, maxArray: 50, maxDepth: 6, maxKeys: 50 })
    } else {
      recordTrace(bound, { tool: toolName, label, status: ok ? "completed" : "error", detail })
    }
    bound.step = "Thinking…"
    return result
  }

  const tools = TOOL_NAMES.map((name) => ({
    name,
    description: TOOL_DESCRIPTIONS[name],
    input: TOOL_SCHEMAS[name],
    options: { codemode: false },
    execute: async (input, context) => {
      let result
      try {
        result = await executeTool(name, input, context?.sessionID)
      } catch {
        result = { ok: false, error: "Tool execution failed." }
      }
      let content
      try {
        content = JSON.stringify(result)
      } catch {
        content = JSON.stringify({ ok: false, error: "Result could not be serialized." })
      }
      if (typeof content !== "string") content = JSON.stringify({ ok: false, error: "Result could not be serialized." })
      if (content.length > MAX_TOOL_OUTPUT_CHARS) content = truncatedPreviewJson(content, MAX_TOOL_OUTPUT_CHARS)
      return { content }
    },
  }))

  return { tools, executeTool }
}
