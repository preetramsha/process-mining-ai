import { useEffect, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { AlertTriangle, RefreshCw, Upload, X } from 'lucide-react'
import { importUpload, previewUpload, suggestAiFixes, validateUpload } from '../api'
import FixSuggestionsPanel from './FixSuggestions'

const STEPS = ['Upload', 'Preview', 'Mapping', 'Review and import']

const REQUIRED = [
  { role: 'case_id', label: 'Case ID' },
  { role: 'activity', label: 'Activity' },
  { role: 'timestamp', label: 'Timestamp' },
]
const OPTIONAL = [
  { role: 'resource', label: 'Resource' },
  { role: 'cost', label: 'Cost' },
  { role: 'department', label: 'Department' },
  { role: 'start_timestamp', label: 'Start timestamp' },
  { role: 'end_timestamp', label: 'End timestamp' },
  { role: 'lifecycle', label: 'Lifecycle' },
]

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

const REASON_LABELS = {
  missing_activity: 'Missing activity',
  missing_case_id: 'Missing Case ID',
  invalid_timestamp: 'Invalid timestamp',
}

const ROLE_LABELS = Object.fromEntries(
  [...REQUIRED, ...OPTIONAL].map(({ role, label }) => [role, label]),
)
const REQUIRED_ROLES = new Set(REQUIRED.map(({ role }) => role))

const SUGGESTION_TYPES_BY_STEP = {
  1: new Set(['delimiter']),
  2: new Set(['role', 'exclude_column']),
  3: new Set(['fill_activity', 'exclude_row', 'merge_activities']),
}

function orderedMapping(map) {
  const out = {}
  for (const { role } of [...REQUIRED, ...OPTIONAL]) {
    if (map?.[role]) out[role] = map[role]
  }
  return out
}

function rowFixListOf(fixes) {
  return Object.entries(fixes ?? {})
    .map(([rowIndex, activity]) => ({ row_index: Number(rowIndex), activity }))
    .sort((a, b) => a.row_index - b.row_index)
}

function computeExcludedColumns(columns, mapping, customAction) {
  const mapped = new Set(Object.values(mapping ?? {}).filter(Boolean))
  return (columns ?? [])
    .filter((c) => !mapped.has(c.name) && customAction?.[c.name] === 'exclude')
    .map((c) => c.name)
}

function sortedAliases(aliases) {
  return Object.fromEntries(
    Object.entries(aliases ?? {}).sort(([a], [b]) => a.localeCompare(b)),
  )
}

function cleanAliasMap(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  const out = {}
  for (const [from, to] of Object.entries(value)) {
    if (
      typeof from === 'string' &&
      from.trim() !== '' &&
      typeof to === 'string' &&
      to.trim() !== '' &&
      from !== to
    ) {
      out[from] = to
    }
  }
  return out
}

function suggestionActivity(suggestion) {
  return typeof suggestion?.activity === 'string' ? suggestion.activity.trim() : ''
}

function suggestionId(suggestion) {
  return (
    suggestion?.id ??
    `${suggestion?.type ?? 'suggestion'}:${suggestion?.column ?? ''}:${
      suggestion?.row_index ?? ''
    }:${suggestion?.role ?? suggestion?.delimiter ?? suggestion?.to ?? ''}`
  )
}

function buildSuggestPayload(
  activeStep,
  {
    preview,
    mapping,
    customAction,
    delimiterChoice,
    excludedRows,
    rowFixes,
    excludeAllInvalid,
    activityAliases,
  },
) {
  if (!preview?.upload_id) return null
  const columns = preview.columns ?? []
  const base = {
    upload_id: preview.upload_id,
    mapping: {},
    excluded_columns: [],
    excluded_rows: [],
    row_fixes: [],
    exclude_all_invalid: false,
    activity_aliases: {},
  }
  if (activeStep === 1) {
    const effective =
      preview.delimiter || (delimiterChoice && delimiterChoice !== 'auto' ? delimiterChoice : '')
    return effective ? { ...base, current_delimiter: effective } : base
  }
  const cleanMap = orderedMapping(mapping)
  const excluded = computeExcludedColumns(columns, mapping, customAction)
  if (activeStep === 2) {
    return { ...base, mapping: cleanMap, excluded_columns: excluded }
  }
  return {
    ...base,
    mapping: cleanMap,
    excluded_columns: excluded,
    excluded_rows: [...new Set(excludedRows)].sort((a, b) => a - b),
    row_fixes: rowFixListOf(rowFixes),
    exclude_all_invalid: Boolean(excludeAllInvalid),
    activity_aliases: sortedAliases(activityAliases),
  }
}

function suggestionRequestKey(activeStep, uploadId, payload) {
  return `${activeStep}:${uploadId}:${JSON.stringify(payload)}`
}

function cacheSuggestion(cache, key, data) {
  cache.delete(key)
  cache.set(key, data)
  while (cache.size > 60) cache.delete(cache.keys().next().value)
}

// One unresolved invalid source row, with its original values and the
// actions the user can take: supply the Activity themselves (only when
// that is the row's only problem) or explicitly exclude the row. No
// value is ever invented or assumed here.
function InvalidRowCard({ row, onFix, onExclude, busy }) {
  const [draft, setDraft] = useState('')
  const canFix = row.fixable_activity && draft.trim() !== ''
  return (
    <div className="rounded-card border border-error bg-paper px-4 py-3">
      <p className="text-sm text-ink">
        <span className="font-bold">Source row {row.source_row}</span>{' '}
        <span className="text-muted">(file row {row.file_row})</span> · Case ID{' '}
        <span className="font-bold">{row.case_id || <span className="text-error">missing</span>}</span>
        {row.reasons?.map((r) => (
          <span
            key={r}
            className="ml-2 inline-flex rounded-pill border border-error px-2 py-0.5 text-xs font-medium text-error"
          >
            {REASON_LABELS[r] ?? r}
          </span>
        ))}
      </p>
      {row.reasons?.includes('missing_activity') && (
        <p className="mt-1.5 text-xs text-muted">
          Mapped column “{row.mapped_column}”: raw value{' '}
          <span className="font-medium text-ink-2">{JSON.stringify(row.raw_value ?? null)}</span>
          {' → parsed '}
          <span className="font-medium text-ink-2">{row.parsed_value ?? 'null'}</span>
          {row.missing_kind ? ` (${row.missing_kind})` : ''}
        </p>
      )}
      <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        {Object.entries(row.values ?? {}).map(([col, value]) => (
          <span key={col}>
            <dt className="inline font-medium text-ink-2">{col}: </dt>
            <dd className="inline">{value === '' ? <span className="text-error">missing</span> : value}</dd>
          </span>
        ))}
      </dl>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {row.fixable_activity && (
          <>
            <label className="sr-only" htmlFor={`activity-fix-${row.row_index}`}>
              Activity for source row {row.source_row}
            </label>
            <input
              id={`activity-fix-${row.row_index}`}
              type="text"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && canFix && !busy) onFix(row, draft.trim())
              }}
              placeholder="Correct activity name"
              className="h-9 w-56 rounded-card border border-rule bg-paper px-3 text-sm text-ink"
            />
            <button
              type="button"
              disabled={!canFix || busy}
              onClick={() => onFix(row, draft.trim())}
              className="inline-flex h-9 items-center rounded-card bg-accent px-3 text-sm font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Use this activity
            </button>
          </>
        )}
        <button
          type="button"
          disabled={busy}
          onClick={() => onExclude(row)}
          className="inline-flex h-9 items-center rounded-card border border-rule px-3 text-sm font-medium whitespace-nowrap text-ink hover:border-error disabled:opacity-50"
        >
          Exclude this row
        </button>
      </div>
    </div>
  )
}

function ProgressBar({ value }) {
  return (
    <div className="h-1.5 overflow-hidden rounded-pill bg-paper-3" aria-hidden>
      <div
        className="h-full w-full origin-left bg-accent transition-transform duration-150"
        style={{ transform: `scaleX(${Math.max(0, Math.min(1, value / 100))})` }}
      />
    </div>
  )
}

