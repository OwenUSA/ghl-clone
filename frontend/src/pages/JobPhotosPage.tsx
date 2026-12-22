import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { PhotoViewer } from '../components/CompanyCamPhotos'
import { PageTabs } from '../components/PageTabs'
import { PhoneBack } from '../components/PhoneBack'
import { BLUE, INK, LINE, PAGE_BG } from '../components/ai/aiUi'
import { canOpenAiAgents } from '../lib/aiAgents'
import { jobPhotosGet, jobPhotosList } from '../lib/api'
import type { Me } from '../lib/auth'
import { byDay, day, jobFromSearch, photoWord, type JobPhotosRow, type JobPhotosShow } from '../lib/jobPhotos'
import { openRecord } from '../lib/openRecord'
import { useIsPhone } from '../lib/viewport'

const MUTED = 'rgb(102,112,133)'
const TABS: { key: JobPhotosShow; label: string }[] = [
  { key: 'jobs', label: 'Workiz jobs' },
  { key: 'other', label: 'No Workiz job' },
  { key: 'none', label: 'Jobs without photos' },
]
const NOTE: Record<JobPhotosShow, string> = {
  jobs: '',
  other: 'CompanyCam projects that match no job in our Workiz exports. Most are older jobs.',
  none: 'Workiz jobs with no pictures in the CompanyCam copy.',
}

/**
 * Job Photos (2026-12-21, backend/app/job_photos): every CompanyCam picture we copied to our own
 * server, under the Workiz job it belongs to. A list of jobs on the left, the chosen job's pictures
 * by day on the right; a picture opens the same viewer as the opportunity's Photos tab. Read-only,
 * and it does not need CompanyCam to be connected.
 */
export function JobPhotosPage({ user }: { user: Me }) {
  const allowed = canOpenAiAgents(user)
  const phone = useIsPhone()
  const [show, setShow] = useState<JobPhotosShow>('jobs')
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  const [selected, setSelected] = useState<string | null>(() => jobFromSearch(window.location.search))
  useEffect(() => {
    const t = window.setTimeout(() => setQ(text.trim()), 250)
    return () => window.clearTimeout(t)
  }, [text])
  const pick = (key: string | null) => {
    setSelected(key)
    window.history.replaceState(null, '', key ? `/job-photos?job=${key}` : '/job-photos')
  }
  const list = useInfiniteQuery({
    queryKey: ['job-photos', show, q],
    queryFn: ({ pageParam }) => jobPhotosList(show, q, pageParam),
    initialPageParam: 1,
    getNextPageParam: (last, all) => (last.has_more ? all.length + 1 : undefined),
    placeholderData: keepPreviousData,
    staleTime: 300_000,
    enabled: allowed,
  })
  if (!allowed) return null
  const first = list.data?.pages[0]
  const rows = list.data?.pages.flatMap((p) => p.items) ?? []
  const count = (k: JobPhotosShow) => (first?.counts ? ` (${first.counts[k].toLocaleString('en-US')})` : '')

  return (
    <div className="flex min-w-0 flex-1 flex-col" style={{ height: '100%', overflow: 'hidden', backgroundColor: PAGE_BG }}>
      <PageTabs title="Job Photos" label="Job Photos" active={show}
        tabs={TABS.map((t) => ({ key: t.key, label: t.label + count(t.key),
          onSelect: () => { setShow(t.key); pick(null) } }))} />
      {phone && selected && <PhoneBack label="Jobs" onBack={() => pick(null)} />}
      <div className="flex min-h-0 flex-1">
        {(!phone || !selected) && (
          <div className="flex min-h-0 flex-col bg-white" style={{ width: phone ? '100%' : 360, flexShrink: 0,
            borderRight: phone ? undefined : `1px solid ${LINE}` }}>
            <div style={{ padding: 12, borderBottom: `1px solid ${LINE}` }}>
              <input type="search" value={text} onChange={(e) => setText(e.target.value)}
                aria-label="Search jobs" placeholder="Customer, address or job number"
                style={{ width: '100%', height: phone ? 40 : 34, padding: '0 10px', fontSize: phone ? 16 : 14,
                  color: INK, border: `1px solid ${LINE}`, borderRadius: 6 }} />
              <div style={{ fontSize: 12, color: MUTED, marginTop: 8 }}>
                {first?.state === 'ok' && <>{first.total.toLocaleString('en-US')} {q ? 'found' : 'in this list'}
                  {first.newest_photo && ` · copy goes up to ${day(first.newest_photo)}`}</>}
                {NOTE[show] && <div style={{ marginTop: 4 }}>{NOTE[show]}</div>}
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">
              {list.isLoading && <Say>Loading jobs…</Say>}
              {list.isError && <Say alert>The jobs could not be loaded. Reload the page to try again.</Say>}
              {first?.state === 'off' && <Say>{first.message}</Say>}
              {first?.state === 'ok' && !rows.length && <Say>{q ? 'No job matches that search.' : 'Nothing here.'}</Say>}
              {rows.map((r) => <JobRow key={r.key} row={r} on={r.key === selected} onPick={() => pick(r.key)} />)}
              {list.hasNextPage && (
                <button type="button" onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}
                  style={{ width: '100%', height: 44, fontSize: 14, fontWeight: 500, color: BLUE }}>
                  {list.isFetchingNextPage ? 'Loading…' : 'Show more jobs'}
                </button>
              )}
            </div>
          </div>
        )}
        {(!phone || selected) && (
          <div className="min-h-0 min-w-0 flex-1 overflow-y-auto" style={{ padding: phone ? 12 : 20 }}>
            {selected ? <Job key={selected} jobKey={selected} />
              : <div style={{ fontSize: 14, color: MUTED }}>Pick a job to see its photos.</div>}
          </div>
        )}
      </div>
    </div>
  )
}

