import { useEffect, useRef, useState } from 'react'
import { MicButton } from '../MicButton'
import { useIsPhone } from '../../lib/viewport'
import { owenAiUploadPicture } from '../../lib/api'
import type { OwenAiMessage, OwenAiStep, OwenAiThreadDetail, OwenAiUpload } from '../../lib/api'
import { auditPromptLabel, bubbleText, busySince, changeSetPlacement, elapsed, excerpt, lastPlanId, prettyJson, runFooter, threadBusy, toolsLabel } from '../../lib/owenAi'
import { PlanCard } from '../dispatch/PlanCard'
import { ChangeSetCard } from './ChangeSetCard'
import { Markdown } from './Markdown'
import { PictureZoom } from './PictureZoom'
import { BLUE, INK, LINE, MONO, MUTED, RED } from './tokens'

/** A picture in the composer: uploading, ready (kept on the server, sent by id) or refused. */
type Pending = { key: number; name: string; preview: string; upload?: OwenAiUpload; error?: string }
const MAX_PICTURES = 10
const PICTURE_NAME = /\.(heic|heif)$/i

/**
 * One Owen AI conversation: the messages, "Owen AI is working…" while an answer is queued or
 * running (the page polls the thread every 2 s meanwhile), and the composer. Sending is
 * disabled while busy — the server refuses a second question with a 409 anyway.
 *
 * An audit conversation (2026-11-03, made by the scheduled sweep) is read-only: no composer, and
 * its machine prompts shrink to one grey line ("Audit #801") that opens to the full prompt.
 *
 * Pictures (2026-11-21): attach, paste or drop them on the composer; each is uploaded at once and
 * sent with the message by id, so Owen AI can look at them and — on Owen's OK — add them to a
 * job's gallery. Zuper change lists Owen AI proposed are drawn as cards under the answer that
 * listed them (ChangeSetCard); Owen OKs one by saying so in the chat.
 */