export default function ImportWizard({ open, initialFile, onClose, onImported }) {
  const [step, setStep] = useState(0)
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState(null)
  const [mapping, setMapping] = useState({})
  const [report, setReport] = useState(null)
  const [progress, setProgress] = useState(null)
  const [busy, setBusy] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [error, setError] = useState(null)
  const [ackWarnings, setAckWarnings] = useState(false)
  const [delimiterChoice, setDelimiterChoice] = useState('auto')
  const [customAction, setCustomAction] = useState({})
  // Row-level decisions made in the review step, keyed by 0-based
  // row_index in the uploaded file. Sent to the backend on every
  // revalidation; the stored upload itself is never modified.
  const [excludedRows, setExcludedRows] = useState([])
  const [rowFixes, setRowFixes] = useState({})
  const [excludeAllInvalid, setExcludeAllInvalid] = useState(false)
  // Accepted activity merges: { [alias]: canonicalActivity }. Applied only
  // by the backend on validation/normalization; the upload itself is untouched.
  const [activityAliases, setActivityAliases] = useState({})
  // Accepted fix suggestions (metadata for import + undo snapshots).
  const [acceptedSuggestions, setAcceptedSuggestions] = useState([])
  const [showOrdering, setShowOrdering] = useState(false)
  // Fix suggestions for the active step; cached per request payload.
  const [suggestionsState, setSuggestionsState] = useState({
    key: null,
    step: null,
    status: 'idle',
    data: null,
    error: null,
  })
  const [dismissedByKey, setDismissedByKey] = useState({})
  const suggestionCache = useRef(new Map())
  const suggestionSeq = useRef(0)
  const currentSuggestKey = useRef(null)
  const startedFor = useRef(null)

  async function startPreview(selected, { delimiter, acceptedRecord = null } = {}) {
    if (!selected) return
    setError(null)
    setReport(null)
    setAckWarnings(false)
    setCustomAction({})
    setExcludedRows([])
    setRowFixes({})
    setExcludeAllInvalid(false)
    setActivityAliases({})
    setShowOrdering(false)
    setAcceptedSuggestions(acceptedRecord ? [acceptedRecord] : [])
    setDismissedByKey({})
    suggestionSeq.current += 1
    currentSuggestKey.current = null
    setSuggestionsState({ key: null, step: null, status: 'idle', data: null, error: null })
    setFile(selected)
    setBusy(true)
    setProgress(0)
    try {
      const data = await previewUpload(selected, {
        onProgress: (p) => setProgress(p),
        delimiter: delimiter ?? delimiterChoice,
      })
      setPreview(data)
      setDelimiterChoice(delimiter ?? 'auto')
      // Preselect only high-confidence detections. Uncertain matches stay
      // unassigned and are offered as suggestions on the mapping step.
      const detectedByRole = {}
      for (const col of data.columns ?? []) {
        if (col.suggested_role) detectedByRole[col.suggested_role] = col
      }
      const initial = {}
      for (const { role } of [...REQUIRED, ...OPTIONAL]) {
        const det = detectedByRole[role]
        initial[role] = det && det.confidence >= 0.8 ? det.name : ''
      }
      setMapping(initial)
      setStep(1)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
      setProgress(null)
    }
  }

  // Opened with a dropped/selected file from the main page: start at once.
  useEffect(() => {
    if (!open) return
    if (initialFile) {
      const key = `${initialFile.name}-${initialFile.size}-${initialFile.lastModified}`
      if (startedFor.current !== key) {
        startedFor.current = key
        startPreview(initialFile)
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialFile])

  // Reset when closed so each launch starts on the upload step.
  useEffect(() => {
    if (!open) {
      setStep(0)
      setFile(null)
      setPreview(null)
      setMapping({})
      setReport(null)
      setError(null)
      setProgress(null)
      setCustomAction({})
      setExcludedRows([])
      setRowFixes({})
      setExcludeAllInvalid(false)
      setActivityAliases({})
      setAcceptedSuggestions([])
      setShowOrdering(false)
      setAckWarnings(false)
      setDelimiterChoice('auto')
      setSuggestionsState({ key: null, step: null, status: 'idle', data: null, error: null })
      setDismissedByKey({})
      setSuggestTick(0)
      suggestionCache.current.clear()
      suggestionSeq.current += 1
      currentSuggestKey.current = null
      startedFor.current = null
    }
  }, [open])

  const hasReport = Boolean(report)

  // Fetch fix suggestions for the active step. Requests are cached by their
  // full state payload so stepping back and forth does not re-query the
  // model; a sequence token discards stale responses after state changes.
  useEffect(() => {
    if (!open || !preview || busy) return undefined
    if (![1, 2, 3].includes(step)) return undefined
    if (step === 3 && !report) return undefined
    const payload = buildSuggestPayload(step, {
      preview,
      mapping,
      customAction,
      delimiterChoice,
      excludedRows,
      rowFixes,
      excludeAllInvalid,
      activityAliases,
    })
    if (!payload) return undefined
    const key = suggestionRequestKey(step, preview.upload_id, payload)
    currentSuggestKey.current = key
    const cached = suggestionCache.current.get(key)
    if (cached) {
      suggestionSeq.current += 1
      setSuggestionsState((prev) =>
        prev.key === key && prev.status === 'ready' && prev.data === cached
          ? prev
          : { key, step, status: 'ready', data: cached, error: null },
      )
      return undefined
    }
    const seq = ++suggestionSeq.current
    setSuggestionsState({ key, step, status: 'loading', data: null, error: null })
    let cancelled = false
    const timer = setTimeout(async () => {
      try {
        // Automatic step-entry fetch: rule-based unless auto-generate is on.
        const data = await suggestAiFixes({ ...payload, auto: true })
        cacheSuggestion(suggestionCache.current, key, data)
        if (cancelled || suggestionSeq.current !== seq) return
        setSuggestionsState({ key, step, status: 'ready', data, error: null })
      } catch (e) {
        if (cancelled || suggestionSeq.current !== seq) return
        setSuggestionsState({
          key,
          step,
          status: 'error',
          data: null,
          error: e?.message || 'Suggestions request failed',
        })
      }
    }, 200)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    open,
    busy,
    step,
    preview,
    delimiterChoice,
    mapping,
    customAction,
    excludedRows,
    rowFixes,
    excludeAllInvalid,
    activityAliases,
    hasReport,
  ])

  if (!open) return null

  const requiredFilled = REQUIRED.every(({ role }) => mapping[role])
  const columns = preview?.columns ?? []
  const mappedValues = new Set(Object.values(mapping).filter(Boolean))
  const customCols = columns.filter((c) => !mappedValues.has(c.name))
  const excludedCols = customCols.filter((c) => customAction[c.name] === 'exclude')
  const preservedCols = customCols.filter((c) => customAction[c.name] !== 'exclude')
  const excludedNames = excludedCols.map((c) => c.name)
  const unresolvedInvalid = report?.stats?.invalid_events ?? report?.invalid_rows_total ?? 0

  function excludedColumns() {
    return excludedNames
  }

  function suggestionHint(role) {
    const det = columns.find((c) => c.suggested_role === role)
    if (!det) return null
    if (mapping[role] === det.name) {
      return det.confidence >= 0.8 ? (
        <span className="mt-1.5 block text-xs text-muted">High confidence match</span>
      ) : null
    }
    return (
      <span className="mt-1.5 block text-xs text-muted">
        Suggested:{' '}
        <button
          type="button"
          className="font-medium text-accent underline"
          onClick={() => setRole(role, det.name)}
        >
          {det.name} ({Math.round(det.confidence * 100)}%)
        </button>
      </span>
    )
  }
  const usedElsewhere = (role) =>
    new Set(
      Object.entries(mapping)
        .filter(([r]) => r !== role && mapping[r])
        .map(([, v]) => v),
    )

  function setRole(role, value) {
    setMapping((m) => ({ ...m, [role]: value }))
    setAcceptedSuggestions((prev) =>
      prev.filter((record) => {
        const s = record.suggestion
        if (record.type === 'role' && s.role === role && s.column !== value) return false
        if (record.type === 'exclude_column' && s.column === value) return false
        return true
      }),
    )
  }

  function setColumnAction(column, value) {
    setCustomAction((a) => ({ ...a, [column]: value }))
    setAcceptedSuggestions((prev) =>
      prev.filter(
        (record) => !(record.type === 'exclude_column' && record.suggestion.column === column),
      ),
    )
  }

  function cleanMapping() {
    return orderedMapping(mapping)
  }

  function rowFixList(fixes) {
    return rowFixListOf(fixes)
  }

  function evaluateSuggestion(s) {
    if (!s || typeof s !== 'object') return { visible: false }

    if (s.type === 'delimiter') {
      const target = s.delimiter
      const current = preview?.delimiter || (delimiterChoice !== 'auto' ? delimiterChoice : null)
      if (!target) return { visible: false }
      if (target === current || delimiterChoice === target) return { visible: false }
      return {
        visible: true,
        canApply: Boolean(file),
        reason: file ? null : 'No file is available to re-parse.',
        currentDelimiter: current,
      }
    }

    if (s.type === 'role') {
      if (!ROLE_LABELS[s.role]) return { visible: false }
      if (typeof s.column !== 'string' || !columns.some((c) => c.name === s.column)) {
        return {
          visible: true,
          canApply: false,
          reason: `Column “${s.column ?? ''}” is not present in this upload.`,
        }
      }
      if ((mapping[s.role] ?? '') === s.column) return { visible: false }
      const currentMapped = mapping[s.role] || null
      const otherRoles = Object.entries(mapping)
        .filter(([r, v]) => r !== s.role && v === s.column)
        .map(([r]) => r)
      const notes = [
        currentMapped
          ? `${ROLE_LABELS[s.role]} is currently mapped to “${currentMapped}” — accepting replaces it.`
          : `${ROLE_LABELS[s.role]} is currently not mapped.`,
      ]
      if (otherRoles.length) {
        notes.push(
          `Column “${s.column}” is currently mapped to ${otherRoles
            .map((r) => ROLE_LABELS[r] ?? r)
            .join(', ')} — accepting moves it.`,
        )
      }
      return { visible: true, canApply: true, reason: null, note: notes.join(' ') }
    }

    if (s.type === 'exclude_column') {
      const col = s.column
      if (typeof col !== 'string' || !columns.some((c) => c.name === col)) {
        return {
          visible: true,
          canApply: false,
          reason: `Column “${col ?? ''}” is not present in this upload.`,
        }
      }
      if (excludedNames.includes(col)) return { visible: false }
      const mappedRoles = Object.entries(mapping)
        .filter(([, v]) => v === col)
        .map(([r]) => r)
      const requiredRole = mappedRoles.find((r) => REQUIRED_ROLES.has(r))
      if (requiredRole) {
        return {
          visible: true,
          canApply: false,
          reason: `Column “${col}” is mapped to required field ${ROLE_LABELS[requiredRole]}. Unmap it before excluding.`,
          note: null,
        }
      }
      return {
        visible: true,
        canApply: true,
        reason: null,
        note: mappedRoles.length
          ? `Currently mapped to ${mappedRoles
              .map((r) => ROLE_LABELS[r] ?? r)
              .join(', ')} — accepting unmaps it and excludes the column.`
          : 'Currently kept as a custom attribute — accepting excludes it from import.',
      }
    }

    if (s.type === 'fill_activity') {
      const rowIndex = s.row_index
      const activity = suggestionActivity(s)
      if (!activity) return { visible: false }
      if (Object.prototype.hasOwnProperty.call(rowFixes, rowIndex)) return { visible: false }
      if (excludedRows.includes(rowIndex) || excludeAllInvalid) return { visible: false }
      const row = (report?.invalid_rows ?? []).find((r) => r.row_index === rowIndex)
      if (!row || !row.fixable_activity) return { visible: false }
      return { visible: true, canApply: true, reason: null, note: null }
    }

    if (s.type === 'exclude_row') {
      const rowIndex = s.row_index
      if (excludedRows.includes(rowIndex) || excludeAllInvalid) return { visible: false }
      const row = (report?.invalid_rows ?? []).find((r) => r.row_index === rowIndex)
      if (!row) return { visible: false }
      return { visible: true, canApply: true, reason: null, note: null }
    }

    if (s.type === 'merge_activities') {
      const aliases = cleanAliasMap(s.aliases)
      const entries = Object.entries(aliases)
      if (!entries.length) return { visible: false }
      if (entries.every(([from, to]) => activityAliases[from] === to)) return { visible: false }
      const conflict = entries.find(
        ([from, to]) =>
          Object.prototype.hasOwnProperty.call(activityAliases, from) &&
          activityAliases[from] !== to,
      )
      if (conflict) {
        const [from, to] = conflict
        return {
          visible: true,
          canApply: false,
          reason: `Alias “${from}” is already merged into “${activityAliases[from]}”, not “${to}”. Undo that merge first.`,
          note: null,
        }
      }
      return { visible: true, canApply: true, reason: null, note: null }
    }

    return { visible: false }
  }

  function isAcceptedStillApplied(record) {
    const s = record?.suggestion
    if (!s) return false
    if (s.type === 'delimiter') {
      return (
        delimiterChoice === s.delimiter &&
        (!preview?.delimiter || preview.delimiter === s.delimiter)
      )
    }
    if (s.type === 'role') return (mapping[s.role] ?? '') === s.column
    if (s.type === 'exclude_column') {
      return (
        customAction?.[s.column] === 'exclude' && !Object.values(mapping).includes(s.column)
      )
    }
    if (s.type === 'fill_activity') {
      const appliedActivity = record.applied?.activity ?? suggestionActivity(s)
      return (
        Object.prototype.hasOwnProperty.call(rowFixes, s.row_index) &&
        rowFixes[s.row_index] === appliedActivity
      )
    }
    if (s.type === 'exclude_row') return excludedRows.includes(s.row_index)
    if (s.type === 'merge_activities') {
      const entries = Object.entries(cleanAliasMap(s.aliases))
      return (
        entries.length > 0 && entries.every(([from, to]) => activityAliases[from] === to)
      )
    }
    return false
  }

  const activeAcceptedSuggestions = acceptedSuggestions.filter((record) =>
    isAcceptedStillApplied(record),
  )
  const activeMergeRecords = activeAcceptedSuggestions.filter(
    (record) => record.type === 'merge_activities',
  )
  const liveSuggestPayload =
    preview && [1, 2, 3].includes(step) && (step !== 3 || report)
      ? buildSuggestPayload(step, {
          preview,
          mapping,
          customAction,
          delimiterChoice,
          excludedRows,
          rowFixes,
          excludeAllInvalid,
          activityAliases,
        })
      : null
  const liveSuggestKey =
    liveSuggestPayload && preview
      ? suggestionRequestKey(step, preview.upload_id, liveSuggestPayload)
      : null
  if (liveSuggestKey) currentSuggestKey.current = liveSuggestKey
  const suggestCurrent = Boolean(liveSuggestKey) && suggestionsState.key === liveSuggestKey
  const suggestLoading =
    Boolean(liveSuggestKey) && (!suggestCurrent || suggestionsState.status === 'loading')
  const suggestError =
    suggestCurrent && suggestionsState.status === 'error' ? suggestionsState.error : null
  const suggestMeta =
    suggestCurrent && suggestionsState.status === 'ready'
      ? suggestionsState.data?.meta ?? null
      : null
  const suggestForRender =
    suggestCurrent && suggestionsState.status === 'ready' ? suggestionsState.data : null
  const suggestRaw =
    suggestForRender && Array.isArray(suggestForRender.suggestions)
      ? suggestForRender.suggestions
      : []
  const stepTypeSet = SUGGESTION_TYPES_BY_STEP[step] ?? null
  const dismissedForLive = liveSuggestKey ? dismissedByKey[liveSuggestKey] ?? {} : {}
  const suggestionItems = []
  if (stepTypeSet) {
    for (const s of suggestRaw) {
      if (!s || !stepTypeSet.has(s.type)) continue
      if (dismissedForLive[suggestionId(s)]) continue
      const evaluation = evaluateSuggestion(s)
      if (!evaluation.visible) continue
      suggestionItems.push({
        suggestion: s,
        canApply: Boolean(evaluation.canApply),
        reason: evaluation.reason ?? null,
        note: evaluation.note ?? null,
        currentDelimiter: evaluation.currentDelimiter,
      })
    }
  }
  const acceptedItems = activeAcceptedSuggestions
    .filter((record) => record.step === step && stepTypeSet?.has(record.suggestion?.type))
    .map((record) => ({
      suggestion: record.suggestion,
      record,
      canApply: true,
      reason: null,
      note: null,
    }))
  const reviewCoverage =
    step === 3 && report
      ? {
          reviewed: suggestMeta?.reviewed_invalid_rows ?? report.invalid_rows?.length ?? 0,
          total:
            suggestMeta?.invalid_rows_total ??
            report.invalid_rows_total ??
            report.stats?.invalid_events ??
            0,
          truncated:
            suggestMeta?.invalid_rows_truncated ?? Boolean(report.invalid_rows_truncated),
        }
      : null

  function captureMeta() {
    return suggestForRender?.meta ? { ...suggestForRender.meta } : null
  }

  function makeAcceptedRecord(suggestion, meta, applied = {}) {
    return {
      id: suggestion.id,
      step,
      type: suggestion.type,
      suggestion,
      meta,
      applied,
    }
  }

  // Revalidate against the stored upload only (no re-upload): the
  // backend reuses its cached parse, so a single row change is cheap
  // even on ~250k-row files.
  async function refreshValidation(next = {}) {
    if (!preview) return null
    const exRows = next.excludedRows ?? excludedRows
    const fixes = next.rowFixes ?? rowFixes
    const bulk = next.excludeAllInvalid ?? excludeAllInvalid
    const aliases = next.activityAliases ?? activityAliases
    const exCols = next.excludedColumns ?? excludedNames
    const nextMapping = next.mapping ?? mapping
    setBusy(true)
    setError(null)
    try {
      const data = await validateUpload(preview.upload_id, orderedMapping(nextMapping), {
        excludedColumns: exCols,
        excludedRows: exRows,
        rowFixes: rowFixListOf(fixes),
        excludeAllInvalid: bulk,
        activityAliases: aliases,
      })
      setAckWarnings(false)
      setReport(data)
      return data
    } catch (e) {
      setError(e.message)
      return null
    } finally {
      setBusy(false)
    }
  }

  async function applyActivityFix(row, activity) {
    const nextFixes = { ...rowFixes, [row.row_index]: activity }
    setRowFixes(nextFixes)
    await refreshValidation({ rowFixes: nextFixes })
  }

  async function undoActivityFix(rowIndex) {
    const nextFixes = { ...rowFixes }
    delete nextFixes[rowIndex]
    setRowFixes(nextFixes)
    setAcceptedSuggestions((prev) =>
      prev.filter(
        (record) =>
          !(record.type === 'fill_activity' && record.suggestion?.row_index === rowIndex),
      ),
    )
    await refreshValidation({ rowFixes: nextFixes })
  }

  async function excludeRow(row) {
    const nextRows = [...new Set([...excludedRows, row.row_index])]
    setExcludedRows(nextRows)
    await refreshValidation({ excludedRows: nextRows })
  }

  async function undoExclusion(rowIndex) {
    const nextRows = excludedRows.filter((i) => i !== rowIndex)
    setExcludedRows(nextRows)
    setAcceptedSuggestions((prev) =>
      prev.filter(
        (record) =>
          !(record.type === 'exclude_row' && record.suggestion?.row_index === rowIndex),
      ),
    )
    await refreshValidation({ excludedRows: nextRows })
  }

  async function setExcludeAll(value) {
    setExcludeAllInvalid(value)
    await refreshValidation({ excludeAllInvalid: value })
  }

  // ---- Applying / undoing accepted fix suggestions -------------------------

  function applyRoleSuggestions(suggestions) {
    if (!suggestions?.length) return
    const meta = captureMeta()
    const working = { ...mapping }
    const records = []
    for (const s of suggestions) {
      const { role, column } = s
      if (!ROLE_LABELS[role]) continue
      if (typeof column !== 'string' || !columns.some((c) => c.name === column)) continue
      if (working[role] === column) continue
      const previousMapping = { [role]: working[role] ?? '' }
      for (const [r, v] of Object.entries(working)) {
        if (r !== role && v === column) {
          previousMapping[r] = v
          working[r] = ''
        }
      }
      working[role] = column
      records.push(makeAcceptedRecord(s, meta, { previousMapping }))
    }
    if (!records.length) return
    setMapping(working)
    setAcceptedSuggestions((prev) => [...prev, ...records])
  }

  function undoRoleSuggestion(record) {
    const previousMapping = record.applied?.previousMapping ?? {}
    setMapping((m) => ({ ...m, ...previousMapping }))
    setAcceptedSuggestions((prev) => prev.filter((r) => r !== record))
  }

  function applyExcludeColumnSuggestions(suggestions) {
    if (!suggestions?.length) return
    const meta = captureMeta()
    const workingMapping = { ...mapping }
    let workingActions = { ...customAction }
    const records = []
    for (const s of suggestions) {
      const col = s.column
      if (typeof col !== 'string' || !columns.some((c) => c.name === col)) continue
      if (workingActions[col] === 'exclude' && !Object.values(workingMapping).includes(col)) {
        continue
      }
      const mappedRoles = Object.entries(workingMapping)
        .filter(([, v]) => v === col)
        .map(([r]) => r)
      if (mappedRoles.some((r) => REQUIRED_ROLES.has(r))) continue
      const previousMapping = {}
      for (const r of mappedRoles) {
        previousMapping[r] = workingMapping[r]
        workingMapping[r] = ''
      }
      const previousAction = Object.prototype.hasOwnProperty.call(workingActions, col)
        ? workingActions[col]
        : null
      workingActions = { ...workingActions, [col]: 'exclude' }
      records.push(
        makeAcceptedRecord(s, meta, {
          column: col,
          previousMapping,
          previousAction,
        }),
      )
    }
    if (!records.length) return
    setMapping(workingMapping)
    setCustomAction(workingActions)
    setAcceptedSuggestions((prev) => [...prev, ...records])
  }

  function undoExcludeColumnSuggestion(record) {
    const col = record.suggestion.column
    const applied = record.applied ?? {}
    setMapping((m) => ({ ...m, ...(applied.previousMapping ?? {}) }))
    setCustomAction((a) => {
      const next = { ...a }
      if (applied.previousAction === null || applied.previousAction === undefined) {
        delete next[col]
      } else {
        next[col] = applied.previousAction
      }
      return next
    })
    setAcceptedSuggestions((prev) => prev.filter((r) => r !== record))
  }

  async function applyFillSuggestions(suggestions) {
    if (!suggestions?.length) return
    const meta = captureMeta()
    const rowsByIndex = new Map((report?.invalid_rows ?? []).map((r) => [r.row_index, r]))
    const nextFixes = { ...rowFixes }
    const records = []
    for (const s of suggestions) {
      const rowIndex = s.row_index
      const activity = suggestionActivity(s)
      if (!activity) continue
      if (Object.prototype.hasOwnProperty.call(nextFixes, rowIndex)) continue
      if (excludedRows.includes(rowIndex) || excludeAllInvalid) continue
      const row = rowsByIndex.get(rowIndex)
      if (!row || !row.fixable_activity) continue
      nextFixes[rowIndex] = activity
      records.push(makeAcceptedRecord(s, meta, { activity }))
    }
    if (!records.length) return
    setRowFixes(nextFixes)
    setAcceptedSuggestions((prev) => [...prev, ...records])
    await refreshValidation({ rowFixes: nextFixes })
  }

  async function undoFillSuggestion(record) {
    const rowIndex = record.suggestion.row_index
    if (!Object.prototype.hasOwnProperty.call(rowFixes, rowIndex)) {
      setAcceptedSuggestions((prev) => prev.filter((r) => r !== record))
      return
    }
    const nextFixes = { ...rowFixes }
    delete nextFixes[rowIndex]
    setRowFixes(nextFixes)
    setAcceptedSuggestions((prev) => prev.filter((r) => r !== record))
    await refreshValidation({ rowFixes: nextFixes })
  }

  async function applyExcludeRowSuggestions(suggestions) {
    if (!suggestions?.length) return
    const meta = captureMeta()
    const invalidIndexes = new Set((report?.invalid_rows ?? []).map((r) => r.row_index))
    const nextSet = new Set(excludedRows)
    const records = []
    for (const s of suggestions) {
      const rowIndex = s.row_index
      if (nextSet.has(rowIndex)) continue
      if (excludeAllInvalid) continue
      if (!invalidIndexes.has(rowIndex)) continue
      nextSet.add(rowIndex)
      records.push(makeAcceptedRecord(s, meta, {}))
    }
    if (!records.length) return
    const nextRows = [...nextSet]
    setExcludedRows(nextRows)
    setAcceptedSuggestions((prev) => [...prev, ...records])
    await refreshValidation({ excludedRows: nextRows })
  }

  async function undoExcludeRowSuggestion(record) {
    const rowIndex = record.suggestion.row_index
    const nextRows = excludedRows.filter((i) => i !== rowIndex)
    setExcludedRows(nextRows)
    setAcceptedSuggestions((prev) => prev.filter((r) => r !== record))
    await refreshValidation({ excludedRows: nextRows })
  }

  async function applyMergeSuggestions(suggestions) {
    if (!suggestions?.length) return
    const meta = captureMeta()
    const nextAliases = { ...activityAliases }
    const records = []
    for (const s of suggestions) {
      const aliases = cleanAliasMap(s.aliases)
      const entries = Object.entries(aliases)
      if (!entries.length) continue
      if (entries.every(([from, to]) => nextAliases[from] === to)) continue
      const conflict = entries.some(
        ([from, to]) =>
          Object.prototype.hasOwnProperty.call(nextAliases, from) && nextAliases[from] !== to,
      )
      if (conflict) continue
      const previousAliases = {}
      for (const [from] of entries) {
        previousAliases[from] = Object.prototype.hasOwnProperty.call(nextAliases, from)
          ? nextAliases[from]
          : null
      }
      Object.assign(nextAliases, aliases)
      records.push(
        makeAcceptedRecord(s, meta, {
          aliases: { ...aliases },
          previousAliases,
        }),
      )
    }
    if (!records.length) return
    setActivityAliases(nextAliases)
    setAcceptedSuggestions((prev) => [...prev, ...records])
    await refreshValidation({ activityAliases: nextAliases })
  }

  async function undoMergeSuggestion(record) {
    const previousAliases = record.applied?.previousAliases ?? {}
    const nextAliases = { ...activityAliases }
    for (const [alias, previous] of Object.entries(previousAliases)) {
      if (previous === null || previous === undefined) {
        delete nextAliases[alias]
      } else {
        nextAliases[alias] = previous
      }
    }
    setActivityAliases(nextAliases)
    setAcceptedSuggestions((prev) => prev.filter((r) => r !== record))
    await refreshValidation({ activityAliases: nextAliases })
  }

  function acceptDelimiterSuggestion(s) {
    if (!file || !preview || !s?.delimiter) return
    const current = preview.delimiter || (delimiterChoice !== 'auto' ? delimiterChoice : null)
    if (s.delimiter === current || delimiterChoice === s.delimiter) return
    const record = {
      id: s.id,
      step: 1,
      type: s.type,
      suggestion: s,
      meta: captureMeta(),
      applied: {
        previousChoice: delimiterChoice,
        previousDelimiter: current,
      },
    }
    startPreview(file, { delimiter: s.delimiter, acceptedRecord: record })
  }

  function undoDelimiterSuggestion(record) {
    if (!file) return
    const previousChoice = record.applied?.previousChoice ?? 'auto'
    setAcceptedSuggestions((prev) => prev.filter((r) => r !== record))
    startPreview(file, { delimiter: previousChoice })
  }

  function acceptSuggestion(s) {
    if (!s) return
    if (s.type === 'delimiter') acceptDelimiterSuggestion(s)
    else if (s.type === 'role') applyRoleSuggestions([s])
    else if (s.type === 'exclude_column') applyExcludeColumnSuggestions([s])
    else if (s.type === 'fill_activity') applyFillSuggestions([s])
    else if (s.type === 'exclude_row') applyExcludeRowSuggestions([s])
    else if (s.type === 'merge_activities') applyMergeSuggestions([s])
  }

  function acceptAllOfType(type, suggestions) {
    if (!suggestions?.length) return
    if (type === 'delimiter') acceptDelimiterSuggestion(suggestions[0])
    else if (type === 'role') applyRoleSuggestions(suggestions)
    else if (type === 'exclude_column') applyExcludeColumnSuggestions(suggestions)
    else if (type === 'fill_activity') applyFillSuggestions(suggestions)
    else if (type === 'exclude_row') applyExcludeRowSuggestions(suggestions)
    else if (type === 'merge_activities') applyMergeSuggestions(suggestions)
  }

  function undoAcceptedSuggestion(record) {
    if (!record) return
    const type = record.suggestion?.type
    if (type === 'delimiter') undoDelimiterSuggestion(record)
    else if (type === 'role') undoRoleSuggestion(record)
    else if (type === 'exclude_column') undoExcludeColumnSuggestion(record)
    else if (type === 'fill_activity') undoFillSuggestion(record)
    else if (type === 'exclude_row') undoExcludeRowSuggestion(record)
    else if (type === 'merge_activities') undoMergeSuggestion(record)
  }

  function dismissSuggestion(s) {
    if (!liveSuggestKey || !s) return
    const id = suggestionId(s)
    setDismissedByKey((prev) => ({
      ...prev,
      [liveSuggestKey]: { ...(prev[liveSuggestKey] ?? {}), [id]: true },
    }))
  }

  async function refreshSuggestions() {
    const key = liveSuggestKey
    const payload = liveSuggestPayload
    if (!key || !payload) return
    suggestionCache.current.delete(key)
    setDismissedByKey((prev) => (prev[key] ? { ...prev, [key]: {} } : prev))
    const seq = ++suggestionSeq.current
    const forStep = step
    setSuggestionsState({ key, step: forStep, status: 'loading', data: null, error: null })
    try {
      // Explicit user action: AI enrichment is allowed even when
      // auto-generate is off.
      const data = await suggestAiFixes({ ...payload, auto: false })
      cacheSuggestion(suggestionCache.current, key, data)
      if (suggestionSeq.current !== seq) return
      setSuggestionsState({ key, step: forStep, status: 'ready', data, error: null })
    } catch (e) {
      if (suggestionSeq.current !== seq) return
      setSuggestionsState({
        key,
        step: forStep,
        status: 'error',
        data: null,
        error: e?.message || 'Suggestions request failed',
      })
    }
  }

  function buildAiFixes() {
    return acceptedSuggestions
      .filter((record) => isAcceptedStillApplied(record))
      .map((record) => {
        const s = record.suggestion
        const meta = record.meta ?? {}
        const fix = { type: s.type }
        if (s.title) fix.title = s.title
        const reason = s.why ?? s.reason
        if (reason) fix.reason = reason
        if (typeof s.confidence === 'number' && Number.isFinite(s.confidence)) {
          fix.confidence = s.confidence
        }
        const source =
          meta.source === 'ai' || meta.source === 'rule_based'
            ? meta.source
            : meta.model
              ? 'ai'
              : 'rule_based'
        fix.source = source
        fix.ai_suggested = source === 'ai'
        if (source === 'ai' && typeof meta.model === 'string' && meta.model.trim()) {
          fix.model = meta.model
        }
        if (typeof meta.provider_id === 'string' && meta.provider_id.trim()) {
          fix.provider_id = meta.provider_id
        }
        if (typeof meta.model_id === 'string' && meta.model_id.trim()) {
          fix.model_id = meta.model_id
        }
        if (s.column) fix.column = s.column
        if (s.role) fix.role = s.role
        if (s.from) fix.from = s.from
        if (s.to) fix.to = s.to
        if (typeof s.row_index === 'number') fix.row_index = s.row_index
        if (typeof s.source_row === 'number') fix.source_row = s.source_row
        if (s.delimiter) fix.delimiter = s.delimiter
        if (s.type === 'fill_activity') {
          const activity = record.applied?.activity ?? suggestionActivity(s)
          if (activity) fix.activity = activity
        } else if (s.activity) {
          fix.activity = s.activity
        }
        return fix
      })
  }

  async function goToReview() {
    if (!requiredFilled || !preview) return
    // A fresh mapping invalidates earlier row decisions.
    setExcludedRows([])
    setRowFixes({})
    setExcludeAllInvalid(false)
    setActivityAliases({})
    setShowOrdering(false)
    setAckWarnings(false)
    setAcceptedSuggestions((prev) => prev.filter((record) => record.step !== 3))
    setBusy(true)
    setError(null)
    try {
      const data = await validateUpload(preview.upload_id, cleanMapping(), {
        excludedColumns: excludedColumns(),
        excludedRows: [],
        rowFixes: [],
        excludeAllInvalid: false,
        activityAliases: {},
      })
      setReport(data)
      setStep(3)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }

  async function doImport() {
    if (!preview) return
    setBusy(true)
    setError(null)
    try {
      const body = await importUpload(preview.upload_id, cleanMapping(), {
        onProgress: (p) => setProgress(p),
        excludedColumns: excludedColumns(),
        excludedRows,
        rowFixes: rowFixList(rowFixes),
        excludeAllInvalid,
        activityAliases,
        aiFixes: buildAiFixes(),
      })
      if (body.error) {
        if (body.errors || body.invalid_rows) {
          setReport({
            errors: body.errors ?? [],
            warnings: body.warnings ?? [],
            stats: body.stats,
            invalid_rows: body.invalid_rows ?? [],
            ordering: body.ordering,
            blocking: true,
          })
        }
        setError(body.error)
        return
      }
      onImported(body.analysis, body.import)
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy(false)
      setProgress(null)
    }
  }

  const selectClass =
    'h-10 w-full rounded-card border border-rule bg-paper px-3 text-sm text-ink disabled:opacity-60'

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
      onClick={() => !busy && onClose()}
      role="dialog"
      aria-modal="true"
      aria-label="Import event log"
    >
      <motion.div
        initial={{ opacity: 0, y: 16 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.25, ease: 'easeOut' }}
        className="flex max-h-[92dvh] w-full max-w-4xl flex-col rounded-card border border-rule bg-paper-2 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header with steps */}
        <div className="flex items-start justify-between gap-4 border-b border-rule px-6 py-4">
          <div>
            <h2 className="text-lg font-bold text-ink">Import event log</h2>
            <ol className="mt-2 flex flex-wrap gap-1.5">
              {STEPS.map((label, i) => (
                <li
                  key={label}
                  className={`inline-flex items-center gap-2 rounded-pill border px-3 py-1 text-xs font-medium whitespace-nowrap ${
                    i === step
                      ? 'border-accent bg-accent text-accent-ink'
                      : i < step
                        ? 'border-accent text-accent'
                        : 'border-rule text-muted'
                  }`}
                >
                  <span className="num">{i + 1}</span> {label}
                </li>
              ))}
            </ol>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label="Close import wizard"
            className="rounded-card border border-rule p-1.5 text-muted hover:text-ink disabled:opacity-60"
          >
            <X className="h-4 w-4" aria-hidden />
          </button>
        </div>

        <div className="overflow-y-auto px-6 py-5">
          {error && (
            <div role="alert" className="mb-4 flex items-start gap-3 rounded-card border border-error bg-paper px-4 py-3">
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-error" aria-hidden />
              <p className="text-sm text-ink">{error}</p>
            </div>
          )}

          <AnimatePresence mode="wait">
            {step === 0 && (
              <motion.div key="upload" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                <div
                  onDragOver={(e) => {
                    e.preventDefault()
                    setDragging(true)
                  }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={(e) => {
                    e.preventDefault()
                    setDragging(false)
                    startPreview(e.dataTransfer.files?.[0])
                  }}
                  className={`flex flex-col items-center gap-3 rounded-card border border-dashed px-6 py-12 text-center transition-colors ${
                    dragging ? 'border-accent bg-paper-3' : 'border-rule bg-paper'
                  }`}
                >
                  <Upload className="h-8 w-8 text-accent" aria-hidden />
                  <p className="text-sm text-ink-2">
                    Drop a CSV, Excel (.xlsx) or XES file here, or browse for one.
                  </p>
                  <label className="inline-flex h-10 cursor-pointer items-center rounded-card bg-accent px-4 text-sm font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2">
                    Browse files
                    <input
                      type="file"
                      accept=".csv,.xlsx,.xls,.xes,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                      className="sr-only"
                      onChange={(e) => {
                        startPreview(e.target.files?.[0])
                        e.target.value = ''
                      }}
                    />
                  </label>
                  {file && (
                    <p className="text-xs text-muted">
                      {file.name} · {formatSize(file.size)}
                    </p>
                  )}
                </div>
                {busy && (
                  <div className="mt-4 space-y-2">
                    <ProgressBar value={progress ?? 0} />
                    <p className="text-xs text-muted">Reading {file?.name}… {progress ?? 0}%</p>
                  </div>
                )}
              </motion.div>
            )}

            {step === 1 && preview && (
              <motion.div key="preview" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="text-sm text-muted">
                    {preview.filename} · {preview.format} ·{' '}
                    <span className="num">{preview.rows}</span> rows ·{' '}
                    <span className="num">{preview.columns.length}</span> columns (first 50 rows shown)
                    {preview.cached && (
                      <span className="font-medium text-accent">
                        {' '}
                        · cached — this file was not re-processed
                      </span>
                    )}
                  </p>
                  <label className="inline-flex items-center gap-2 text-sm text-muted">
                    Delimiter
                    <select
                      className="h-9 rounded-card border border-rule bg-paper px-2 text-sm text-ink"
                      value={delimiterChoice}
                      onChange={(e) => {
                        const v = e.target.value
                        setDelimiterChoice(v)
                        if (file) startPreview(file, { delimiter: v })
                      }}
                      aria-label="CSV delimiter"
                    >
                      <option value="auto">
                        Auto{preview.delimiter ? ` (detected: ${preview.delimiter === '\t' ? 'tab' : preview.delimiter})` : ''}
                      </option>
                      <option value=",">Comma</option>
                      <option value=";">Semicolon</option>
                      <option value={'\t'}>Tab</option>
                      <option value="|">Pipe</option>
                    </select>
                  </label>
                </div>
                <FixSuggestionsPanel
                  step={1}
                  className="mt-3"
                  loading={suggestLoading}
                  error={suggestError}
                  meta={suggestMeta}
                  items={suggestionItems}
                  acceptedItems={acceptedItems}
                  busy={busy}
                  emptyMessage="No delimiter suggestions for the current preview."
                  onAccept={acceptSuggestion}
                  onDismiss={dismissSuggestion}
                  onAcceptAll={acceptAllOfType}
                  onUndo={undoAcceptedSuggestion}
                  onRefresh={refreshSuggestions}
                  onRetry={refreshSuggestions}
                />
                <div className="mt-4 max-h-96 overflow-auto rounded-card border border-rule">
                  <table className="w-full text-left">
                    <thead className="sticky top-0 bg-paper-3">
                      <tr>
                        {preview.columns.map((c) => (
                          <th key={c.name} className="px-3 py-2 text-xs font-medium whitespace-nowrap text-ink">
                            {c.name}
                            <span className="block text-[11px] font-normal text-muted">
                              {c.type}
                              {c.missing > 0 ? ` · ${c.missing} missing` : ''}
                              {c.invalid > 0 ? ` · ${c.invalid} invalid` : ''}
                            </span>
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {preview.preview_rows.map((row, i) => (
                        <tr key={i} className="border-t border-rule">
                          {preview.columns.map((c) => {
                            const v = row[c.name]
                            return (
                              <td key={c.name} className="max-w-48 truncate px-3 py-1.5 text-xs whitespace-nowrap text-ink-2">
                                {v === '' || v === undefined || (typeof v === 'string' && v.trim() === '') ? (
                                  <span className="text-error">missing</span>
                                ) : (
                                  v
                                )}
                              </td>
                            )
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </motion.div>
            )}

            {step === 2 && preview && (
              <motion.div key="mapping" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                <p className="text-sm text-muted">
                  Suggested mappings are pre-filled from the column names. Change any of them;
                  the three required fields must be mapped before continuing.
                </p>
                <FixSuggestionsPanel
                  step={2}
                  className="mt-3"
                  loading={suggestLoading}
                  error={suggestError}
                  meta={suggestMeta}
                  items={suggestionItems}
                  acceptedItems={acceptedItems}
                  busy={busy}
                  emptyMessage="No role or column exclusion suggestions for the current mapping."
                  onAccept={acceptSuggestion}
                  onDismiss={dismissSuggestion}
                  onAcceptAll={acceptAllOfType}
                  onUndo={undoAcceptedSuggestion}
                  onRefresh={refreshSuggestions}
                  onRetry={refreshSuggestions}
                />
                <div className="mt-4 grid gap-4 sm:grid-cols-3">
                  {REQUIRED.map(({ role, label }) => (
                    <label key={role} className="block text-sm font-medium text-ink">
                      {label} <span className="text-error">*</span>
                      <select
                        className={`${selectClass} mt-1.5`}
                        value={mapping[role] ?? ''}
                        onChange={(e) => setRole(role, e.target.value)}
                      >
                        <option value="">Select a column</option>
                        {columns.map((c) => (
                          <option key={c.name} value={c.name} disabled={usedElsewhere(role).has(c.name)}>
                            {c.name} ({c.type})
                          </option>
                        ))}
                      </select>
                      {suggestionHint(role)}
                    </label>
                  ))}
                </div>
                <h3 className="mt-6 text-sm font-bold text-ink">Optional attributes</h3>
                <p className="mt-1 text-sm text-muted">
                  Not required. Columns you leave unmapped are kept as event attributes.
                </p>
                <div className="mt-4 grid gap-4 sm:grid-cols-3">
                  {OPTIONAL.map(({ role, label }) => (
                    <label key={role} className="block text-sm font-medium text-ink">
                      {label}
                      <select
                        className={`${selectClass} mt-1.5`}
                        value={mapping[role] ?? ''}
                        onChange={(e) => setRole(role, e.target.value)}
                      >
                        <option value="">Not mapped</option>
                        {columns.map((c) => (
                          <option key={c.name} value={c.name} disabled={usedElsewhere(role).has(c.name)}>
                            {c.name} ({c.type})
                          </option>
                        ))}
                      </select>
                      {suggestionHint(role)}
                    </label>
                  ))}
                </div>

                <div className="mt-8">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <h3 className="text-sm font-bold text-ink">Custom attributes</h3>
                    <p className="num text-xs text-muted">
                      Mapped {mappedValues.size} · Preserved {preservedCols.length} · Excluded{' '}
                      {excludedCols.length} columns
                    </p>
                  </div>
                  <p className="mt-1 text-sm text-muted">
                    Every other column is kept as an event or case attribute exactly as it is.
                    Exclude a column only if you are sure you do not need it.
                  </p>
                  {customCols.length === 0 ? (
                    <p className="mt-3 text-sm text-muted">Every column is mapped to a standard field.</p>
                  ) : (
                    <ul className="mt-3 divide-y divide-rule border-t border-b border-rule">
                      {customCols.map((c) => (
                        <li key={c.name} className="flex flex-wrap items-center justify-between gap-3 py-3">
                          <div className="min-w-0">
                            <p className="text-sm font-bold text-ink">
                              {c.name}{' '}
                              <span className="font-normal text-muted">
                                ({c.type}
                                {c.level === 'case'
                                  ? ', case level'
                                  : c.level === 'event'
                                    ? ', event level'
                                    : ''}
                                {c.missing > 0 ? `, ${c.missing} missing` : ''})
                              </span>
                            </p>
                            <p className="mt-0.5 max-w-xl truncate text-xs text-muted">
                              {c.samples?.length ? c.samples.join(', ') : 'No sample values'}
                            </p>
                          </div>
                          <select
                            className="h-10 rounded-card border border-rule bg-paper px-3 text-sm text-ink"
                            value={customAction[c.name] ?? 'custom'}
                            onChange={(e) => setColumnAction(c.name, e.target.value)}
                            aria-label={`Action for column ${c.name}`}
                          >
                            <option value="custom">Keep as custom attribute</option>
                            <option value="exclude">Exclude column</option>
                          </select>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                {!requiredFilled && (
                  <p className="mt-4 text-sm text-error">Map Case ID, Activity and Timestamp to continue.</p>
                )}
              </motion.div>
            )}

            {step === 3 && preview && (
              <motion.div key="review" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
                {report ? (
                  <>
                    <p className="text-sm font-bold text-ink">Import summary</p>
                    <div className="mt-2 grid grid-cols-2 gap-px overflow-hidden rounded-card border border-rule bg-rule md:grid-cols-4">
                      {[
                        ['Total source rows', report.stats?.total_source_rows ?? report.stats?.rows ?? preview.rows],
                        ['Valid events', report.stats?.valid_events],
                        ['Invalid events', report.stats?.invalid_events],
                        ['Excluded events', report.stats?.excluded_events],
                        ['Total cases', report.stats?.total_cases ?? report.stats?.cases],
                        ['Unique activities', report.stats?.unique_activities ?? report.stats?.activities],
                        ['Out-of-order events', report.ordering?.out_of_order_events ?? report.stats?.out_of_order_events],
                        ['Affected cases', report.ordering?.affected_cases ?? report.stats?.affected_cases],
                      ].map(([label, value]) => (
                        <div key={label} className="bg-paper px-4 py-3">
                          <p className="text-sm text-muted">{label}</p>
                          <p
                            className={`num mt-0.5 text-xl font-bold ${
                              label === 'Invalid events' && value > 0 ? 'text-error' : 'text-ink'
                            }`}
                          >
                            {value ?? '—'}
                          </p>
                        </div>
                      ))}
                    </div>
                    <p className="mt-2 text-sm text-muted">
                      Preserved custom attributes:{' '}
                      <span className="text-ink-2">
                        {(report.stats?.preserved_custom_attributes ?? []).join(', ') || 'none'}
                      </span>
                      {report.stats?.fixed_rows > 0 && (
                        <>
                          {' · '}Activity provided by you for{' '}
                          <span className="text-ink-2">{report.stats.fixed_rows}</span> row(s)
                        </>
                      )}
                    </p>

                    {report.errors?.length > 0 && (
                      <div className="mt-4 space-y-2">
                        <p className="text-sm font-bold text-error">Blocking errors, fix these first</p>
                        {report.errors.map((e) => (
                          <p key={e.code} className="flex items-start gap-2 rounded-card border border-error bg-paper px-3 py-2 text-sm text-ink">
                            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-error" aria-hidden />
                            {e.message}
                          </p>
                        ))}
                      </div>
                    )}

                    {report.ordering && report.ordering.out_of_order_events > 0 && (
                      <div className="mt-4 rounded-card border border-accent bg-paper px-4 py-3">
                        <p className="text-sm font-bold text-ink">Chronological ordering</p>
                        <p className="mt-1 text-sm text-ink-2">
                          {report.ordering.out_of_order_events} events in{' '}
                          {report.ordering.affected_cases} case(s) appear out of chronological
                          order in the source file. Automatic chronological sorting will be
                          applied before discovery: events are stable-sorted by Case ID and
                          Timestamp, so events sharing a timestamp keep their source order.
                        </p>
                        <p className="mt-1 text-sm font-medium text-ink">
                          Sorting reorders events only — it does not delete, duplicate or add
                          any event. Original source row numbers are preserved.
                        </p>
                        <button
                          type="button"
                          onClick={() => setShowOrdering((v) => !v)}
                          className="mt-2 text-sm font-medium text-accent underline"
                        >
                          {showOrdering ? 'Hide affected records' : 'Inspect affected records'}
                        </button>
                        {showOrdering && (
                          <div className="mt-3 space-y-4">
                            {report.ordering.examples?.map((example) => (
                              <div key={example.case_id}>
                                <p className="text-sm font-bold text-ink">
                                  Case {example.case_id}{' '}
                                  <span className="font-normal text-muted">
                                    · {example.out_of_order_events} out-of-order event(s) ·{' '}
                                    {example.total_events} events in source order
                                    {example.truncated
                                      ? ` (first ${example.events_shown} shown)`
                                      : ''}
                                  </span>
                                </p>
                                <div className="mt-1 max-h-56 overflow-auto rounded-card border border-rule">
                                  <table className="w-full text-left">
                                    <thead className="sticky top-0 bg-paper-3">
                                      <tr>
                                        <th className="px-3 py-1.5 text-xs font-medium whitespace-nowrap text-ink">Source row</th>
                                        <th className="px-3 py-1.5 text-xs font-medium whitespace-nowrap text-ink">Activity</th>
                                        <th className="px-3 py-1.5 text-xs font-medium whitespace-nowrap text-ink">Timestamp</th>
                                      </tr>
                                    </thead>
                                    <tbody>
                                      {example.events.map((ev) => (
                                        <tr
                                          key={ev.row_index}
                                          className={`border-t border-rule ${
                                            ev.out_of_order ? 'bg-paper-3 font-medium text-ink' : 'text-ink-2'
                                          }`}
                                        >
                                          <td className="num px-3 py-1.5 text-xs whitespace-nowrap">
                                            {ev.source_row}
                                            {ev.out_of_order && (
                                              <span className="ml-2 text-error">before an earlier event</span>
                                            )}
                                          </td>
                                          <td className="px-3 py-1.5 text-xs whitespace-nowrap">{ev.activity}</td>
                                          <td className="num px-3 py-1.5 text-xs whitespace-nowrap">{ev.timestamp}</td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                </div>
                              </div>
                            ))}
                            {report.ordering.affected_cases > report.ordering.examples?.length && (
                              <p className="text-xs text-muted">
                                Sample shown for the first {report.ordering.examples?.length} affected
                                case(s) of {report.ordering.affected_cases}.
                              </p>
                            )}
                          </div>
                        )}
                      </div>
                    )}

                    <FixSuggestionsPanel
                      step={3}
                      className="mt-4"
                      loading={suggestLoading}
                      error={suggestError}
                      meta={suggestMeta}
                      coverage={reviewCoverage}
                      items={suggestionItems}
                      acceptedItems={acceptedItems}
                      busy={busy}
                      emptyMessage="No row or activity suggestions for the current state."
                      onAccept={acceptSuggestion}
                      onDismiss={dismissSuggestion}
                      onAcceptAll={acceptAllOfType}
                      onUndo={undoAcceptedSuggestion}
                      onRefresh={refreshSuggestions}
                      onRetry={refreshSuggestions}
                    />

                    {unresolvedInvalid > 0 && (
                      <div className="mt-4 space-y-2">
                        <p className="text-sm font-bold text-error">
                          Invalid events need a decision before import ({unresolvedInvalid})
                        </p>
                        <p className="text-sm text-ink-2">
                          {report.stats?.valid_events} valid event(s) · {unresolvedInvalid} invalid
                          event(s). An invalid row is not imported until you either provide its
                          correct Activity (when that is its only problem) or exclude it. No
                          activity name is invented and no row is silently discarded.
                        </p>
                        {!excludeAllInvalid && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => setExcludeAll(true)}
                            className="inline-flex h-9 items-center rounded-card border border-error px-3 text-sm font-medium whitespace-nowrap text-error hover:bg-paper disabled:opacity-50"
                          >
                            Exclude all {unresolvedInvalid} invalid row(s)
                          </button>
                        )}
                        {report.invalid_rows_truncated && (
                          <p className="text-xs text-muted">
                            Showing the first {report.invalid_rows?.length} invalid rows; fix or
                            exclude these, or use the button above to exclude all of them.
                          </p>
                        )}
                        {(report.invalid_rows ?? []).map((row) => (
                          <InvalidRowCard
                            key={row.row_index}
                            row={row}
                            busy={busy}
                            onFix={applyActivityFix}
                            onExclude={excludeRow}
                          />
                        ))}
                      </div>
                    )}

                    {(excludeAllInvalid ||
                      excludedRows.length > 0 ||
                      Object.keys(rowFixes).length > 0 ||
                      Object.keys(activityAliases).length > 0) && (
                      <div className="mt-4 space-y-1.5 text-sm text-ink-2">
                        <p className="font-bold text-ink">Your row decisions</p>
                        {excludeAllInvalid && (
                          <p className="flex flex-wrap items-center gap-2">
                            <span>
                              All remaining invalid rows excluded (
                              {report.stats?.excluded_events} excluded event(s) in total).
                            </span>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => setExcludeAll(false)}
                              className="font-medium text-accent underline disabled:opacity-50"
                            >
                              Undo
                            </button>
                          </p>
                        )}
                        {excludedRows.map((rowIndex) => (
                          <p key={`ex-${rowIndex}`} className="flex flex-wrap items-center gap-2">
                            <span>Source row {rowIndex + 1} excluded.</span>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => undoExclusion(rowIndex)}
                              className="font-medium text-accent underline disabled:opacity-50"
                            >
                              Undo
                            </button>
                          </p>
                        ))}
                        {Object.entries(rowFixes).map(([rowIndex, activity]) => (
                          <p key={`fix-${rowIndex}`} className="flex flex-wrap items-center gap-2">
                            <span>
                              Source row {Number(rowIndex) + 1}: activity set to “{activity}”.
                            </span>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => undoActivityFix(Number(rowIndex))}
                              className="font-medium text-accent underline disabled:opacity-50"
                            >
                              Undo
                            </button>
                          </p>
                        ))}
                        {activeMergeRecords.map((record) => (
                          <p key={`merge-${record.id}`} className="flex flex-wrap items-center gap-2">
                            <span>
                              Activities merged:{' '}
                              {Object.entries(cleanAliasMap(record.suggestion.aliases))
                                .map(([from, to]) => `“${from}” → “${to}”`)
                                .join(', ')}
                              {record.meta?.source === 'ai' ? ' (AI suggestion)' : ''}.
                            </span>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => undoMergeSuggestion(record)}
                              className="font-medium text-accent underline disabled:opacity-50"
                            >
                              Undo
                            </button>
                          </p>
                        ))}
                      </div>
                    )}

                    {report.warnings?.length > 0 && (
                      <div className="mt-4 space-y-2">
                        <p className="text-sm font-bold text-ink">Warnings, import can continue</p>
                        {report.warnings.map((w) => (
                          <p key={w.code} className="flex items-start gap-2 rounded-card border border-accent bg-paper px-3 py-2 text-sm text-ink-2">
                            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden />
                            {w.message}
                          </p>
                        ))}
                        {unresolvedInvalid > 0 ? (
                          <p className="pt-1 text-sm text-error">
                            Fix or exclude the invalid events above to enable import.
                          </p>
                        ) : (
                          <label className="flex items-center gap-2 pt-1 text-sm text-ink-2">
                            <input
                              type="checkbox"
                              checked={ackWarnings}
                              onChange={(e) => setAckWarnings(e.target.checked)}
                              className="h-4 w-4"
                              style={{ accentColor: 'var(--color-accent)' }}
                            />
                            Import with these warnings (chronological sorting reorders valid
                            events; it never deletes them)
                          </label>
                        )}
                      </div>
                    )}

                    {excludedNames.length > 0 && (
                      <p className="mt-4 text-sm text-muted">
                        Excluded columns at your request:{' '}
                        <span className="text-ink-2">{excludedNames.join(', ')}</span>
                      </p>
                    )}
                    {(report.stats?.unmapped_columns ?? []).length > 0 ? (
                      <p className="mt-2 text-sm text-muted">
                        Unmapped columns kept as attributes:{' '}
                        <span className="text-ink-2">
                          {(report.stats?.unmapped_columns ?? []).filter((n) => !excludedNames.includes(n)).join(', ') || 'none'}
                        </span>
                      </p>
                    ) : null}
                  </>
                ) : (
                  <p className="text-sm text-muted">No validation result yet.</p>
                )}
                {progress !== null && (
                  <div className="mt-4 space-y-2">
                    <ProgressBar value={progress} />
                    <p className="text-xs text-muted">Importing and discovering the process… {progress}%</p>
                  </div>
                )}
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between gap-3 border-t border-rule px-6 py-4">
          <button
            type="button"
            onClick={() => setStep((s) => Math.max(0, s - 1))}
            disabled={step === 0 || busy}
            className="inline-flex h-10 items-center rounded-card border border-rule px-4 text-sm font-medium whitespace-nowrap text-ink hover:border-accent disabled:cursor-not-allowed disabled:opacity-50"
          >
            Back
          </button>
          <div className="flex gap-2">
            {step === 1 && (
              <button
                type="button"
                onClick={() => setStep(2)}
                className="inline-flex h-10 items-center rounded-card bg-accent px-4 text-sm font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2"
              >
                Continue to mapping
              </button>
            )}
            {step === 2 && (
              <button
                type="button"
                onClick={goToReview}
                disabled={!requiredFilled || busy}
                className="inline-flex h-10 items-center gap-2 rounded-card bg-accent px-4 text-sm font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy && <RefreshCw className="h-4 w-4 motion-safe:animate-spin" aria-hidden />}
                Validate
              </button>
            )}
            {step === 3 && (
              <button
                type="button"
                onClick={doImport}
                disabled={busy || report?.blocking || unresolvedInvalid > 0 || (report?.warnings?.length > 0 && !ackWarnings)}
                className="inline-flex h-10 items-center gap-2 rounded-card bg-accent px-4 text-sm font-bold whitespace-nowrap text-accent-ink hover:bg-accent-2 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busy && <RefreshCw className="h-4 w-4 motion-safe:animate-spin" aria-hidden />}
                Import and discover
              </button>
            )}
          </div>
        </div>
      </motion.div>
    </div>
  )
}
