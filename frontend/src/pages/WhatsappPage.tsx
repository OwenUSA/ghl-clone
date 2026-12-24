import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { PhotoViewer } from '../components/CompanyCamPhotos'
import { PhoneBack } from '../components/PhoneBack'
import { BLUE, INK, LINE, PAGE_BG } from '../components/ai/aiUi'
import { canOpenAiAgents } from '../lib/aiAgents'
import { whatsappGroups, whatsappMessages, whatsappPlace } from '../lib/api'
import type { Me } from '../lib/auth'
import { useIsPhone } from '../lib/viewport'
import { HOW, KIND, run, when, type WhatsappMessage } from '../lib/whatsapp'

const MUTED = 'rgb(102,112,133)'
const button = { height: 30, padding: '0 10px', fontSize: 13, fontWeight: 500, color: INK, background: '#fff',
  border: `1px solid ${LINE}`, borderRadius: 6 } as const

/**
 * WhatsApp (2026-12-23, backend/app/whatsapp): the groups an admin chose, as the Chrome extension
 * copied them. Groups on the left; a group's messages, one job's, or a search on the right. The only
 * thing a person changes here is which job a message is about. Nothing is sent to WhatsApp.
 */
export function WhatsappPage({ user }: { user: Me }) {
  const allowed = canOpenAiAgents(user)
  const phone = useIsPhone()
  const [group, setGroup] = useState<number | null>(null)
  const [all, setAll] = useState(() => new URLSearchParams(window.location.search).has('job'))
  const [job, setJob] = useState(() => new URLSearchParams(window.location.search).get('job') ?? '')
  const [text, setText] = useState('')
  const [unplaced, setUnplaced] = useState(false)
  const [filter, setFilter] = useState({ job, q: '' })
  useEffect(() => {
    const t = window.setTimeout(() => setFilter({ job: job.trim().replace(/^#/, ''), q: text.trim() }), 300)
    return () => window.clearTimeout(t)
  }, [job, text])
  const groups = useQuery({ queryKey: ['whatsapp-groups'], queryFn: whatsappGroups, enabled: allowed,
    refetchInterval: 60_000 })
  if (!allowed) return null
  const items = groups.data?.items ?? []
  const chosen = items.find((g) => g.id === group)
  const open = all || group != null
  const pick = (id: number | null, everything = false) => { setGroup(id); setAll(everything) }
  const field = { height: phone ? 40 : 34, padding: '0 10px', fontSize: phone ? 16 : 14, color: INK,
    border: `1px solid ${LINE}`, borderRadius: 6, minWidth: 0 }

  return (
    <div className="flex min-w-0 flex-1 flex-col" style={{ height: '100%', overflow: 'hidden', backgroundColor: PAGE_BG }}>
      {phone && open && <PhoneBack label="Groups" onBack={() => pick(null)} />}
      <div className="flex min-h-0 flex-1">
        {(!phone || !open) && (
          <nav aria-label="WhatsApp groups" className="min-h-0 overflow-y-auto bg-white"
            style={{ width: phone ? '100%' : 300, flexShrink: 0, borderRight: phone ? undefined : `1px solid ${LINE}` }}>
            <h1 style={{ fontSize: 18, fontWeight: 600, color: INK, padding: '14px 12px 10px' }}>WhatsApp</h1>
            {groups.isLoading && <Say>Loading groups…</Say>}
            {groups.isError && <Say alert>The groups could not be loaded. Reload the page to try again.</Say>}
            {groups.data && !items.length && (
              <Say>No WhatsApp group is saved yet. An admin chooses them in the Chrome extension.</Say>
            )}
            {items.length > 0 && <Row name="All groups" on={all} onPick={() => pick(null, true)} />}
            {items.map((g) => (
              <Row key={g.id} name={g.name} on={g.id === group} onPick={() => pick(g.id)}
                detail={[g.kind === 'job' && g.job_number ? `Job #${g.job_number}` : KIND[g.kind],
                  g.private && 'admins only', !g.active && 'off'].filter(Boolean).join(' · ')}
                note={g.kind !== 'job' && g.unplaced ? `${g.unplaced.toLocaleString('en-US')} with no job` : ''} />
            ))}
          </nav>
        )}
        {(!phone || open) && (
          <main className="flex min-h-0 min-w-0 flex-1 flex-col">
            {open ? (
              <>
                <div className="flex flex-wrap items-center bg-white" style={{ gap: 10,
                  // The bell and the phone dot float over the top right corner on a desktop.
                  padding: phone ? 12 : '12px 100px 12px 12px', borderBottom: `1px solid ${LINE}` }}>
                  <div className="min-w-0" style={{ flex: '1 1 180px' }}>
                    <h2 className="truncate" style={{ fontSize: 16, fontWeight: 600, color: INK }}>{chosen?.name ?? 'All groups'}</h2>
                    {chosen && <div style={{ fontSize: 12, color: MUTED }}>
                      {chosen.last_synced_at ? `Last synced ${when(chosen.last_synced_at)}` : 'Not synced yet'}</div>}
                  </div>
                  <input type="search" value={text} onChange={(e) => setText(e.target.value)} aria-label="Search messages"
                    placeholder="Search messages" style={{ ...field, flex: '1 1 140px' }} />
                  <input value={job} onChange={(e) => setJob(e.target.value)} aria-label="Job number" inputMode="numeric"
                    placeholder="Job number" style={{ ...field, width: 110 }} />
                  <label className="flex items-center" style={{ gap: 6, fontSize: 13, color: INK }}>
                    <input type="checkbox" checked={unplaced} onChange={(e) => setUnplaced(e.target.checked)} /> With no job
                  </label>
                </div>
                <Messages key={`${group}|${filter.job}|${filter.q}|${unplaced}`} showGroup={group == null}
                  filter={{ group, ...filter, unplaced }} />
              </>
            ) : items.length > 0 && <Say>Pick a group to read its messages.</Say>}
          </main>
        )}
      </div>
    </div>
  )
}

function Say({ children, alert = false }: { children: React.ReactNode; alert?: boolean }) {
  return <div role={alert ? 'alert' : undefined} style={{ padding: 16, fontSize: 14, color: MUTED }}>{children}</div>
}

function Row({ name, detail, note, on, onPick }: {
  name: string; detail?: string; note?: string; on: boolean; onPick: () => void
}) {
  return (
    <button type="button" onClick={onPick} aria-current={on || undefined} className="block w-full text-left"
      style={{ padding: '10px 12px', borderTop: `1px solid ${LINE}`, backgroundColor: on ? 'rgb(239,244,255)' : '#fff' }}>
      <span className="block truncate" style={{ fontSize: 14, fontWeight: 600, color: INK }}>{name}</span>
      {detail && <span className="block truncate" style={{ fontSize: 12, color: MUTED }}>{detail}</span>}
      {note && <span className="block" style={{ fontSize: 12, color: 'rgb(181,71,8)' }}>{note}</span>}
    </button>
  )
}

function Messages({ filter, showGroup }: { filter: import('../lib/whatsapp').WhatsappFilter; showGroup: boolean }) {
  const client = useQueryClient()
  const [open, setOpen] = useState<number | null>(null)
  const list = useInfiniteQuery({
    queryKey: ['whatsapp-messages', filter],
    queryFn: ({ pageParam }) => whatsappMessages(filter, pageParam),
    initialPageParam: undefined as number | undefined,
    // Pages go back in time, so the next page is older than the first message of the last one.
    getNextPageParam: (last) => (last.has_more ? last.items[0]?.id : undefined),
    retry: false,
  })
  const place = useMutation({
    mutationFn: (v: { ids: number[]; job: string | null }) => whatsappPlace(v.ids, v.job),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ['whatsapp-messages'] })
      client.invalidateQueries({ queryKey: ['whatsapp-groups'] })
    },
  })
  if (list.isLoading) return <Say>Loading messages…</Say>
  if (list.isError) return <Say alert>{(list.error as Error).message}</Say>
  const items = [...(list.data?.pages ?? [])].reverse().flatMap((p) => p.items)
  if (!items.length) return <Say>No messages here.</Say>
  const pictures = items.filter((m) => m.media?.url && m.media.type?.startsWith('image/'))
  return (
    // column-reverse keeps the newest message in view when the list opens and when older ones load.
    <div className="flex min-h-0 flex-1 overflow-y-auto" style={{ flexDirection: 'column-reverse' }}>
      <div style={{ padding: 16 }}>
        {list.hasNextPage && (
          <button type="button" onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}
            style={{ ...button, display: 'block', margin: '0 auto 12px' }}>
            {list.isFetchingNextPage ? 'Loading…' : 'Show older messages'}
          </button>
        )}
        {place.isError && <div role="alert" style={{ fontSize: 13, color: 'rgb(180,35,24)', marginBottom: 8 }}>
          {(place.error as Error).message}</div>}
        {items.map((m, i) => (
          <Message key={m.id} m={m} showGroup={showGroup} busy={place.isPending}
            count={m.suggested ? run(items, i).length : 1}
            onSuggested={() => place.mutate({ ids: run(items, i), job: m.suggested!.number })}
            onPlace={(job) => place.mutate({ ids: [m.id], job })}
            onPicture={() => setOpen(pictures.indexOf(m))} />
        ))}
      </div>
      {open != null && pictures[open] && (
        <PhotoViewer index={open} hasMore={false} projectUrl={null} projectName={pictures[open].group}
          photos={pictures.map((p) => ({ id: String(p.id), project_id: null, captured_at: p.sent_at,
            creator_name: p.sender, description: p.body, annotated: false,
            thumbnail_url: p.media!.url!, image_url: p.media!.url! }))}
          onIndex={setOpen} loadMore={async () => undefined} onClose={() => setOpen(null)} />
      )}
    </div>
  )
}

