// WhatsApp Web's memory, faked, around the real extension code. Run by test_whatsapp.py.
import { readFile, readGroups } from '../../whatsapp-extension/reader.js'
import { runPass } from '../../whatsapp-extension/sync.js'
const G = '120363000000000001@g.us', OTHER = '120363000000000002@g.us'
const T = Math.floor(Date.now() / 1000) - 3600
const calls = []
const forbid = (name) => () => { calls.push(name); throw new Error(name) }
const m = (id, type, more = {}) => ({ id: { id, fromMe: false, remote: { _serialized: G } }, type, t: T,
  author: { _serialized: '55@lid' }, body: null, downloadMedia: forbid('download'), ...more })
const blob = new Blob([Uint8Array.from([0xff, 0xd8, 0xff, 0xe0, ...Array(40).fill(7)])])
const cache = new Map([['H1', blob]])
const msgs = [
  m('A', 'chat', { body: 'going to #843' }),
  m('B', 'image', { body: 'BASE64THUMB', caption: 'before', mediaObject: { filehash: 'H1' }, t: T + 1 }),
  m('C', 'image', { body: 'BASE64THUMB', mediaObject: { filehash: 'H2' }, t: T + 2 }),
  m('D', 'image', { isViewOnce: true, mediaObject: { filehash: 'H1' } }),
  m('E', 'ciphertext'), m('F', 'gp2'),
  { ...m('X', 'chat', { body: 'PRIVATE' }), id: { id: 'X', remote: { $1: OTHER } } },
]
const list = (a) => ({ getModelsArray: () => a })
globalThis.document = { querySelector: () => ({ click: forbid('click') }) }
globalThis.window = { require: (n) => {
  if (n === 'WAWebCollections') return {
    Msg: list(msgs),
    Chat: { ...list([{ id: { _serialized: G }, formattedTitle: 'Crew chat', open: forbid('open') },
      { id: { $1: OTHER }, name: 'Family' }, { id: { _serialized: '1@c.us' } }]), find: forbid('find') },
    Contact: { get: () => ({ name: 'Marx', phoneNumber: { _serialized: '19415550111@c.us' } }) } }
  if (n === 'WAWebMediaInMemoryBlobCache') return { InMemoryMediaBlobCache: cache }
  throw new Error('no module ' + n) } }
const sentToCrm = []
let failFile = true
const api = async (method, path, body) => {
  if (method === 'GET') return { max_file_bytes: 1e6, groups: [{ wa_id: G, name: 'Crew chat', active: true },
    { wa_id: OTHER, name: 'Family', active: false }] }
  if (method === 'FILE') { if (failFile) { failFile = false; throw new Error('offline') } }
  sentToCrm.push([method, body])
  return method === 'FILE' ? {} : { new: body.messages.length, updated: 0,
    need_media: body.messages.filter((x) => x.media_ready).map((x) => x.wa_id) }
}
const sent = {}
const pass = () => runPass({ api, sent, read: async (ids) => readGroups(ids), readFile, save: async () => {} })
const passes = [await pass(), await pass(), await pass()]
cache.set('H2', blob)
passes.push(await pass())
globalThis.window = { require: () => { throw new Error('renamed') } }
const broken = await pass()
console.log(JSON.stringify({ passes, sentToCrm, calls, broken }))
