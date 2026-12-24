/**
 * What runs inside the WhatsApp Web page (chrome.scripting.executeScript, world MAIN).
 *
 * READ ONLY. It looks at what WhatsApp Web already holds in memory and nothing else: no click, no
 * scroll, no opening a group, no loading older messages, no download request, nothing sent. Do not
 * add a call that makes WhatsApp do something: that is the owner's rule (2026-12-23) and what
 * keeps the account risk low.
 *
 * Each function is serialised into the page, so it can use nothing from outside itself. The module
 * and field names are WhatsApp's own and it can rename them: then `ok` is false with a reason.
 */

export function readGroups(chosenIds) {
  const idOf = (w) => (w == null ? null
    : typeof w === 'string' ? w : w._serialized || w.$1 || (w.user && w.server ? `${w.user}@${w.server}` : null))
  let Chat, Msg, Contact
  try {
    ({ Chat, Msg, Contact } = window.require('WAWebCollections'))
    if (!Chat.getModelsArray || !Msg.getModelsArray) throw new Error('changed')
  } catch {
    const loaded = document.querySelector('#side, #pane-side')
    return { ok: false, reason: loaded ? 'changed' : 'loading' }
  }
  const chats = Chat.getModelsArray().filter((c) => String(idOf(c.id)).endsWith('@g.us'))
  if (!chats.length) return { ok: false, reason: 'loading' }
  const groups = chats.map((c) => ({ wa_id: idOf(c.id), name: c.formattedTitle || c.name || 'Group' }))

  const KIND = { chat: 'text', image: 'image', video: 'video', ptt: 'audio', audio: 'audio',
    document: 'document', sticker: 'sticker', location: 'location', vcard: 'contact',
    multi_vcard: 'contact', poll_creation: 'poll', revoked: 'deleted' }
  const FILES = ['image', 'video', 'audio', 'document', 'sticker']
  const cache = (() => {
    try { return window.require('WAWebMediaInMemoryBlobCache').InMemoryMediaBlobCache } catch { return null }
  })()
  const chosen = new Set(chosenIds)
  const seen = new Map()
  const all = [Msg.getModelsArray()]
  for (const c of chats) {
    if (chosen.has(idOf(c.id)) && c.msgs?.getModelsArray) all.push(c.msgs.getModelsArray())
  }
  let failed = 0
  for (const m of all.flat()) {
    try {
      const group = idOf(m.id?.remote)
      const kind = KIND[m.type]
      // Not decrypted yet, a system notice, or a photo its sender allowed to be seen once: not ours.
      if (!chosen.has(group) || !kind || !m.id.id || !m.t || m.isViewOnce) continue
      const author = m.author || m.id.participant || m.from
      const sender = idOf(author)
      const person = Contact?.get?.(author) || Contact?.get?.(sender)
      const number = person?.phoneNumber ? idOf(person.phoneNumber) : sender
      const isFile = FILES.includes(kind)
      // `body` of a picture is its thumbnail, never words: only the caption is text.
      const words = isFile ? m.caption
        : kind === 'location' ? [m.loc, m.lat != null && `https://maps.google.com/?q=${m.lat},${m.lng}`].filter(Boolean).join(' ')
        : kind === 'contact' ? (m.vcardFormattedName || 'Contact card')
        : kind === 'poll' ? m.pollName
        : kind === 'deleted' ? null : m.body
      // A deletion can arrive as its own notice that names the message it removed.
      const removed = kind === 'deleted' && m.protocolMessageKey?.id
      seen.set(`${group} ${removed || m.id.id}`, {
        group,
        wa_id: String(removed || m.id.id),
        kind: kind === 'deleted' ? 'text' : kind,
        sent_at: new Date(m.t * 1000).toISOString(),
        sender_id: sender ? sender.slice(0, 120) : null,
        sender_name: (person?.name || person?.verifiedName || person?.pushname || m.notifyName || '').slice(0, 200) || null,
        sender_phone: number?.endsWith('@c.us') ? `+${number.split('@')[0].split(':')[0]}` : null,
        from_me: !!m.id.fromMe,
        body: words ? String(words).slice(0, 65000) : null,
        quoted_wa_id: m.quotedStanzaID ? String(m.quotedStanzaID) : null,
        edited: !!m.latestEditMsgKey,
        deleted: kind === 'deleted',
        media_name: m.filename ? String(m.filename).slice(0, 200) : null,
        media_ready: isFile && !!(cache?.get?.(m.mediaObject?.filehash) || m.mediaObject?.mediaBlob),
      })
    } catch { failed++ }
  }
  return { ok: true, groups, messages: [...seen.values()], failed }
}

/** One file the page already holds, as base64; null when it does not. Never downloads. */
export async function readFile(group, waId, maxBytes) {
  try {
    const { Msg } = window.require('WAWebCollections')
    const idOf = (w) => (typeof w === 'string' ? w : w?._serialized || w?.$1)
    const m = Msg.getModelsArray().find((x) => x.id?.id === waId && idOf(x.id.remote) === group)
      || window.require('WAWebCollections').Chat.getModelsArray()
        .find((c) => idOf(c.id) === group)?.msgs?.getModelsArray().find((x) => x.id?.id === waId)
    if (!m) return null
    let blob = null
    try {
      blob = window.require('WAWebMediaInMemoryBlobCache').InMemoryMediaBlobCache.get(m.mediaObject?.filehash)
    } catch { /* the other place, below */ }
    blob = blob || m.mediaObject?.mediaBlob?.forceToBlob?.()
    if (!blob) return null
    if (blob.size > maxBytes) return { tooBig: true }
    const bytes = new Uint8Array(await blob.arrayBuffer())
    let s = ''
    for (let i = 0; i < bytes.length; i += 32768) s += String.fromCharCode(...bytes.subarray(i, i + 32768))
    return { base64: btoa(s), name: m.filename || null }
  } catch { return null }
}