export function Conversation({ thread, loading, error, onSend, sending, sendError, disabledReason }: {
  thread: OwenAiThreadDetail | undefined; loading: boolean; error: string | null
  onSend: (text: string, uploadIds: number[]) => Promise<boolean>; sending: boolean; sendError: string | null
  /** Set when the module is off: the composer explains instead of sending. */
  disabledReason: string | null
}) {
  const [draft, setDraft] = useState('')
  const [pics, setPics] = useState<Pending[]>([])
  const nextKey = useRef(1)
  const bottom = useRef<HTMLDivElement>(null)
  const messages = thread?.messages ?? []
  const busy = threadBusy(thread)
  const since = busySince(messages)
  const now = useNow(busy)
  const audit = thread?.kind === 'audit'
  const phone = useIsPhone()

  useEffect(() => { bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) },
    [messages.length, busy, thread?.id, sendError])

  // A new conversation starts with an empty composer (a picture belongs to one chat).
  useEffect(() => { setPics([]) }, [thread?.id])

  const blocked = busy || sending || !!disabledReason || !thread
  const uploading = pics.some((p) => !p.upload && !p.error)
  const ready = pics.filter((p) => p.upload)
  const addPictures = (files: File[]) => {
    const threadId = thread?.id
    if (!threadId || blocked) return
    const room = Math.max(0, MAX_PICTURES - pics.length)
    const wanted = files.filter((f) => f.type.startsWith('image/') || PICTURE_NAME.test(f.name)).slice(0, room)
    for (const file of wanted) {
      const key = nextKey.current++
      const preview = URL.createObjectURL(file)
      setPics((old) => [...old, { key, name: file.name || 'picture', preview }])
      owenAiUploadPicture(threadId, file).then(
        (upload) => setPics((old) => old.map((p) => p.key === key ? { ...p, upload } : p)),
        (e: unknown) => setPics((old) => old.map((p) => p.key === key
          ? { ...p, error: e instanceof Error ? e.message : 'Could not add it' } : p)))
    }
  }
  const removePicture = (key: number) => setPics((old) => old.filter((p) => p.key !== key))
  const send = () => {
    const t = draft.trim()
    if ((!t && ready.length === 0) || blocked || uploading) return
    const sent = pics
    setDraft('')
    setPics([])
    // A refused send (409, a blip) puts the words and pictures back rather than losing them.
    void onSend(t, ready.map((p) => p.upload!.id)).then((ok) => {
      if (!ok) { setDraft((d) => d || t); setPics((old) => old.length ? old : sent) }
    })
  }
  const placed = changeSetPlacement(messages, thread?.changes ?? [])
  const cards = (key: number) => (placed.get(key) ?? []).map((cs) => <ChangeSetCard key={`cs${cs.id}`} set={cs} />)

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div style={{ flex: 1, overflowY: 'auto' }}>
        <div style={{ maxWidth: 980, margin: '0 auto', padding: phone ? '12px 14px 8px' : '20px 12px 8px' }}>
          {loading && <div style={{ color: MUTED, fontSize: 13 }}>Loading the conversation…</div>}
          {error && <div role="alert" style={{ color: RED, fontSize: 13 }}>Could not load this conversation: {error}</div>}
          {thread && !loading && messages.length === 0 && (
            <div style={{ color: MUTED, fontSize: 14, textAlign: 'center', marginTop: 40 }}>
              {audit ? 'This audit has not written anything yet.'
                : thread.kind === 'daily' ? 'Ask about today — the jobs, the calls, what needs doing.'
                : thread.kind === 'job' ? `Ask anything about job #${thread.job_number ?? thread.job_uid ?? ''}.`
                  : 'Ask Owen AI anything.'}
            </div>
          )}
          {messages.map((m) => m.role === 'user'
            ? (audit || m.kind === 'audit' ? <AuditPrompt key={m.id} m={m} />
              : m.kind === 'review' ? <AuditPrompt key={m.id} m={m}
                label="The customer review finished — Owen AI is writing the list" />
              : <UserBubble key={m.id} m={m} />)
            : m.role === 'system' ? <SystemNote key={m.id} m={m} />
            : <div key={m.id}><AssistantMessage m={m} />{cards(m.id)}</div>)}
          {cards(-1)}
          {busy && (
            <div role="status" style={{ display: 'flex', alignItems: 'center', gap: 8, margin: '18px 0',
              color: MUTED, fontSize: 14 }}>
              <span className="owen-ai-pulse" aria-hidden="true"
                style={{ width: 8, height: 8, borderRadius: 4, background: BLUE }} />
              <span>Owen AI is working…</span>
              <span style={{ fontVariantNumeric: 'tabular-nums' }}>{elapsed(since, now)}</span>
            </div>
          )}
          {sendError && (
            <div role="alert" style={errorBox}>{sendError}</div>
          )}
          <div ref={bottom} />
        </div>
      </div>
      {audit ? (
        <div style={{ padding: '8px 12px 14px', fontSize: 12, color: MUTED, textAlign: 'center' }}>
          A scheduled audit — read only. Open a job's chat from Alerts to ask about it.</div>
      ) : (
        <div style={{ padding: phone ? '6px 8px calc(8px + env(safe-area-inset-bottom))' : '8px 12px 18px',
          background: 'linear-gradient(transparent, rgb(249,250,251) 30%)' }}>
          <div style={{ maxWidth: 980, margin: '0 auto' }}>
            <Composer value={draft} onChange={setDraft} onSend={send} blocked={blocked} phone={phone}
              pictures={pics} onPictures={addPictures} onRemovePicture={removePicture} uploading={uploading}
              placeholder={disabledReason ?? (busy ? 'Owen AI is working — wait for the answer…'
                : messages.length ? 'Reply to Owen AI…' : 'How can I help?')} />
          </div>
        </div>
      )}
    </div>
  )
}

const errorBox: React.CSSProperties = { margin: '10px 0', padding: '8px 12px', fontSize: 13, lineHeight: '20px',
  color: RED, background: 'rgb(254,243,242)', border: '1px solid rgb(254,205,202)', borderRadius: 8,
  whiteSpace: 'pre-wrap' }

/** A clock that ticks every second while `on`, so the elapsed time moves between polls. */
function useNow(on: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!on) return
    setNow(Date.now())
    const t = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(t)
  }, [on])
  return now
}

function UserBubble({ m }: { m: OwenAiMessage }) {
  const pictures = m.uploads ?? []
  const text = bubbleText(m.content, pictures.length)
  return (
    <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', margin: '14px 0' }}>
      {pictures.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'flex-end', gap: 6, maxWidth: '88%',
          marginBottom: text ? 6 : 0 }}>
          {pictures.map((u) => <SentPicture key={u.id} u={u} />)}
        </div>
      )}
      {text && (
        <div style={{ maxWidth: '88%', background: 'rgb(240,238,232)', color: INK, borderRadius: 18,
          padding: '10px 16px', fontSize: 15, lineHeight: '22px', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
          {text}</div>
      )}
      {/* The runner marks the QUESTION as failed when no answer could be written (a restart). */}
      {m.status === 'error' && m.error && (
        <div role="alert" style={{ ...errorBox, maxWidth: '80%' }}>{m.error}</div>
      )}
    </div>
  )
}

