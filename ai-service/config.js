import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs"
import { randomBytes } from "node:crypto"
import { dirname, join, resolve } from "node:path"

export const ROOT = resolve(import.meta.dir, "..")

const parsePort = (value, fallback) => {
  const n = Number(value)
  return Number.isInteger(n) && n >= 1 && n <= 65535 ? n : fallback
}

export const HOST = "127.0.0.1"

const dirs = {
  runtime: join(ROOT, "data", "ai"),
  opencodeConfig: join(ROOT, "data", "ai", "opencode-config"),
  sandbox: join(ROOT, "data", "ai", "sandbox"),
}

for (const dir of Object.values(dirs)) mkdirSync(dir, { recursive: true })

const opencodeDb = process.env.AI_OPENCODE_DB ? resolve(process.env.AI_OPENCODE_DB) : join(dirs.runtime, "opencode.db")
mkdirSync(dirname(opencodeDb), { recursive: true })

/** The embedded host's session working directory must stay empty between runs. Startup-only cleanup. */
function prepareSandbox(sandboxDir) {
  mkdirSync(sandboxDir, { recursive: true })
  let entries = []
  try {
    entries = readdirSync(sandboxDir)
  } catch {
    entries = []
  }
  for (const entry of entries) {
    try {
      rmSync(join(sandboxDir, entry), { recursive: true, force: true })
    } catch {
      // Best-effort startup cleanup only; never fail boot because a stale file is locked.
    }
  }
}

prepareSandbox(dirs.sandbox)

const tokenFile = process.env.AI_TOKEN_FILE ? resolve(process.env.AI_TOKEN_FILE) : join(dirs.runtime, "token")

/**
 * Resolve the shared sidecar token. Priority: AI_SIDECAR_TOKEN env, existing token file,
 * freshly generated 256-bit token written atomically with owner-only mode. Never logged.
 */
function resolveSidecarToken(file) {
  const fromEnv = typeof process.env.AI_SIDECAR_TOKEN === "string" ? process.env.AI_SIDECAR_TOKEN.trim() : ""
  if (fromEnv) return fromEnv

  const readExisting = () => {
    try {
      return readFileSync(file, "utf8").trim()
    } catch (error) {
      if (error?.code === "ENOENT") return ""
      throw error
    }
  }

  const existing = readExisting()
  if (existing) return existing

  mkdirSync(dirname(file), { recursive: true })
  const generated = randomBytes(32).toString("hex")
  try {
    writeFileSync(file, generated, { encoding: "utf8", mode: 0o600, flag: "wx" })
    return generated
  } catch (error) {
    if (error?.code !== "EEXIST") throw error
    const raced = readExisting()
    if (raced) return raced
    // The file exists but is empty: replace it with a fresh token.
    writeFileSync(file, generated, { encoding: "utf8", mode: 0o600 })
    return generated
  }
}

const sidecarToken = resolveSidecarToken(tokenFile)

export const config = {
  root: ROOT,
  host: HOST,
  port: parsePort(process.env.AI_SIDECAR_PORT || 8091, 8091),
  runtimeDir: dirs.runtime,
  opencodeDb,
  opencodeConfigDir: dirs.opencodeConfig,
  sandboxDir: dirs.sandbox,
  tokenFile,
  sidecarToken,
}

/** Must run before importing @opencode/sdk / @opencode/plugin. */
export const prepareOpencodeEnvironment = () => {
  // A clean app-owned config home prevents the operator's global MCP servers/plugins from
  // loading into embedded application sessions. XDG_DATA_HOME is intentionally left alone so
  // existing OpenCode provider credentials are still discovered from the normal data location.
  process.env.XDG_CONFIG_HOME = config.opencodeConfigDir
  process.env.OPENCODE_DISABLE_TELEMETRY = "true"
}