function Say({ children, alert = false }: { children: React.ReactNode; alert?: boolean }) {
  return <div role={alert ? 'alert' : undefined} style={{ padding: 16, fontSize: 14, color: MUTED }}>{children}</div>
}

function JobRow({ row, on, onPick }: { row: JobPhotosRow; on: boolean; onPick: () => void }) {
  return (
    <button type="button" onClick={onPick} aria-current={on || undefined} className="flex w-full items-center text-left"
      style={{ gap: 12, padding: '10px 12px', borderBottom: `1px solid ${LINE}`,
        backgroundColor: on ? 'rgb(239,244,255)' : '#fff' }}>
      <span className="block shrink-0 overflow-hidden" style={{ width: 56, height: 56, borderRadius: 6,
        backgroundColor: 'rgb(242,244,247)' }}>
        {row.cover_url && <Picture src={row.cover_url} alt="" />}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate" style={{ fontSize: 14, fontWeight: 600, color: INK }}>
          {row.customer || 'No name'}</span>
        <span className="block truncate" style={{ fontSize: 12, color: MUTED, marginTop: 1 }}>{row.address}</span>
        <span className="block truncate" style={{ fontSize: 12, color: MUTED, marginTop: 1,
          fontVariantNumeric: 'tabular-nums' }}>
          {[row.number && `#${row.number}`, day(row.last_photo ?? row.at), row.photos > 0 && photoWord(row.photos)]
            .filter(Boolean).join(' · ')}
        </span>
      </span>
    </button>
  )
}

function Picture({ src, alt }: { src: string; alt: string }) {
  const [broken, setBroken] = useState(false)
  if (broken) {
    return <span className="flex h-full w-full items-center justify-center"
      style={{ fontSize: 11, color: MUTED, textAlign: 'center' }}>Not available</span>
  }
  return <img src={src} alt={alt} loading="lazy" decoding="async" onError={() => setBroken(true)}
    style={{ width: '100%', height: '100%', objectFit: 'cover', display: 'block' }} />
}