/** A picture Owen sent: a small square that opens full size. */
function SentPicture({ u }: { u: OwenAiUpload }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} title={`${u.file_name} — click to zoom`}
        style={{ padding: 0, border: 0, background: 'transparent', cursor: 'zoom-in' }}>
        <img src={u.url} alt={u.file_name} loading="lazy"
          style={{ width: 96, height: 96, objectFit: 'cover', borderRadius: 10, border: `1px solid ${LINE}`,
            background: 'rgb(243,244,246)' }} />
      </button>
      {open && <PictureZoom src={u.url} label={u.file_name} onClose={() => setOpen(false)} />}
    </>
  )
}

/** A note the CRM posted (a proposal draft approved / rejected): one grey line. Owen AI reads
    it with the owner's next message. */
function SystemNote({ m }: { m: OwenAiMessage }) {
  return (
    <div role="note" style={{ margin: '14px auto', maxWidth: '90%', fontSize: 12, lineHeight: '18px', color: MUTED,
      textAlign: 'center', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{m.content}</div>
  )
}

/** A scheduled audit's machine prompt: one small grey line, the whole prompt on click. */
/** A message the CRM queued itself (a sweep's audit, a finished customer review), shown as a
 *  quiet line rather than as if Owen had typed it. */
function AuditPrompt({ m, label }: { m: OwenAiMessage; label?: string }) {
  const [open, setOpen] = useState(false)
  return (
    <div style={{ margin: '16px 0 4px', fontSize: 12, color: MUTED, minWidth: 0 }}>
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} title={open ? undefined : m.content}
        style={{ fontSize: 12, color: MUTED, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
        <span aria-hidden="true" style={{ width: 6, height: 6, borderRadius: 3, background: 'rgb(208,213,221)' }} />
        {label ?? auditPromptLabel(m.content)}
      </button>
      {open && <div style={{ marginTop: 4, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{m.content}</div>}
      {m.status === 'error' && m.error && <div role="alert" style={errorBox}>{m.error}</div>}
    </div>
  )
}

function AssistantMessage({ m }: { m: OwenAiMessage }) {
  const [open, setOpen] = useState(false)
  const steps = m.steps ?? []
  const footer = runFooter(m)
  // The technicians' routes (2026-11-19, plan_routes): the plan's map and week under the answer.
  const plan = lastPlanId(m.content, steps)
  return (
    <div style={{ margin: '18px 0', fontSize: 15, lineHeight: '24px', color: INK, minWidth: 0 }}>
      {m.content && <Markdown text={m.content} />}
      {plan !== null && <PlanCard planId={plan} />}
      {m.error && <div role="alert" style={errorBox}>{m.error}</div>}
      {(steps.length > 0 || footer) && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 4, flexWrap: 'wrap', fontSize: 12,
          color: MUTED }}>
          {steps.length > 0 && (
            <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
              style={{ fontSize: 12, color: MUTED, textDecoration: 'underline', textUnderlineOffset: 2 }}>
              {open ? 'Hide tools' : toolsLabel(steps.length)}</button>
          )}
          {footer && <span>{footer}</span>}
        </div>
      )}
      {open && <Steps steps={steps} />}
    </div>
  )
}

function Steps({ steps }: { steps: OwenAiStep[] }) {
  return (
    <ol style={{ listStyle: 'none', margin: '8px 0 0', padding: 0, display: 'flex', flexDirection: 'column', gap: 10 }}>
      {steps.map((s, i) => (
        <li key={i} style={{ fontSize: 12, lineHeight: '18px', color: INK }}>
          <div><span style={{ color: MUTED }}>{i + 1}.</span>{' '}
            <span style={{ fontWeight: 600, fontFamily: MONO }}>{s.tool}</span></div>
          <pre style={pre}>{prettyJson(s.input)}</pre>
          {s.error ? (
            <pre style={{ ...pre, color: RED, background: 'rgb(254,243,242)' }}>{excerpt(s.error)}</pre>
          ) : s.result != null && s.result !== '' ? (
            <pre style={{ ...pre, color: 'rgb(71,84,103)' }}>{excerpt(s.result)}</pre>
          ) : null}
        </li>
      ))}
    </ol>
  )
}

const pre: React.CSSProperties = { margin: '4px 0 0', padding: '6px 8px', background: 'rgb(243,244,246)',
  maxHeight: 320, overflowY: 'auto', border: `1px solid ${LINE}`, borderRadius: 6, fontSize: 11,
  lineHeight: '16px', whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontFamily: MONO }

function Composer({ value, onChange, onSend, blocked, placeholder, pictures, onPictures, onRemovePicture, uploading,
  phone = false }: {
  value: string; onChange: (v: string) => void; onSend: () => void; blocked: boolean; placeholder: string
  /** On a phone the keyboard's Return makes a new line; the arrow button sends. */
  phone?: boolean
  pictures: Pending[]; onPictures: (files: File[]) => void; onRemovePicture: (key: number) => void; uploading: boolean
}) {
  const ref = useRef<HTMLTextAreaElement>(null)
  const pick = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
  }, [value])
  const ready = (value.trim().length > 0 || pictures.some((p) => p.upload)) && !blocked && !uploading
  return (
    <div
      onDragOver={(e) => { if (!blocked && e.dataTransfer.types.includes('Files')) { e.preventDefault(); setOver(true) } }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { if (blocked) return; e.preventDefault(); setOver(false); onPictures(Array.from(e.dataTransfer.files)) }}
      style={{ background: '#fff', border: `1px solid ${over ? BLUE : LINE}`, borderRadius: 20,
        boxShadow: '0 4px 20px rgba(16,24,40,0.06)', padding: phone ? '10px 8px 6px 14px' : '14px 14px 10px 18px' }}>
      {pictures.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 10 }}>
          {pictures.map((p) => (
            <div key={p.key} title={p.error ?? p.name} style={{ position: 'relative', width: 64 }}>
              <img src={p.preview} alt={p.name} style={{ width: 64, height: 64, objectFit: 'cover', borderRadius: 8,
                border: `1px solid ${p.error ? RED : LINE}`, opacity: p.upload ? 1 : 0.5 }} />
              <button type="button" aria-label={`Remove ${p.name}`} onClick={() => onRemovePicture(p.key)}
                style={{ position: 'absolute', top: -6, right: -6, width: 20, height: 20, borderRadius: 10, fontSize: 12,
                  lineHeight: '20px', color: '#fff', background: 'rgb(52,64,84)' }}>×</button>
              <div style={{ fontSize: 10, lineHeight: '13px', color: p.error ? RED : MUTED, marginTop: 2,
                overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {p.error ? 'Refused' : p.upload ? p.name : 'Adding…'}</div>
            </div>
          ))}
        </div>
      )}
      {pictures.some((p) => p.error) && (
        <div role="alert" style={{ fontSize: 12, color: RED, marginBottom: 8 }}>
          {pictures.filter((p) => p.error).map((p) => `${p.name}: ${p.error}`).join(' · ')}</div>
      )}
      <textarea ref={ref} value={value} rows={1} placeholder={placeholder} aria-label="Message Owen AI"
        onPaste={(e) => {
          const files = Array.from(e.clipboardData.files).filter((f) => f.type.startsWith('image/'))
          if (files.length) { e.preventDefault(); onPictures(files) }
        }}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !phone && !e.nativeEvent.isComposing) { e.preventDefault(); onSend() }
        }}
        style={{ width: '100%', resize: 'none', border: 'none', outline: 'none', fontSize: 15, lineHeight: '22px',
          color: INK, background: 'transparent', maxHeight: phone ? 140 : 200 }} />
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: phone ? 2 : 6 }}>
        <span style={{ fontSize: 12, color: MUTED, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {phone ? '' : 'Enter to send · Shift+Enter for a new line'}</span>
        <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <input ref={pick} type="file" accept="image/*,.heic,.heif" multiple hidden
            onChange={(e) => { onPictures(Array.from(e.target.files ?? [])); e.target.value = '' }} />
          <button type="button" aria-label="Add pictures" title="Add pictures (or paste / drop them here)"
            disabled={blocked || pictures.length >= MAX_PICTURES} onClick={() => pick.current?.click()}
            style={{ width: phone ? 40 : 32, height: phone ? 40 : 32, borderRadius: 10, display: 'flex',
              alignItems: 'center', justifyContent: 'center', color: blocked ? 'rgb(152,162,179)' : MUTED }}>
            <svg width={18} height={18} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}
              strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
            </svg>
          </button>
          <MicButton value={value} onChange={onChange} disabled={blocked} />
          <button type="button" aria-label="Send" disabled={!ready} onClick={onSend}
            style={{ width: phone ? 40 : 32, height: phone ? 40 : 32, borderRadius: phone ? 20 : 10, display: 'flex',
              alignItems: 'center', justifyContent: 'center', background: ready ? BLUE : 'rgb(234,236,240)',
              color: ready ? '#fff' : 'rgb(152,162,179)', transition: 'background 120ms' }}>
            <svg width={16} height={16} viewBox="0 0 24 24" fill="none" stroke="currentColor"
              strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 19V5M5 12l7-7 7 7" /></svg>
          </button>
        </span>
      </div>
    </div>
  )
}
