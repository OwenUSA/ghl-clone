import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { BLUE, INK, LINE, PAGE_BG } from '../components/ai/aiUi'
import { PageTabs } from '../components/PageTabs'
import { PhoneBack } from '../components/PhoneBack'
import {
  accountingAddNote, accountingAddPicture, accountingApprove, accountingCheck, accountingGet,
  accountingImport, accountingList, accountingReject, accountingRemoveInput, accountingSetFacts,
  type AccountingDetail,
} from '../lib/api'
import { useIsPhone } from '../lib/viewport'

const MUTED = 'rgb(102,112,133)'
const RED = 'rgb(180,35,24)'
const card: React.CSSProperties = { background: '#fff', border: `1px solid ${LINE}`, borderRadius: 8, padding: '12px 14px' }
const btn: React.CSSProperties = { height: 30, padding: '0 12px', borderRadius: 4, fontSize: 13, fontWeight: 500,
  border: `1px solid ${LINE}`, background: '#fff', color: INK }
const primary: React.CSSProperties = { ...btn, background: BLUE, borderColor: BLUE, color: '#fff' }
const input: React.CSSProperties = { border: `1px solid ${LINE}`, borderRadius: 4, padding: '5px 8px', fontSize: 13,
  color: INK, fontFamily: 'inherit', width: '100%' }
const heading: React.CSSProperties = { fontSize: 14, fontWeight: 600, color: INK, marginBottom: 8 }
const usd = (n: number) => n.toLocaleString('en-US', { style: 'currency', currency: 'USD' })

const STATE: Record<string, { label: string; fg: string; bg: string }> = {
  waiting: { label: 'Waiting', fg: MUTED, bg: 'rgb(242,244,247)' },
  reading: { label: 'Being read', fg: BLUE, bg: 'rgb(239,248,255)' },
  in_progress: { label: 'Job not finished', fg: MUTED, bg: 'rgb(242,244,247)' },
  question: { label: 'Needs an answer', fg: 'rgb(181,71,8)', bg: 'rgb(255,250,235)' },
  ready: { label: 'Ready to approve', fg: BLUE, bg: 'rgb(239,248,255)' },
  approved: { label: 'Approved, not in Zuper yet', fg: 'rgb(181,71,8)', bg: 'rgb(255,250,235)' },
  matches: { label: 'Matches Zuper', fg: 'rgb(2,122,72)', bg: 'rgb(236,253,243)' },
  excluded: { label: 'Do not touch', fg: MUTED, bg: 'rgb(242,244,247)' },
  error: { label: 'Could not be read', fg: RED, bg: 'rgb(254,243,242)' },
}
const PROOF: Record<string, string> = { quote: 'Proven', picture: 'From a picture: confirm it', none: 'Not proven',
  person: 'Set by a person' }
const HISTORY: Record<string, string> = { asked: 'Asked for a read', read: 'Read by Owen AI', corrected: 'Corrected',
  approved: 'Approved', rejected: 'Rejected', matched: 'Matched Zuper' }

function Chip({ state }: { state: string }) {
  const s = STATE[state] ?? { label: state, fg: MUTED, bg: 'rgb(242,244,247)' }
  return <span style={{ fontSize: 12, fontWeight: 600, color: s.fg, background: s.bg, borderRadius: 10,
    padding: '1px 8px', whiteSpace: 'nowrap' }}>{s.label}</span>
}

/**
 * Job accounting (2026-12-23, app/accounting): what each finished job's line items and technician pay
 * should be, the proof of every fact, and what differs in Zuper. Approving records the decision; this
 * page never writes to Zuper.
 */
