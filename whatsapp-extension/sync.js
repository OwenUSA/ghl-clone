/**
 * One pass: read the chosen groups from the open WhatsApp Web tab, send what is new to the CRM.
 * Import-free and given everything it touches, so a test runs it under node.
 *
 * Nothing is queued here. What has been accepted is remembered; what failed is simply read again on
 * the next pass, because WhatsApp still has it.
 */
export const BATCH = 100

/** Changes when the message does: edited, deleted, or its picture became available. */
export function signature(m) {
  let h = 5381
  for (const c of `${m.body ?? ''}`) h = ((h * 33) ^ c.codePointAt(0)) >>> 0
  return `${h.toString(36)}${m.deleted ? 'd' : ''}${m.media_ready ? 'r' : ''}`
}

export const SAY = {
  loading: 'WhatsApp Web is still loading.',
  changed: 'WhatsApp Web changed and this extension can no longer read it. It needs an update.',
  no_tab: 'WhatsApp Web is not open.',
}

export async function runPass({ api, read, readFile, sent, save }) {
  const state = await api('GET', '/api/whatsapp/sync')
  const on = state.groups.filter((g) => g.active)
  const page = await read(on.map((g) => g.wa_id))
  if (!page.ok) return { ok: false, message: SAY[page.reason] ?? page.reason, state, groups: null }
  const names = new Map(page.groups.map((g) => [g.wa_id, g.name]))
  const result = { ok: true, state, groups: page.groups, saved: 0, files: 0, waiting: {}, errors: [] }

  for (const g of on) {
    const mine = page.messages.filter((m) => m.group === g.wa_id)
    result.waiting[g.wa_id] = mine.filter((m) => !m.media_ready && !m.deleted
      && ['image', 'video', 'audio', 'document'].includes(m.kind)).length
    const fresh = mine.filter((m) => sent[`${g.wa_id} ${m.wa_id}`] !== signature(m))
      .sort((a, b) => a.sent_at.localeCompare(b.sent_at))
    try {
      for (let i = 0; i < fresh.length; i += BATCH) {
        const chunk = fresh.slice(i, i + BATCH)
        const answer = await api('POST', '/api/whatsapp/sync/messages', {
          group: g.wa_id, name: names.get(g.wa_id) ?? null,
          messages: chunk.map(({ group, ...m }) => m) })
        result.saved += answer.new + answer.updated
        const missing = new Set()
        for (const id of answer.need_media) {
          // One file that fails must not hold back the rest: it is tried again next pass.
          try {
            const file = await readFile(g.wa_id, id, state.max_file_bytes)
            if (file?.base64) {
              await api('FILE', '/api/whatsapp/sync/media', { group: g.wa_id, message: id, ...file })
              result.files++
            } else if (!file) missing.add(id)
          } catch (e) { missing.add(id); result.errors.push(e.message) }
        }
        for (const m of chunk) if (!missing.has(m.wa_id)) sent[`${g.wa_id} ${m.wa_id}`] = signature(m)
        await save(sent)
      }
    } catch (e) { result.errors.push(`${g.name}: ${e.message}`) }
  }
  return result
}
