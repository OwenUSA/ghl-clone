import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { aiCalls, type AiCallRow } from '../../lib/api'
import type { Me } from '../../lib/auth'
import { canOpenAiAgents } from '../../lib/aiAgents'
import { OUTCOME_FILTERS, callerLabel, durationLabel, totalsLabel } from '../../lib/aiCalls'
import { whenLabel } from '../../lib/accountTime'
import { hasRecording } from '../../lib/callPlayer'
import { canOpenRecords, openRecord } from '../../lib/openRecord'
import { AiCallRecord } from '../AiCallRecord'
import { CallRecordingPlayer } from '../CallRecordingPlayer'
import { BLUE, Empty, FAINT, INK, INPUT, LINE, MUTED, PageHeader, TableCard, smallButton, textButton } from './aiUi'

/**
 * Calls (2026-12-18): every call a voice agent answered, newest first, from every thread —
 * contacts and numbers no contact holds alike (`GET /api/ai/calls`, app/ai/calls.py). Each row
 * plays the recording with the thread's own player, shows Retell's summary, and opens the full
 * record (`AiCallRecord`, the transcript) or the customer's conversation. Reads only.
 */
export function CallsTab({ user }: { user: Me }) {
  const [agent, setAgent] = useState('')
  const [outcome, setOutcome] = useState('')
  const [since, setSince] = useState('')
  const [until, setUntil] = useState('')
  const [typed, setTyped] = useState('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState<string | null>(null)
  const [recorded, setRecorded] = useState(true)
  const [playNext, setPlayNext] = useState(true)
  // The row to start by itself; 'first' = the first row of the page being opened.
  const [auto, setAuto] = useState<string | null>(null)

  // Search as you type, without a request per keystroke.
  useEffect(() => {
    const t = setTimeout(() => { setQ(typed.trim()); setPage(1); setAuto(null) }, 350)
    return () => clearTimeout(t)
  }, [typed])

  const calls = useQuery({
    queryKey: ['ai-calls', agent, outcome, since, until, q, recorded, page],
    queryFn: () => aiCalls({ agent, outcome, since, until, q, recorded, page, page_size: 25 }),
    refetchInterval: 30000,
  })
  if (!canOpenAiAgents(user)) return null
  const data = calls.data
  const filter: React.CSSProperties = { ...INPUT, marginTop: 0, height: 30, fontSize: 13, width: 'auto' }
  const reset = <T,>(set: (v: T) => void) => (v: T) => { set(v); setPage(1); setAuto(null) }
  const playable = (data?.items ?? []).filter(hasRecording)
  const autoKey = auto === 'first' ? playable[0]?.key : auto
  const goTo = (p: number) => { setAuto(null); setPage(p) }

  /** One recording finished: start the next one down, turning the page when needed. */
  const ended = (key: string) => {
    if (!playNext) { setAuto(null); return }
    const i = playable.findIndex((r) => r.key === key)
    if (i >= 0 && i + 1 < playable.length) setAuto(playable[i + 1].key)
    else if (data && page < data.pages) { setAuto('first'); setPage(page + 1) }
    else setAuto(null)
  }

  return (
    <div className="min-h-0 flex-1 overflow-auto" style={{ padding: '18px 13px 24px' }}>
      <PageHeader title="Calls"
        subtitle="Every call an AI agent answered, newest first. Play it, read Retell's summary and the transcript, or open the customer's conversation." />
      <TableCard toolbar={
        <>
          <select aria-label="Agent" value={agent} onChange={(e) => reset(setAgent)(e.target.value)} style={filter}>
            <option value="">All agents</option>
            {(data?.agents ?? []).map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
          <select aria-label="Outcome" value={outcome} onChange={(e) => reset(setOutcome)(e.target.value)} style={filter}>
            <option value="">All outcomes</option>
            {OUTCOME_FILTERS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
          <label className="flex items-center gap-4" style={{ fontSize: 13, color: MUTED }}>
            From <input type="date" aria-label="From" value={since} onChange={(e) => reset(setSince)(e.target.value)} style={filter} />
          </label>
          <label className="flex items-center gap-4" style={{ fontSize: 13, color: MUTED }}>
            To <input type="date" aria-label="To" value={until} onChange={(e) => reset(setUntil)(e.target.value)} style={filter} />
          </label>
          <input type="search" aria-label="Search calls" placeholder="Search transcripts, names, numbers"
            value={typed} onChange={(e) => setTyped(e.target.value)} style={{ ...filter, width: 240 }} />
          <label className="flex items-center gap-4" style={{ fontSize: 13, color: MUTED }}>
            <input type="checkbox" checked={recorded} onChange={(e) => reset(setRecorded)(e.target.checked)} style={{ accentColor: BLUE }} />
            Only Retell calls with a recording
          </label>
          <label className="flex items-center gap-4" style={{ fontSize: 13, color: MUTED }}>
            <input type="checkbox" checked={playNext} onChange={(e) => { setPlayNext(e.target.checked); setAuto(null) }} style={{ accentColor: BLUE }} />
            Play the next one automatically
          </label>
          {data && <span className="ml-auto" style={{ fontSize: 12, color: MUTED }}>{totalsLabel(data.totals)}</span>}
        </>
      } footer={data && data.pages > 1 ? (
        <div className="flex items-center justify-end gap-8" style={{ padding: '6px 8px', fontSize: 12 }}>
          <button type="button" disabled={page <= 1} onClick={() => goTo(page - 1)} style={{ ...smallButton, height: 24 }}>Previous</button>
          <span>Page {data.page} of {data.pages}</span>
          <button type="button" disabled={page >= data.pages} onClick={() => goTo(page + 1)} style={{ ...smallButton, height: 24 }}>Next</button>
        </div>
      ) : undefined}>
        {calls.isLoading ? <Empty>Loading…</Empty>
          : calls.isError ? <Empty>The calls could not be loaded. Try again in a moment.</Empty>
          : (data?.items ?? []).length === 0 ? <Empty>No AI-answered calls match.</Empty>
          : (
            <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
              {data!.items.map((row) => (
                <CallRow key={row.key} row={row} open={open === row.key}
                  autoStart={autoKey === row.key} onEnded={() => ended(row.key)}
                  onToggle={() => setOpen(open === row.key ? null : row.key)} />
              ))}
            </ul>
          )}
      </TableCard>
    </div>
  )
}

function CallRow({ row, open, autoStart, onEnded, onToggle }: {
  row: AiCallRow; open: boolean; autoStart: boolean; onEnded: () => void; onToggle: () => void
}) {
  const who = callerLabel(row)
  const summary = (row.ai_call?.summary ?? '').toString().trim()
  const threadId = Number(row.thread_key.slice(1))
  return (
    <li data-call={row.key} style={{ borderBottom: `1px solid ${LINE}`, padding: '12px 14px' }}>
      <div className="flex flex-wrap items-start gap-12">
        <div style={{ width: 150, flexShrink: 0 }}>
          <div style={{ fontSize: 13, color: INK, fontVariantNumeric: 'tabular-nums' }}>
            {whenLabel(new Date(row.occurred_at))}
          </div>
          <div style={{ fontSize: 12, color: FAINT }}>
            {durationLabel(row.duration_seconds)}{row.agent ? ` · ${row.agent}` : ''}
          </div>
        </div>
        <div style={{ minWidth: 180, flex: '1 1 220px' }}>
          <div style={{ fontSize: 14, color: INK, fontWeight: 500 }}>{who.name}</div>
          <div style={{ fontSize: 12, color: MUTED }}>{who.sub}</div>
          {summary && !open && (
            <div style={{ fontSize: 13, color: MUTED, marginTop: 4, lineHeight: '18px',
              display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
              {summary}
            </div>
          )}
        </div>
        <div style={{ flex: '0 1 340px', minWidth: 240 }}>
          {hasRecording(row)
            ? <CallRecordingPlayer src={row.recording_url as string} knownDuration={row.duration_seconds}
                autoStart={autoStart} onEnded={onEnded} />
            : <span style={{ fontSize: 12, color: FAINT }}>Recording not available yet</span>}
          <div className="flex flex-wrap items-center gap-12" style={{ marginTop: 4 }}>
            <button type="button" onClick={onToggle} aria-expanded={open}
              style={{ ...textButton, color: BLUE, fontSize: 12 }}>
              {open ? 'Hide details' : 'Details & transcript'}
            </button>
            {canOpenRecords() && Number.isFinite(threadId) && (
              <button type="button" onClick={() => openRecord('conversations', threadId, row.thread_key)}
                style={{ ...textButton, color: BLUE, fontSize: 12 }}>
                Open conversation
              </button>
            )}
          </div>
        </div>
      </div>
      {open && (
        <div className="md:ml-[162px]" style={{ marginTop: 8, maxWidth: 760 }}>
          <AiCallRecord call={row.ai_call} />
          {row.transcript ? (
            <div style={{ marginTop: 8 }}>
              <div style={{ color: MUTED, fontSize: 12, marginBottom: 2 }}>Transcript</div>
              <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, color: INK, lineHeight: '19px' }}>
                {row.transcript}
              </div>
            </div>
          ) : (
            <div style={{ marginTop: 8, fontSize: 12, color: FAINT }}>No transcript on this call.</div>
          )}
        </div>
      )}
    </li>
  )
}