function Job({ jobKey }: { jobKey: string }) {
  const [open, setOpen] = useState<number | null>(null)
  const top = useRef<HTMLDivElement>(null)
  useEffect(() => { top.current?.parentElement?.scrollTo(0, 0) }, [])
  const job = useQuery({ queryKey: ['job-photos-job', jobKey], queryFn: () => jobPhotosGet(jobKey),
    staleTime: 300_000, retry: false })
  if (job.isLoading) return <div style={{ fontSize: 14, color: MUTED }}>Loading photos…</div>
  if (!job.data) return <div role="alert" style={{ fontSize: 14, color: MUTED }}>This job could not be opened.</div>
  const d = job.data
  const facts = [
    ['Job', d.number && `#${d.number}`], ['Name', d.job_name], ['Type', d.type], ['Status', d.status],
    ['Technician', d.tech], [d.number ? 'Date' : 'Created', day(d.at)],
  ].filter(([, v]) => v)
  // A match by the job number needs no comment; a weaker one says what it rests on.
  const weak = d.projects.filter((p) => p.how === 'Same address' || p.how === 'Same customer name')
  return (
    <div ref={top}>
      <div className="flex flex-wrap items-start" style={{ gap: 12 }}>
        <div className="min-w-0 flex-1">
          <h1 style={{ fontSize: 18, fontWeight: 600, color: INK, lineHeight: '26px' }}>{d.customer || 'No name'}</h1>
          <div style={{ fontSize: 14, color: MUTED }}>{d.address}</div>
        </div>
        {d.card_id != null && (
          <button type="button" onClick={() => openRecord('opportunities', d.card_id!)}
            style={{ height: 32, padding: '0 12px', fontSize: 13, fontWeight: 500, color: INK,
              background: '#fff', border: `1px solid ${LINE}`, borderRadius: 6 }}>Open card</button>
        )}
      </div>
      <dl className="flex flex-wrap" style={{ gap: '6px 20px', margin: '12px 0 0', fontSize: 13 }}>
        {facts.map(([k, v]) => (
          <div key={k as string} className="flex" style={{ gap: 6 }}>
            <dt style={{ color: MUTED }}>{k}</dt><dd style={{ margin: 0, color: INK, fontWeight: 500 }}>{v}</dd>
          </div>
        ))}
      </dl>
      {weak.map((p) => (
        <div key={p.id} style={{ fontSize: 13, color: MUTED, marginTop: 8 }}>
          {photoWord(p.photos)} from “{p.name}” placed here by {p.how === 'Same address' ? 'the same address' : 'the same customer name'},
          not by job number.
        </div>
      ))}
      {!d.pictures.length && (
        <div style={{ fontSize: 14, color: MUTED, marginTop: 24 }}>No photos of this job in the CompanyCam copy.</div>
      )}
      {byDay(d.pictures).map((g) => (
        <section key={g.start} aria-label={g.day} style={{ marginTop: 20 }}>
          <h2 style={{ fontSize: 14, fontWeight: 600, color: INK, marginBottom: 8 }}>
            {g.day} <span style={{ fontWeight: 400, color: MUTED }}>· {photoWord(g.pictures.length)}</span>
          </h2>
          <div className="grid" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(min(150px, 30%), 1fr))', gap: 8 }}>
            {g.pictures.map((p, i) => (
              <button key={p.id} type="button" onClick={() => setOpen(g.start + i)} title={p.description ?? undefined}
                aria-label={`Open photo ${g.start + i + 1} of ${d.pictures.length}`} className="block overflow-hidden"
                style={{ aspectRatio: '1 / 1', borderRadius: 6, backgroundColor: 'rgb(234,236,240)' }}>
                <Picture src={p.thumbnail_url} alt={p.description ?? ''} />
              </button>
            ))}
          </div>
        </section>
      ))}
      {open != null && (
        <PhotoViewer photos={d.pictures} index={open} hasMore={false} projectUrl={null}
          projectName={[d.customer, d.number && `#${d.number}`].filter(Boolean).join(' · ')}
          onIndex={setOpen} loadMore={async () => undefined} onClose={() => setOpen(null)} />
      )}
    </div>
  )
}