export function AccountingPage() {
  const phone = useIsPhone()
  const qc = useQueryClient()
  const [show, setShow] = useState('todo')
  const [selected, setSelected] = useState<number | null>(null)
  const [number, setNumber] = useState('')
  const [importing, setImporting] = useState<{ file: File; text: string } | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const list = useQuery({ queryKey: ['accounting', show], queryFn: () => accountingList(show), refetchInterval: 20000 })
  const refresh = () => qc.invalidateQueries({ queryKey: ['accounting'] })
  const fail = (e: Error) => setMessage(e.message)
  const check = useMutation({ mutationFn: () => accountingCheck(number),
    onSuccess: (d) => { setMessage(null); setNumber(''); setSelected(d.id); refresh() }, onError: fail })
  const load = useMutation({ mutationFn: (v: { file: File; commit: boolean }) => accountingImport(v.file, v.commit),
    onSuccess: (r, v) => {
      if (r.saved) { setImporting(null); setMessage(`${r.new_or_changed} jobs updated from the file.`) }
      else setImporting({ file: v.file, text: `${r.jobs} jobs in the file, ${r.new_or_changed} new or changed.` })
    }, onError: fail })
  const c = list.data?.counts
  const tabs = [['todo', 'To review'], ['approved', 'Approved'], ['matches', 'Matches Zuper'], ['open', 'Not finished'], ['all', 'All']]
  return (
    <div className="flex min-w-0 flex-1 flex-col" style={{ height: '100%', overflow: 'hidden', backgroundColor: PAGE_BG }}>
      <PageTabs title="Job accounting" label="Job accounting" active={show}
        tabs={tabs.map(([key, label]) => ({ key, label: c?.[key] ? `${label} (${c[key]})` : label, onSelect: () => setShow(key) }))} />
      <div style={{ padding: phone ? '8px 12px' : '8px 20px', display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center',
        borderBottom: `1px solid ${LINE}`, background: '#fff', fontSize: 13, color: MUTED }}>
        <form style={{ display: 'flex', gap: 8 }} onSubmit={(e) => { e.preventDefault(); check.mutate() }}>
          <input aria-label="Zuper job number" placeholder="Job number, like 863" style={{ ...input, width: 170 }}
            value={number} onChange={(e) => setNumber(e.target.value)} />
          <button type="submit" style={primary} disabled={!number.trim() || check.isPending}>Check this job</button>
        </form>
        <button type="button" style={btn} disabled={load.isPending} onClick={() => fileRef.current?.click()}>Load the jobs file</button>
        <input ref={fileRef} type="file" accept=".md,.txt" hidden onChange={(e) => {
          const file = e.target.files?.[0]; e.target.value = ''
          if (file) load.mutate({ file, commit: false })
        }} />
        {importing && <>
          <span style={{ color: INK }}>{importing.text}</span>
          <button type="button" style={primary} disabled={load.isPending}
            onClick={() => load.mutate({ file: importing.file, commit: true })}>Save them</button>
          <button type="button" style={btn} onClick={() => setImporting(null)}>Cancel</button>
        </>}
        {message && <span role="status" style={{ color: INK }}>{message}</span>}
        {list.data?.off && <span style={{ color: RED }}>{list.data.off}</span>}
        <span style={{ marginLeft: 'auto' }}>Nothing on this page changes Zuper.</span>
      </div>
      <div style={phone ? { flex: 1, minHeight: 0, overflowY: 'auto' }
        : { flex: 1, minHeight: 0, display: 'grid', gridTemplateColumns: 'minmax(260px, 340px) minmax(0, 1fr)' }}>
        {(!phone || selected == null) && (
          <div style={{ overflowY: 'auto', padding: 12, display: 'flex', flexDirection: 'column', gap: 6,
            borderRight: phone ? undefined : `1px solid ${LINE}` }}>
            {list.isError && <div role="alert" style={{ color: RED, fontSize: 13 }}>{(list.error as Error).message}</div>}
            {list.data && !list.data.jobs.length && <div style={{ color: MUTED, fontSize: 13 }}>Nothing here.</div>}
            {list.data?.jobs.map((j) => (
              <button key={j.id} type="button" onClick={() => setSelected(j.id)}
                style={{ ...card, textAlign: 'left', borderColor: selected === j.id ? BLUE : LINE }}>
                <div style={{ fontWeight: 600, color: INK, fontSize: 14 }}>#{j.job_number} {j.customer_name}</div>
                <div style={{ fontSize: 12, color: MUTED, margin: '2px 0 4px' }}>{j.board} · {j.stage}</div>
                <Chip state={j.state} />
              </button>
            ))}
          </div>
        )}
        {phone && selected != null && <PhoneBack label="Jobs" onBack={() => setSelected(null)} />}
        {selected != null ? <Detail key={selected} id={selected} situations={list.data?.situations ?? {}} />
          : !phone && <div style={{ padding: 16, color: MUTED, fontSize: 13 }}>Pick a job, or type a job number above.</div>}
      </div>
    </div>
  )
}

