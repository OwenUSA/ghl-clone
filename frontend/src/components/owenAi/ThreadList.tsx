import { useState } from 'react'
import type { OwenAiAlertSeverity, OwenAiThread } from '../../lib/api'
import { SEVERITIES, SEVERITY_LABEL, DAILY_SHOWN, alertsBadge, groupThreads, jobNumber, shownThreads, subChats, type OwenAiTab } from '../../lib/owenAi'
import { BLUE, INK, LINE, MUTED, RED, SEVERITY_COLORS, SIDEBAR_BG, chipBtn } from './tokens'

/**
 * The left column: Chats | Alerts on top (2026-11-03); under Chats, Today / Job… / New chat, then
 * every open conversation grouped Daily / Jobs / Other / Audits, newest first (Daily: the five newest
 * days, the rest behind "Show older"). Under Alerts, the
 * open counts per severity (the alerts themselves fill the right side). On a narrow screen it is a drawer over the chat (like the Dispatch
 * assistant's chat list).
 */
export function ThreadList({ threads, loading, error, activeId, onOpen, onToday, onJob, onNew, onArchive,
  opening, problem, narrow, onClose, tab, onTab, openCounts, pendingProposals = 0 }: {
  threads: OwenAiThread[]; loading: boolean; error: string | null; activeId: number | null
  onOpen: (id: number) => void; onToday: () => void; onJob: (jobNumber: string) => void; onNew: () => void
  onArchive: (id: number) => void; opening: boolean; problem: string | null
  narrow: boolean; onClose: () => void
  tab: OwenAiTab; onTab: (t: OwenAiTab) => void
  openCounts: Record<OwenAiAlertSeverity, number> | undefined
  /** Proposal drafts waiting for the owner (2026-11-09). */
  pendingProposals?: number
}) {
  const [jobOpen, setJobOpen] = useState(false)
  const [job, setJob] = useState('')
  const [olderDaily, setOlderDaily] = useState(false)
  const submitJob = () => {
    const n = jobNumber(job)
    if (!n) return
    onJob(n)
    setJob('')
    setJobOpen(false)
  }
  const groups = groupThreads(threads)
  const kids = subChats(threads)
  const badge = alertsBadge(openCounts)
  return (
    <aside aria-label="Owen AI conversations" style={{ width: narrow ? 'min(320px, 88%)' : 260, flexShrink: 0,
      background: SIDEBAR_BG,
      borderRight: `1px solid ${LINE}`, display: 'flex', flexDirection: 'column', minHeight: 0,
      ...(narrow ? { position: 'absolute', top: 0, bottom: 0, left: 0, zIndex: 20,
        boxShadow: '4px 0 20px rgba(16,24,40,0.12)' } : {}) }}>
      <div style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 6 }}>
        {narrow && (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span style={{ fontSize: 13, fontWeight: 600, color: INK }}>Owen AI</span>
            <button type="button" onClick={onClose} aria-label="Close conversations"
              style={{ ...chipBtn, borderRadius: 10 }}>Close</button>
          </div>
        )}
        <div role="tablist" aria-label="Owen AI view" style={{ display: 'flex', padding: 2, borderRadius: 10,
          background: 'rgb(228,231,236)', marginBottom: 4 }}>
          <button type="button" role="tab" aria-selected={tab === 'chats'} onClick={() => onTab('chats')}
            style={tabBtn(tab === 'chats')}>Chats</button>
          <button type="button" role="tab" aria-selected={tab === 'alerts'} onClick={() => onTab('alerts')}
            aria-label={badge.n ? `Alerts: ${badge.n} open for today or sooner` : 'Alerts'}
            style={tabBtn(tab === 'alerts')}>
            Alerts
            {badge.n > 0 && (
              <CountBadge n={badge.n} color={badge.red ? '#fff' : 'rgb(181,71,8)'}
                background={badge.red ? 'rgb(240,68,56)' : 'rgb(254,240,199)'} />
            )}
          </button>
          <button type="button" role="tab" aria-selected={tab === 'proposals'} onClick={() => onTab('proposals')}
            aria-label={pendingProposals ? `Proposals: ${pendingProposals} waiting for you` : 'Proposals'}
            style={tabBtn(tab === 'proposals')}>
            Proposals
            {pendingProposals > 0 && <CountBadge n={pendingProposals} color="#fff" background={BLUE} />}
          </button>
          <button type="button" role="tab" aria-selected={tab === 'reports'} onClick={() => onTab('reports')}
            style={tabBtn(tab === 'reports')}>Reports</button>
        </div>
        {tab === 'reports' ? (
          <div style={{ fontSize: 12, color: MUTED, padding: '4px 2px' }}>
            After-inspection reports Owen AI made. Change anything in them here, or ask Owen AI in a chat;
            every save is a new version you can go back to. Never sent to the customer from here.</div>
        ) : tab === 'proposals' ? (
          <div style={{ fontSize: 12, color: MUTED, padding: '4px 2px' }}>
            Good / Better / Best proposals Owen AI prepared. Approve creates one in Zuper as a draft — never
            sent to the customer. Reject tells Owen AI why.</div>
        ) : tab === 'alerts' ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, padding: '4px 2px' }}>
            {SEVERITIES.map((sv) => (
              <div key={sv} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: INK }}>
                <span aria-hidden="true" style={{ width: 8, height: 8, borderRadius: 4,
                  background: SEVERITY_COLORS[sv].dot }} />
                <span style={{ flex: 1 }}>{SEVERITY_LABEL[sv]}</span>
                <span style={{ fontVariantNumeric: 'tabular-nums', color: MUTED }}>{openCounts?.[sv] ?? 0} open</span>
              </div>
            ))}
            <div style={{ fontSize: 12, color: MUTED, marginTop: 6 }}>
              Found by the scheduled audit. An alert closes when the next audit sees it fixed, or when you
              dismiss it.</div>
          </div>
        ) : (<>
        <div style={{ display: 'flex', gap: 6 }}>
          <button type="button" onClick={onToday} disabled={opening} className="hover:bg-[rgb(249,250,251)]"
            style={startBtn}>Today</button>
          <button type="button" onClick={() => setJobOpen(!jobOpen)} disabled={opening}
            aria-expanded={jobOpen} className="hover:bg-[rgb(249,250,251)]" style={startBtn}>Job…</button>
          <button type="button" onClick={onNew} disabled={opening} className="hover:bg-[rgb(249,250,251)]"
            style={startBtn}>New chat</button>
        </div>
        {jobOpen && (
          <form onSubmit={(e) => { e.preventDefault(); submitJob() }} style={{ display: 'flex', gap: 6 }}>
            <input autoFocus value={job} onChange={(e) => setJob(e.target.value)} placeholder="Job number, e.g. 1234"
              aria-label="Job number" inputMode="numeric" maxLength={41}
              onKeyDown={(e) => { if (e.key === 'Escape') setJobOpen(false) }}
              style={{ flex: 1, minWidth: 0, fontSize: 13, color: INK, border: `1px solid ${BLUE}`, borderRadius: 8,
                padding: '6px 8px', outline: 'none', background: '#fff' }} />
            <button type="submit" disabled={!jobNumber(job) || opening}
              style={{ fontSize: 12, color: '#fff', background: jobNumber(job) ? BLUE : 'rgb(152,162,179)',
                borderRadius: 8, padding: '0 10px' }}>Open</button>
          </form>
        )}
        </>)}
        {problem && <div role="alert" style={{ color: RED, fontSize: 12 }}>{problem}</div>}
      </div>
      {tab === 'chats' && <div style={{ flex: 1, overflowY: 'auto', padding: '0 8px 8px' }}>
        {loading && <div style={{ color: MUTED, fontSize: 12, padding: '4px 8px' }}>Loading…</div>}
        {error && <div style={{ color: RED, fontSize: 12, padding: '4px 8px' }}>Could not load conversations: {error}</div>}
        {!loading && !error && threads.length === 0 && (
          <div style={{ color: MUTED, fontSize: 12, padding: '4px 8px' }}>Your conversations will appear here.</div>
        )}
        {groups.map((g) => {
          const { shown, hidden } = g.group === 'Daily' ? shownThreads(g.threads, olderDaily, activeId)
            : { shown: g.threads, hidden: 0 }
          const canFold = g.group === 'Daily' && (hidden > 0 || olderDaily) && g.threads.length > DAILY_SHOWN
          return (
          <div key={g.group} style={{ marginTop: 10 }}>
            <div style={{ fontSize: 11, fontWeight: 600, color: MUTED, padding: '0 8px 4px',
              textTransform: 'uppercase', letterSpacing: 0.4 }}>{g.group}</div>
            {shown.flatMap((p) => [p, ...(kids.get(p.id) ?? [])]).map((t) => {
              const active = t.id === activeId
              const sub = t.parent_id != null && kids.has(t.parent_id)
              const n = kids.get(t.id)?.length ?? 0
              return (
                <div key={t.id} className="group" style={{ position: 'relative', margin: '1px 0',
                  marginLeft: sub ? 14 : 0, borderLeft: sub ? `2px solid ${LINE}` : undefined }}>
                  <button type="button" onClick={() => onOpen(t.id)} title={t.title}
                    aria-current={active ? 'true' : undefined}
                    className={active ? '' : 'hover:bg-[rgb(234,236,240)]'}
                    style={{ width: '100%', textAlign: 'left', borderRadius: 8,
                      padding: narrow ? '11px 38px 11px 10px' : '7px 30px 7px 10px',
                      background: active ? 'rgb(228,231,236)' : 'transparent', display: 'flex',
                      alignItems: 'center', gap: 6 }}>
                    {t.busy && <span className="owen-ai-pulse" aria-label="Working" title="Owen AI is working"
                      style={{ width: 7, height: 7, borderRadius: 4, background: BLUE, flexShrink: 0 }} />}
                    <span style={{ fontSize: narrow ? (sub ? 13 : 15) : (sub ? 12 : 13), color: sub ? MUTED : INK,
                      fontWeight: active ? 500 : 400,
                      minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {t.title || 'New chat'}</span>
                    {n > 0 && <span title={`${n} sub-chats`} style={{ fontSize: 11, color: MUTED, flexShrink: 0 }}>
                      {n} sub</span>}
                  </button>
                  <button type="button" aria-label={`Archive ${t.title}`} title="Archive"
                    onClick={(e) => { e.stopPropagation(); onArchive(t.id) }}
                    className={active || narrow ? '' : 'opacity-0 group-hover:opacity-100 focus:opacity-100'}
                    style={{ position: 'absolute', right: 4, top: narrow ? 5 : 5, width: narrow ? 34 : 24,
                      height: narrow ? 34 : 24, borderRadius: 6,
                      color: MUTED, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                    <svg width={14} height={14} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}
                      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <rect x="3" y="4" width="18" height="5" rx="1" /><path d="M5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9M10 13h4" />
                    </svg>
                  </button>
                </div>
              )
            })}
            {canFold && (
              <button type="button" onClick={() => setOlderDaily(!olderDaily)} aria-expanded={olderDaily}
                className="hover:bg-[rgb(234,236,240)]"
                style={{ width: '100%', textAlign: 'left', borderRadius: 8, padding: '6px 10px', fontSize: 12,
                  color: MUTED, display: 'flex', alignItems: 'center', gap: 6 }}>
                <svg width={12} height={12} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}
                  strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"
                  style={{ transform: olderDaily ? 'rotate(180deg)' : undefined }}>
                  <path d="M6 9l6 6 6-6" />
                </svg>
                {olderDaily ? 'Show fewer' : `Show older (${hidden})`}
              </button>
            )}
          </div>
          )
        })}
      </div>}
    </aside>
  )
}

