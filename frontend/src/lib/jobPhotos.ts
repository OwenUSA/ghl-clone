/**
 * Job Photos (2026-12-21, backend/app/job_photos): our own copy of the CompanyCam pictures, by
 * Workiz job. Import-free logic, so a test can execute it under node.
 */

export type JobPhotosShow = 'jobs' | 'none' | 'other'

export type JobPhotosRow = {
  key: string
  number: string | null
  customer: string
  job_name: string
  type: string
  status: string
  tech: string
  address: string
  at: string | null
  photos: number
  first_photo: string | null
  last_photo: string | null
  cover_url: string | null
  /** The job's card in this CRM, when there is one the reader can see. */
  card_id: number | null
}

export type JobPicture = {
  id: string
  project_id: string
  captured_at: string | null
  creator_name: string | null
  description: string | null
  annotated: boolean
  thumbnail_url: string
  image_url: string
}

export type JobPhotosDetail = JobPhotosRow & {
  projects: { id: string; name: string; address: string; photos: number; how: string | null }[]
  pictures: JobPicture[]
}

export type JobPhotosList = {
  state: 'ok' | 'off'
  message: string | null
  items: JobPhotosRow[]
  total: number
  has_more: boolean
  counts: Record<JobPhotosShow, number> | null
  newest_photo: string | null
}

const ZONE = 'America/New_York'

/** "Mar 4, 2026" in the account's zone, whatever the laptop's. */
export function day(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  return new Intl.DateTimeFormat('en-US',
    { month: 'short', day: 'numeric', year: 'numeric', timeZone: ZONE }).format(d)
}

/** The pictures under the day they were taken, in the order given. `start` is the first one's
    place in the whole list, which is what the viewer moves through. */
export function byDay<T extends { captured_at: string | null }>(pictures: T[]):
  { day: string; start: number; pictures: T[] }[] {
  const out: { day: string; start: number; pictures: T[] }[] = []
  pictures.forEach((p, i) => {
    const d = day(p.captured_at) || 'Date unknown'
    const last = out[out.length - 1]
    if (last && last.day === d) last.pictures.push(p)
    else out.push({ day: d, start: i, pictures: [p] })
  })
  return out
}

export function photoWord(n: number): string {
  return n === 1 ? '1 photo' : `${n.toLocaleString('en-US')} photos`
}

/** The job a pasted /job-photos?job=<key> link opens. */
export function jobFromSearch(search: string): string | null {
  const key = new URLSearchParams(search).get('job')
  return key && /^[wp]-[A-Za-z0-9]+$/.test(key) ? key : null
}