function Detail({ id, situations }: { id: number; situations: Record<string, string> }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['accounting-job', id], queryFn: () => accountingGet(id), refetchInterval: 15000 })
  const [error, setError] = useState<string | null>(null)
  const [reason, setReason] = useState<string | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const act = useMutation({ mutationFn: (fn: () => Promise<unknown>) => fn(),
    onSuccess: () => { setError(null); setEditing(null); setReason(null)
      qc.invalidateQueries({ queryKey: ['accounting-job', id] }); qc.invalidateQueries({ queryKey: ['accounting'] }) },
    onError: (e: Error) => setError(e.message) })
  if (q.isError) return <div role="alert" style={{ padding: 16, color: RED, fontSize: 13 }}>{(q.error as Error).message}</div>
  if (!q.data) return <div style={{ padding: 16, color: MUTED, fontSize: 13 }}>Loading…</div>
  const d = q.data
  const save = (name: string, value: unknown) => act.mutate(() => accountingSetFacts(id, { [name]: value }))
  return (
    <div style={{ overflowY: 'auto', padding: 16, display: 'flex', flexDirection: 'column', gap: 12, fontSize: 13, color: INK }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <span style={{ fontSize: 18, fontWeight: 600 }}>#{d.job_number} {d.customer_name}</span><Chip state={d.state} />
        <button type="button" style={{ ...btn, marginLeft: 'auto' }} disabled={act.isPending || !d.job_number}
          onClick={() => act.mutate(() => accountingCheck(d.job_number ?? ''))}>Read it again</button>
      </div>
      {(error || d.error) && <div role="alert" style={{ color: RED }}>{error ?? d.error}</div>}
      {d.question_list.length > 0 && (
        <div style={{ ...card, borderColor: 'rgb(254,200,75)' }}>
          <div style={heading}>Needs your answer</div>
          {d.question_list.map((x) => (
            <div key={`${x.fact}${x.text}`} style={{ display: 'flex', gap: 8, alignItems: 'center', padding: '4px 0' }}>
              <span style={{ flex: 1 }}>{x.text}</span>
              {x.fact && <button type="button" style={btn} onClick={() => setEditing(x.fact)}>Answer</button>}
            </div>
          ))}
        </div>
      )}
      {d.expected && d.state !== 'in_progress' && (
        <div style={card}>
          <div style={heading}>{d.difference_list.length ? 'What should change in Zuper' : d.question_list.length ? 'Not worked out yet' : 'Zuper is right'}</div>
          {d.question_list.length > 0 && (
            <div style={{ color: MUTED, marginBottom: 6 }}>Not final until the questions above are answered. Do not change Zuper from this yet.</div>)}
          <ul style={{ margin: 0, paddingLeft: 18, listStyle: 'disc' }}>{d.difference_list.map((x) => <li key={x.text}>{x.text}</li>)}</ul>
          <Compare d={d} />
          {d.state === 'ready' && reason == null && (
            <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
              <button type="button" style={primary} disabled={act.isPending}
                onClick={() => act.mutate(() => accountingApprove(id, d.seen))}>Approve</button>
              <button type="button" style={btn} onClick={() => setReason('')}>Something is wrong</button>
            </div>
          )}
          {reason != null && (
            <form style={{ display: 'flex', gap: 8, marginTop: 12 }}
              onSubmit={(e) => { e.preventDefault(); act.mutate(() => accountingReject(id, reason)) }}>
              <input aria-label="What is wrong" autoFocus placeholder="What is wrong? Owen AI reads this next time." style={input}
                value={reason} onChange={(e) => setReason(e.target.value)} />
              <button type="submit" style={primary} disabled={!reason.trim() || act.isPending}>Send</button>
              <button type="button" style={btn} onClick={() => setReason(null)}>Cancel</button>
            </form>
          )}
          {d.approved_by && d.state === 'approved' && (
            <div style={{ color: MUTED, marginTop: 8 }}>Approved by {d.approved_by}. Enter it in Zuper; this turns to "Matches Zuper" within about an hour.</div>)}
        </div>
      )}
      <div style={card}>
        <div style={heading}>Facts and proof</div>
        {d.facts.map((f) => (
          <div key={f.name} style={{ borderTop: `1px solid ${LINE}`, padding: '7px 0' }}>
            <div style={{ display: 'flex', gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
              <span style={{ width: 170, color: MUTED }}>{f.label}</span>
              <strong>{f.shown ?? 'Not known'}</strong>
              {f.proof && <span style={{ fontSize: 12, color: f.proof === 'quote' || f.proof === 'person' ? 'rgb(2,122,72)' : RED }}>{PROOF[f.proof]}</span>}
              <button type="button" style={{ marginLeft: 'auto', color: BLUE, fontSize: 12 }}
                onClick={() => setEditing(editing === f.name ? null : f.name)}>{editing === f.name ? 'Close' : 'Change'}</button>
            </div>
            {f.quote && <div style={{ color: MUTED, marginTop: 3 }}>“{f.quote}” {f.source && <span>({f.source})</span>}</div>}
            {editing === f.name && (
              <FactForm name={f.name} value={f.value} situations={situations} busy={act.isPending} onSave={(v) => save(f.name, v)}
                onClear={f.proof === 'person' ? () => save(f.name, null) : undefined} />)}
          </div>
        ))}
      </div>
      {d.summary && <div style={card}><div style={heading}>What Owen AI understood</div>
        <div style={{ whiteSpace: 'pre-wrap' }}>{d.summary}</div></div>}
      <Loaded d={d} busy={act.isPending} run={(fn) => act.mutate(fn)} />
      {d.read_at && <div style={card}>
        <div style={{ display: 'flex', alignItems: 'center' }}><div style={heading}>Private note for the Zuper job</div>
          <button type="button" style={{ ...btn, marginLeft: 'auto' }}
            onClick={() => navigator.clipboard.writeText(d.note).catch(() => setError('The note could not be copied.'))}>Copy</button></div>
        <div style={{ whiteSpace: 'pre-wrap', color: MUTED }}>{d.note}</div>
      </div>}
      <div style={{ color: MUTED, fontSize: 12 }}>
        {d.history.map((h) => <div key={h.id}>{h.at && new Date(h.at).toLocaleString()} · {HISTORY[h.kind] ?? h.kind}{h.by && ` by ${h.by}`}{h.reason && `: ${h.reason}`}</div>)}
      </div>
    </div>
  )
}

function Compare({ d }: { d: AccountingDetail }) {
  const box = (title: string, lines: { name: string; qty: number; price: number }[],
    pay: { technician: string; amount: number; why?: string }[]) => (
    <div>
      <div style={{ color: MUTED, marginBottom: 4 }}>{title}</div>
      {!lines.length && !pay.length && <div>Nothing</div>}
      {lines.map((l, i) => <div key={i}>{l.name}: {l.qty === 1 ? '' : `${l.qty} × `}{usd(l.price)}</div>)}
      {pay.map((c, i) => <div key={i}>{c.technician}: {usd(c.amount)}{c.why && <span style={{ color: MUTED }}> ({c.why})</span>}</div>)}
    </div>
  )
  return <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 16, marginTop: 10,
    fontVariantNumeric: 'tabular-nums' }}>
    {box('In Zuper now', d.zuper.lines, d.zuper.commissions)}
    {box(d.question_list.length ? 'By the rules so far' : 'By the rules', d.expected?.lines ?? [], d.expected?.commissions ?? [])}
  </div>
}

