/**
 * Owen AI in the browser (2026-11-02): what to draw, and how to word it.
 *
 * IMPORT-FREE on purpose, like `aiAgents.ts` and `speech.ts`, so it can be run under node by
 * a backend/tests/*_ui.py file. The SERVER decides who may use the module: every
 * /api/owen-ai route answers 404 unless the signed-in user is THE owner. The browser asks
 * GET /api/owen-ai/status once and draws the module only when that succeeds.
 */

export type OwenAiKind = 'daily' | 'job' | 'task' | 'audit'

/** The status query's retry rule: a 404 is the server saying "not yours" — never ask again.
    Anything else that is not a 4xx (a blip, a restart) is tried once more. */
export function owenAiRetry(failureCount: number, error: unknown): boolean {
  const status = (error as { status?: unknown } | null)?.status
  if (typeof status === 'number' && status >= 400 && status < 500) return false
  return failureCount < 1
}

/** The module is drawn only when /status answered. Loading, a 404 or any failure: hidden. */
export function owenAiVisible(q: { isSuccess: boolean; data?: unknown }): boolean {
  return q.isSuccess && q.data != null
}

export type ThreadLike = { id: number; kind: string; updated_at: string | null; archived?: boolean; parent_id?: number | null
  day?: string | null }
export type ThreadGroupName = 'Daily' | 'Jobs' | 'Other' | 'Audits'
// Audits (2026-11-03) are the scheduled sweep's conversations: read-only, listed last.
export const THREAD_GROUPS: readonly ThreadGroupName[] = ['Daily', 'Jobs', 'Other', 'Audits']

export function threadGroup(kind: string): ThreadGroupName {
  if (kind === 'daily') return 'Daily'
  if (kind === 'job') return 'Jobs'
  if (kind === 'audit') return 'Audits'
  return 'Other'
}

const time = (iso: string | null | undefined) => {
  const t = iso ? Date.parse(iso) : NaN
  return Number.isNaN(t) ? 0 : t
}

/** A main chat's sub-chats (2026-11-19), oldest first: they are listed under it, not on their own. */
export function subChats<T extends ThreadLike>(threads: T[]): Map<number, T[]> {
  const ids = new Set(threads.map((t) => t.id))
  const out = new Map<number, T[]>()
  for (const t of threads) {
    if (t.parent_id != null && ids.has(t.parent_id)) out.set(t.parent_id, [...(out.get(t.parent_id) ?? []), t])
  }
  for (const list of out.values()) list.sort((a, b) => a.id - b.id)
  return out
}

/** Daily / Jobs / Other / Audits, each newest first. Empty groups are left out.
 * Daily is newest DAY first (2026-12-18, owner): sorting it by updated_at put an old day that was
 * written in again (Fri Nov 13) above this week's. The rest stay most recently active first.
 * A sub-chat whose main chat is in the list is left out here (it is drawn under its main chat). */
export function groupThreads<T extends ThreadLike>(threads: T[]): { group: ThreadGroupName; threads: T[] }[] {
  const ids = new Set(threads.map((t) => t.id))
  const top = threads.filter((t) => t.parent_id == null || !ids.has(t.parent_id))
  const byActivity = (a: T, b: T) => time(b.updated_at) - time(a.updated_at) || b.id - a.id
  const byDay = (a: T, b: T) => (b.day ?? '').localeCompare(a.day ?? '') || b.id - a.id
  return THREAD_GROUPS.map((group) => ({
    group,
    threads: top.filter((t) => threadGroup(t.kind) === group).sort(group === 'Daily' ? byDay : byActivity),
  })).filter((g) => g.threads.length > 0)
}

/** How many Daily chats show before "Show older" (2026-12-18, owner). */
export const DAILY_SHOWN = 5

/** The first `limit` of a group, plus the open chat if it is older, so the chat on screen never
 * disappears from the list. `hidden` is how many the arrow would add. */
