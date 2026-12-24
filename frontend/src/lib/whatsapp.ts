/** WhatsApp groups (2026-12-23, backend/app/whatsapp). Import-free. */

export type WhatsappGroup = {
  id: number
  name: string
  kind: 'job' | 'crew' | 'office' | 'supplier'
  active: boolean
  private: boolean
  job_number: string | null
  last_synced_at: string | null
  last_message_at: string | null
  messages: number
  unplaced: number
}

type JobName = { number: string; customer: string | null }

export type WhatsappMessage = {
  id: number
  group_id: number
  group: string
  from_me: boolean
  sender: string | null
  sent_at: string
  kind: string
  body: string | null
  edited: boolean
  deleted: boolean
  quoted: { sender: string | null; text: string } | null
  job: JobName | null
  job_how: string | null
  suggested: JobName | null
  media: { state: 'waiting' | 'stored' | 'refused'; detail: string | null; type: string | null
    name: string | null; url: string | null } | null
}

export type WhatsappFilter = { group: number | null; job: string; q: string; unplaced: boolean }

export const KIND: Record<WhatsappGroup['kind'], string> = {
  job: 'One job', crew: 'Technicians', office: 'Office', supplier: 'Suppliers',
}

/** Why a message is on its job; a person's own choice and a job group need no comment. */
export const HOW: Record<string, string> = {
  number: 'job number', phone: 'phone number', address: 'address', reply: 'reply to a message on this job',
}

/** "Mar 4, 3:05 PM" in the account's zone, whatever the laptop's. */
export function when(iso: string | null): string {
  if (!iso) return ''
  return new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', hour: 'numeric',
    minute: '2-digit', timeZone: 'America/New_York' }).format(new Date(iso))
}

/** The messages one click on a suggestion places: this one and its neighbours from the same
    sender, in the same group, with the same suggestion (an address, then ten photos). */
export function run(items: WhatsappMessage[], i: number): number[] {
  const same = (m: WhatsappMessage | undefined) => !!m?.suggested
    && m.suggested.number === items[i].suggested?.number
    && m.sender === items[i].sender && m.group_id === items[i].group_id
  let a = i
  let b = i
  while (same(items[a - 1])) a--
  while (same(items[b + 1])) b++
  return items.slice(a, b + 1).map((m) => m.id)
}