function Message({ m, showGroup, busy, count, onSuggested, onPlace, onPicture }: {
  m: WhatsappMessage; showGroup: boolean; busy: boolean; count: number
  onSuggested: () => void; onPlace: (job: string | null) => void; onPicture: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [number, setNumber] = useState('')
  return (
    <article style={{ maxWidth: 620, marginBottom: 10, marginLeft: m.from_me ? 'auto' : 0, padding: '10px 12px',
      backgroundColor: m.from_me ? 'rgb(236,253,243)' : '#fff', border: `1px solid ${LINE}`, borderRadius: 8 }}>
      <div className="flex flex-wrap" style={{ gap: 8, fontSize: 12, color: MUTED }}>
        <strong style={{ color: INK }}>{m.from_me ? 'Our WhatsApp' : m.sender ?? 'Unknown'}</strong>
        {showGroup && <span>{m.group}</span>}
        <span>{when(m.sent_at)}</span>
        {m.edited && <span>edited</span>}
        {m.deleted && <span>deleted in WhatsApp</span>}
      </div>
      {m.quoted && (
        <blockquote className="truncate" style={{ margin: '6px 0 0', padding: '4px 8px', fontSize: 13, color: MUTED,
          backgroundColor: 'rgb(242,244,247)', borderRadius: 4 }}>
          {[m.quoted.sender, m.quoted.text].filter(Boolean).join(': ')}
        </blockquote>
      )}
      {m.media && <File m={m} onPicture={onPicture} />}
      {m.body && <div style={{ marginTop: 4, fontSize: 14, color: INK, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{m.body}</div>}
      <div className="flex flex-wrap items-center" style={{ gap: 8, marginTop: 8, fontSize: 12, color: MUTED }}>
        {m.job && <span><strong style={{ color: INK }}>#{m.job.number}</strong> {m.job.customer}
          {m.job_how && HOW[m.job_how] && ` · by ${HOW[m.job_how]}`}</span>}
        {m.suggested && (
          <button type="button" disabled={busy} onClick={onSuggested} style={{ ...button, color: BLUE }}>
            {count > 1 ? `Put these ${count} on` : 'Put on'} #{m.suggested.number} {m.suggested.customer}
          </button>
        )}
        {editing ? (
          <form className="flex" style={{ gap: 6 }} onSubmit={(e) => {
            e.preventDefault(); setEditing(false); onPlace(number.trim() || null) }}>
            <input autoFocus value={number} onChange={(e) => setNumber(e.target.value)} aria-label="Job number for this message"
              placeholder="Job number" style={{ width: 100, height: 30, padding: '0 8px', fontSize: 14, color: INK,
                border: `1px solid ${LINE}`, borderRadius: 6 }} />
            <button style={button}>{number.trim() || !m.job ? 'Save' : 'Remove job'}</button>
          </form>
        ) : m.job_how !== 'group' && (
          <button type="button" onClick={() => setEditing(true)} style={{ color: BLUE, fontWeight: 500 }}>
            {m.job ? 'Change job' : 'Choose job'}
          </button>
        )}
      </div>
    </article>
  )
}

function File({ m, onPicture }: { m: WhatsappMessage; onPicture: () => void }) {
  const f = m.media!
  if (!f.url) {
    return <div style={{ marginTop: 6, fontSize: 13, color: MUTED }}>
      {f.name ?? { image: 'Picture', video: 'Video', audio: 'Voice note', sticker: 'Sticker' }[m.kind] ?? 'File'}
      {f.state === 'waiting' ? ' not copied yet. Open this group in WhatsApp Web to copy it.' : `. ${f.detail ?? ''}`}</div>
  }
  if (f.type?.startsWith('image/')) {
    return (
      <button type="button" onClick={onPicture} aria-label="Open picture" className="block" style={{ marginTop: 6 }}>
        <img src={f.url} alt={m.body ?? 'WhatsApp picture'} loading="lazy"
          style={{ maxWidth: '100%', maxHeight: 280, borderRadius: 6, display: 'block' }} />
      </button>
    )
  }
  if (f.type?.startsWith('video/')) return <video src={f.url} controls preload="none" style={{ marginTop: 6, maxWidth: '100%', maxHeight: 280 }} />
  if (f.type?.startsWith('audio/')) return <audio src={f.url} controls preload="none" style={{ marginTop: 6, maxWidth: '100%' }} />
  return <a href={f.url} style={{ display: 'inline-block', marginTop: 6, fontSize: 14, color: BLUE }}>{f.name ?? 'Download file'}</a>
}