export function shownThreads<T extends { id: number }>(list: T[], all: boolean, activeId: number | null,
  limit: number = DAILY_SHOWN): { shown: T[]; hidden: number } {
  if (all || list.length <= limit) return { shown: list, hidden: 0 }
  const shown = list.filter((t, i) => i < limit || t.id === activeId)
  return { shown, hidden: list.length - shown.length }
}

export type MessageLike = { role: string; status: string; created_at: string | null }

/** A conversation is busy while any of its messages is queued or running. */
export function threadBusy(t: { busy?: boolean; messages?: MessageLike[] } | null | undefined): boolean {
  if (!t) return false
  if (t.messages) return t.messages.some((m) => m.status === 'queued' || m.status === 'running')
  return !!t.busy
}

/** When the work being waited on began: the oldest queued or running message. */
export function busySince(messages: MessageLike[] | null | undefined): string | null {
  const m = (messages ?? []).find((x) => x.status === 'queued' || x.status === 'running')
  return m?.created_at ?? null
}

/** "0:07", "2:15", "1:02:03" since `iso`. Never negative. */
export function elapsed(iso: string | null | undefined, now: number = Date.now()): string {
  const s = Math.max(0, Math.floor((now - time(iso)) / 1000))
  if (!iso) return '0:00'
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const ss = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}

/** "4.2 s" / "1 m 05 s". Unknown is null (left out of the footer). */
export function duration(ms: number | null | undefined): string | null {
  if (ms == null || !Number.isFinite(ms)) return null
  if (ms < 1000) return `${Math.round(ms)} ms`
  const s = ms / 1000
  if (s < 60) return `${s.toFixed(1)} s`
  return `${Math.floor(s / 60)} m ${String(Math.round(s % 60)).padStart(2, '0')} s`
}

/** The line under an answer: model · duration · turns. Cost is deliberately not shown. */
export function runFooter(m: { model?: string | null; duration_ms?: number | null; num_turns?: number | null }): string {
  const parts: string[] = []
  if (m.model) parts.push(m.model)
  const d = duration(m.duration_ms)
  if (d) parts.push(d)
  if (m.num_turns != null) parts.push(`${m.num_turns} turn${m.num_turns === 1 ? '' : 's'}`)
  return parts.join(' · ')
}

export const toolsLabel = (n: number) => `${n} tool${n === 1 ? '' : 's'} used`

/** A tool's input as readable JSON. */
export function prettyJson(value: unknown): string {
  if (typeof value === 'string') {
    try { return JSON.stringify(JSON.parse(value), null, 2) } catch { return value }
  }
  try { return JSON.stringify(value ?? null, null, 2) ?? String(value) } catch { return String(value) }
}

/** A result shortened for the step list. */
export function excerpt(value: unknown, max = 600): string {
  const text = typeof value === 'string' ? value : prettyJson(value)
  return text.length > max ? text.slice(0, max).trimEnd() + '…' : text
}