function FactForm({ name, value, situations, busy, onSave, onClear }: { name: string; value: unknown
  situations: Record<string, string>; busy: boolean; onSave: (v: unknown) => void; onClear?: () => void }) {
  const who = name === 'agreed_pay' || name === 'jobs_that_day' ? 'technician' : name === 'extras' ? 'name' : null
  const num = name === 'jobs_that_day' ? 'jobs' : 'amount'
  const pay = Array.isArray(value) && who
    ? (value as Record<string, string | number>[]).map((a) => `${a[who]} ${a[num]}`).join(', ') : null
  const [text, setText] = useState(pay ?? (Array.isArray(value) ? value.join(', ') : value == null ? '' : String(value)))
  const choices = name === 'situation' ? Object.entries(situations)
    : name === 'option' ? ['GOOD', 'BETTER', 'BEST'].map((o) => [o, o]) : null
  const submit = () => {
    if (!who) return onSave(text)
    onSave(text.split(',').map((part) => {
      const m = part.trim().match(/^(.*?)\s*\$?([\d.]+)$/)
      return { [who]: m?.[1] ?? part.trim(), [num]: m?.[2] ?? null }
    }))
  }
  const hint = name === 'agreed_pay' ? 'Quinton 950, Santos 300' : name === 'extras' ? 'Plywood Replacement 1200'
    : name === 'jobs_that_day' ? 'Rodolfo 2' : name.endsWith('_by') ? 'Antonio, Marx' : ''
  return (
    <form style={{ display: 'flex', gap: 8, marginTop: 6, maxWidth: 520 }} onSubmit={(e) => { e.preventDefault(); submit() }}>
      {choices ? (
        <select aria-label="Value" autoFocus style={input} value={text} onChange={(e) => setText(e.target.value)}>
          <option value="">Choose…</option>{choices.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
      ) : <input aria-label="Value" autoFocus style={input} type={name.endsWith('_on') ? 'date' : 'text'} placeholder={hint}
        value={text} onChange={(e) => setText(e.target.value)} />}
      <button type="submit" style={primary} disabled={busy || !text.trim()}>Save</button>
      {onClear && <button type="button" style={btn} disabled={busy} onClick={onClear}>Use Owen AI's</button>}
    </form>
  )
}

function Loaded({ d, busy, run }: { d: AccountingDetail; busy: boolean; run: (fn: () => Promise<unknown>) => void }) {
  const [text, setText] = useState('')
  const pictureRef = useRef<HTMLInputElement>(null)
  const job = d.job_number ?? ''
  return (
    <div style={card}>
      <div style={heading}>Information you loaded</div>
      {d.inputs.map((i) => (
        <div key={i.id} style={{ display: 'flex', gap: 8, borderTop: `1px solid ${LINE}`, padding: '7px 0' }}>
          {i.url && <a href={i.url} target="_blank" rel="noreferrer"><img src={i.url} alt={i.text ?? 'Loaded picture'}
            style={{ width: 72, height: 72, objectFit: 'cover', borderRadius: 4 }} /></a>}
          <span style={{ flex: 1, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{i.text}</span>
          <button type="button" style={{ color: RED, fontSize: 12 }} disabled={busy}
            onClick={() => run(() => accountingRemoveInput(i.id))}>Remove</button>
        </div>
      ))}
      <textarea aria-label="Information about this job" rows={2} style={{ ...input, marginTop: 6 }} value={text}
        placeholder="What was agreed, parts and prices, who did the work…" onChange={(e) => setText(e.target.value)} />
      <div style={{ display: 'flex', gap: 8, marginTop: 6 }}>
        <button type="button" style={primary} disabled={busy || !text.trim()}
          onClick={() => run(async () => { await accountingAddNote(job, text); setText('') })}>Add note</button>
        <button type="button" style={btn} disabled={busy} onClick={() => pictureRef.current?.click()}>Add picture</button>
        <input ref={pictureRef} type="file" accept="image/*" hidden onChange={(e) => {
          const file = e.target.files?.[0]; e.target.value = ''
          if (file) run(async () => { await accountingAddPicture(job, text, file); setText('') })
        }} />
        <span style={{ color: MUTED, alignSelf: 'center' }}>Then press "Read it again".</span>
      </div>
    </div>
  )
}
