/**
 * AI Agents → Calls (2026-12-18): the words the list uses. Import-free, so it runs under node
 * (backend/tests/test_ai_calls.py). The list itself is `GET /api/ai/calls` (app/ai/calls.py).
 */

/** The outcome filter, in the server's words (`calls.OUTCOMES`), labelled as the thread labels
    them (components/AiCallRecord.tsx). `request` is "the agent passed a change request on". */
export const OUTCOME_FILTERS: { value: string; label: string }[] = [
  { value: 'transfer', label: 'Handed to a person' },
  { value: 'end_call', label: 'Ended by the agent' },
  { value: 'default', label: 'Caller hung up' },
  { value: 'request', label: 'Change requested' },
  { value: 'failed', label: 'Agent could not take it' },
  { value: 'taken_over', label: 'Taken over by staff' },
]

/** "1:35" / "12:04" / "1:02:10"; "—" when unknown. */
export function durationLabel(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return '—'
  const s = Math.round(seconds)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = String(s % 60).padStart(2, '0')
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}

/** "+17865550199" → "(786) 555-0199"; anything else as it came. */
export function phoneLabel(phone: string | null | undefined): string {
  const digits = (phone ?? '').replace(/\D/g, '')
  const ten = digits.length === 11 && digits.startsWith('1') ? digits.slice(1) : digits
  if (ten.length !== 10) return (phone ?? '').trim()
  return `(${ten.slice(0, 3)}) ${ten.slice(3, 6)}-${ten.slice(6)}`
}

/** Who called: the contact's name; else the name the agent wrote down, marked as such;
    else the number. A capture is what the caller SAID, not a customer record. */
export function callerLabel(row: {
  caller_name?: string | null
  caller_phone?: string | null
  ai_call?: { captured?: Record<string, unknown> | null } | null
}): { name: string; sub: string } {
  const phone = phoneLabel(row.caller_phone)
  const name = (row.caller_name ?? '').trim()
  if (name) return { name, sub: phone }
  const said = String(row.ai_call?.captured?.name ?? '').trim()
  if (said) return { name: `${said} (said on the call)`, sub: phone }
  return { name: phone || 'Unknown number', sub: 'New caller' }
}

/** The header line: "34 calls · 51 min · $3.18". The cost names how many calls it covers
    when Retell did not report one for every call — a total that silently skipped calls
    would read as the whole cost. */
export function totalsLabel(t: {
  calls: number; seconds: number; cost_cents: number | null; cost_known: number
}): string {
  const parts = [`${t.calls} call${t.calls === 1 ? '' : 's'}`]
  if (t.calls > 0) parts.push(`${Math.round(t.seconds / 60)} min`)
  if (t.cost_cents != null) {
    const cost = `$${(t.cost_cents / 100).toFixed(2)}`
    parts.push(t.cost_known < t.calls ? `${cost} (${t.cost_known} of ${t.calls} calls priced)` : cost)
  }
  return parts.join(' · ')
}