/** "1234" / "#1234" typed into the Job box, as the number the server stores. Empty → null. */
export function jobNumber(typed: string): string | null {
  const n = typed.trim().replace(/^#+/, '').trim()
  return n ? n.slice(0, 40) : null
}

/** A code fence split out of an answer, so the rest can go through the table/list parser. */
export type Segment = { kind: 'text'; text: string } | { kind: 'code'; lang: string; text: string }

export function splitFences(text: string): Segment[] {
  const out: Segment[] = []
  const lines = (text ?? '').split(/\r?\n/)
  let buf: string[] = []
  let code: { lang: string; lines: string[] } | null = null
  const flushText = () => { if (buf.join('').trim()) out.push({ kind: 'text', text: buf.join('\n') }); buf = [] }
  for (const line of lines) {
    const fence = /^\s*```\s*([\w+-]*)\s*$/.exec(line)
    if (code) {
      if (fence && !fence[1]) { out.push({ kind: 'code', lang: code.lang, text: code.lines.join('\n') }); code = null }
      else code.lines.push(line)
      continue
    }
    if (fence) { flushText(); code = { lang: fence[1], lines: [] }; continue }
    buf.push(line)
  }
  if (code) out.push({ kind: 'code', lang: code.lang, text: code.lines.join('\n') })
  flushText()
  return out
}

/** Inline `code` spans inside a run of text. */
export function codeSpans(text: string): { text: string; code: boolean }[] {
  const out: { text: string; code: boolean }[] = []
  const re = /`([^`]+)`/g
  let last = 0
  let m: RegExpExecArray | null
  while ((m = re.exec(text))) {
    if (m.index > last) out.push({ text: text.slice(last, m.index), code: false })
    out.push({ text: m[1], code: true })
    last = m.index + m[0].length
  }
  if (last < text.length) out.push({ text: text.slice(last), code: false })
  return out.length ? out : [{ text, code: false }]
}

/** A run of answer text split at Markdown links (2026-11-07). Only three kinds become links:
    an inspection report file on this server (`/api/owen-ai/reports/<id>/report.html|pdf`,
    drawn as a download button), a proposal's step-picture preview on this server
    (`/api/owen-ai/proposals/<id>/pictures/<tier>-<hex>.jpg`, drawn as a thumbnail that zooms)
    and an absolute https URL. Since 2026-11-19 also a route plan
    (`/dispatch?tab=book&plan=<id>`, plan_routes): a chip, and the plan's card under the answer.
    Any other target (javascript:,
    http:, another /api path, a relative path) stays plain text: its label only. */
export type LinkSpan =
  | { kind: 'text'; text: string }
  | { kind: 'report'; text: string; href: string; file: 'html' | 'pdf' }
  | { kind: 'picture'; text: string; href: string }
  | { kind: 'plan'; text: string; href: string; plan: number }
  | { kind: 'link'; text: string; href: string }

export const REPORT_LINK = /^\/api\/owen-ai\/reports\/[A-Za-z0-9]{1,20}-\d{8}-\d{6}\/report\.(html|pdf)$/
/** A proposal's step-picture preview on this server (2026-11-09): drawn as a thumbnail. */
export const PICTURE_LINK = /^\/api\/owen-ai\/proposals\/\d{1,9}\/pictures\/(good|better|best)-[0-9a-f]{8}\.jpg$/
/** A route plan (2026-11-19, plan_routes): the Dispatch calendar's own address for it. */
export const PLAN_LINK = /^\/dispatch\?tab=book&plan=(\d{1,9})$/

export function safeLink(href: string): { kind: 'report'; file: 'html' | 'pdf' } | { kind: 'picture' }
  | { kind: 'plan'; plan: number } | { kind: 'link' } | null {
  const h = href.trim()
  const r = REPORT_LINK.exec(h)
  if (r) return { kind: 'report', file: r[1] as 'html' | 'pdf' }
  if (PICTURE_LINK.test(h)) return { kind: 'picture' }
  const p = PLAN_LINK.exec(h)
  if (p) return { kind: 'plan', plan: Number(p[1]) }
  if (/^https:\/\/[^\s/?#]+([/?#][^\s]*)?$/i.test(h)) {
    try { if (new URL(h).protocol === 'https:') return { kind: 'link' } } catch { /* not a URL */ }
  }
  return null
}

export function linkSpans(text: string): LinkSpan[] {
  const out: LinkSpan[] = []
  const re = /\[([^\]\n]+)\]\(([^)\s]+)\)/g
  let last = 0
  let m: RegExpExecArray | null
  const push = (t: string) => {
    if (!t) return
    const prev = out[out.length - 1]
    if (prev && prev.kind === 'text') prev.text += t
    else out.push({ kind: 'text', text: t })
  }
  while ((m = re.exec(text))) {
    push(text.slice(last, m.index))
    const ok = safeLink(m[2])
    if (ok?.kind === 'report') out.push({ kind: 'report', text: m[1], href: m[2].trim(), file: ok.file })
    else if (ok?.kind === 'picture') out.push({ kind: 'picture', text: m[1], href: m[2].trim() })
    else if (ok?.kind === 'plan') out.push({ kind: 'plan', text: m[1], href: m[2].trim(), plan: ok.plan })
    else if (ok) out.push({ kind: 'link', text: m[1], href: m[2].trim() })
    else push(m[1])
    last = m.index + m[0].length
  }
  push(text.slice(last))
  return out.length ? out : [{ kind: 'text', text }]
}

// ---- the audit sweep's alerts (2026-11-03) -----------------------------------------------

/** The page's left-column switch. */
export type OwenAiTab = 'chats' | 'alerts' | 'proposals' | 'reports'

export type Severity = 'urgent' | 'today' | 'watch'
export const SEVERITIES: readonly Severity[] = ['urgent', 'today', 'watch']
export const SEVERITY_LABEL: Record<Severity, string> = { urgent: 'Urgent', today: 'Today', watch: 'Watch' }

/** Urgent / Today / Watch, in the server's order within each. Empty groups are left out;
    an unknown severity is shown as Watch rather than dropped. */
export function groupAlerts<T extends { severity: string }>(alerts: T[]): { severity: Severity; alerts: T[] }[] {
  const of = (s: string): Severity => (SEVERITIES as readonly string[]).includes(s) ? s as Severity : 'watch'
  return SEVERITIES.map((severity) => ({ severity, alerts: alerts.filter((a) => of(a.severity) === severity) }))
    .filter((g) => g.alerts.length > 0)
}

/** The number on the Alerts tab: what needs doing today or sooner. Red when anything is urgent. */
export function alertsBadge(c: { urgent?: number; today?: number } | null | undefined): { n: number; red: boolean } {
  const urgent = c?.urgent ?? 0
  return { n: urgent + (c?.today ?? 0), red: urgent > 0 }
}

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/** "just now", "3 h ago", "yesterday", "Mon", "Oct 12" — for "since …" and closed times. */
export function relativeDay(iso: string | null | undefined, now: number = Date.now()): string {
  const t = time(iso)
  if (!t) return ''
  const mins = Math.floor((now - t) / 60000)
  if (mins < 1) return 'just now'
  if (mins < 60) return `${mins} min ago`
  const d = new Date(t)
  const startOfToday = new Date(now); startOfToday.setHours(0, 0, 0, 0)
  if (t >= startOfToday.getTime()) return `${Math.floor(mins / 60)} h ago`
  const days = Math.ceil((startOfToday.getTime() - t) / 86400000)
  if (days <= 1) return 'yesterday'
  if (days < 7) return DAYS[d.getDay()]
  return `${MONTHS[d.getMonth()]} ${d.getDate()}`
}

/** A scheduled audit's machine prompt, as one small line: "Audit #801". */
export function auditPromptLabel(content: string): string {
  const m = /#\s*([\w-]+)/.exec(content ?? '')
  return m ? `Audit #${m[1]}` : 'Audit run'
}

// ---- proposal drafts (2026-11-09) --------------------------------------------------------

/** "$1,450" / "$725.50". */
export function usd(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const cents = Math.round(v * 100) % 100 !== 0
  return '$' + v.toLocaleString('en-US', { minimumFractionDigits: cents ? 2 : 0, maximumFractionDigits: 2 })
}

/** Where Approve will put it: "New draft" or "Fill DTR-150". */
export function proposalTarget(p: { target: string; target_number: string | null }): string {
  if (p.target.startsWith('replace:')) return `Change ${p.target_number ?? 'the draft'} in Zuper (its options are replaced)`
  if (p.target.startsWith('fill:')) return `Fill ${p.target_number ?? 'the empty draft'} (Zuper made it for this job)`
  return 'New draft in Zuper'
}

export const PROPOSAL_STATUS_LABEL: Record<string, string> = {
  pending: 'Waiting for you', approved: 'Approved', creating: 'Creating in Zuper…', created: 'Created in Zuper',
  rejected: 'Rejected', failed: 'Failed',
}

/** The scope HTML the server already sanitized, filtered once more: only bare <b> <i> <ul> <li>
    <p> <br> survive; any other tag (or one with attributes) is dropped, its text kept. */
export function safeScopeHtml(html: string | null | undefined): string {
  return (html ?? '').replace(/<(?!\/?(?:b|i|ul|li|p)>|br\s*\/?>)[^>]*>?/gi, '')
}

/** The route plan an answer is about (2026-11-19): the LAST plan link in its text, else a
    plan_routes step whose result starts "Plan #N" (the step log keeps only 600 characters, so
    the id comes first). null when the answer has no plan. */
export function lastPlanId(content: string | null | undefined,
  steps: { tool: string; result?: unknown }[] = []): number | null {
  let found: number | null = null
  for (const s of linkSpans(content ?? '')) if (s.kind === 'plan') found = s.plan
  if (found !== null) return found
  for (const s of steps) {
    if (s.tool !== 'plan_routes') continue
    const m = typeof s.result === 'string' ? /^Plan #(\d{1,9}) saved/.exec(s.result) : null
    if (m) found = Number(m[1])
  }
  return found
}

// ---- Zuper change lists (2026-11-21, app/owen_ai/changes.py) --------------------------------

type ChangeSetLike = { id: number; status: string; proposed_message_id: number | null }
type MessageIdLike = { id: number; role: string }

/** Where each change list is drawn: under the first answer written after the message it was
 *  proposed under (that answer is the one that listed it). A list whose answer is not there yet
 *  goes under the last message (key -1). */
export function changeSetPlacement<T extends ChangeSetLike>(messages: MessageIdLike[], sets: T[]): Map<number, T[]> {
  const out = new Map<number, T[]>()
  for (const s of sets) {
    const after = s.proposed_message_id ?? -Infinity
    const host = messages.find((m) => m.role === 'assistant' && m.id > after)
    const key = host ? host.id : -1
    out.set(key, [...(out.get(key) ?? []), s])
  }
  return out
}

/** The sentence at the top of a change list's card. */
export function changeSetHeadline(status: string): string {
  switch (status) {
    case 'pending': return 'Waiting for your OK — reply “do it”, or say which numbers'
    case 'applying': return 'Making the changes in Zuper…'
    case 'applied': return 'Done in Zuper'
    case 'partial': return 'Partly done in Zuper — see each line'
    case 'failed': return 'Not done in Zuper — see each line'
    case 'superseded': return 'Replaced by a newer list'
    case 'expired': return 'Expired — nothing was changed; ask again'
    default: return status
  }
}

/** One change's mark: what happened to it. */
export function changeMark(status: string): { mark: string; label: string; tone: 'ok' | 'bad' | 'muted' | 'wait' } {
  if (status === 'applied') return { mark: '✓', label: 'Done', tone: 'ok' }
  if (status === 'failed') return { mark: '✕', label: 'Failed', tone: 'bad' }
  if (status === 'skipped') return { mark: '↷', label: 'Skipped', tone: 'muted' }
  if (status === 'not_asked') return { mark: '–', label: 'Not done', tone: 'muted' }
  if (status === 'applying') return { mark: '…', label: 'Working', tone: 'wait' }
  return { mark: '•', label: 'Waiting', tone: 'wait' }
}

/** A message sent with pictures and no words reads "(pictures)" on the server: not shown. */
export function bubbleText(content: string, pictures: number): string {
  return pictures > 0 && content.trim() === '(pictures)' ? '' : content
}