const startBtn: React.CSSProperties = { flex: 1, textAlign: 'center', fontSize: 13, fontWeight: 500, color: INK,
  border: `1px solid ${LINE}`, borderRadius: 10, padding: '7px 6px', background: '#fff', whiteSpace: 'nowrap' }

// Four tabs share a 232 px bar, so a count must not take width: it sits on the tab's top-right
// corner (a count beside the word pushed "Reports" out of the bar, 2026-11-13).
function CountBadge({ n, color, background }: { n: number; color: string; background: string }) {
  return (
    <span aria-hidden="true" style={{ position: 'absolute', top: -5, right: -3, minWidth: 16, height: 16,
      padding: '0 4px', borderRadius: 8, fontSize: 10, fontWeight: 600, lineHeight: '16px', textAlign: 'center',
      boxSizing: 'border-box', color, background, boxShadow: '0 0 0 2px rgb(228,231,236)', pointerEvents: 'none' }}>
      {n > 99 ? '99+' : n}</span>
  )
}

const tabBtn = (on: boolean): React.CSSProperties => ({ flex: '1 1 0', minWidth: 0, position: 'relative',
  display: 'flex', alignItems: 'center', whiteSpace: 'nowrap',
  justifyContent: 'center', fontSize: 13, fontWeight: 500, color: on ? INK : MUTED, borderRadius: 8, padding: '5px 4px',
  background: on ? '#fff' : 'transparent', boxShadow: on ? '0 1px 2px rgba(16,24,40,0.08)' : undefined })
