/** Every 30 seconds, while a WhatsApp Web tab is open, one pass. No tab open = nothing happens. */
import { readFile, readGroups } from './reader.js'
import { runPass, SAY } from './sync.js'

const ALARM = 'whatsapp-sync'
const arm = () => chrome.alarms.create(ALARM, { delayInMinutes: 0.1, periodInMinutes: 0.5 })
chrome.runtime.onInstalled.addListener(arm)
chrome.runtime.onStartup.addListener(arm)
chrome.alarms.onAlarm.addListener((a) => { if (a.name === ALARM) pass() })

const settings = async () => (await chrome.storage.local.get('crm')).crm ?? null

async function api(method, path, body) {
  const crm = await settings()
  if (!crm?.token) throw new Error('Not connected to the CRM.')
  const init = { method: method === 'FILE' ? 'POST' : method, credentials: 'omit',
    headers: { Authorization: `Bearer ${crm.token}` } }
  if (method === 'FILE') {
    const bytes = Uint8Array.from(atob(body.base64), (c) => c.charCodeAt(0))
    init.body = new FormData()
    init.body.append('group', body.group)
    init.body.append('message', body.message)
    init.body.append('file', new Blob([bytes]), body.name || 'file')
  } else if (body) {
    init.headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(body)
  }
  let r
  try { r = await fetch(crm.url + path, init) } catch { throw new Error('The CRM could not be reached.') }
  if (r.ok) return r.json()
  const detail = (await r.json().catch(() => null))?.detail
  throw new Error(r.status === 401 ? 'The CRM did not accept the token.'
    : typeof detail === 'string' ? detail : `The CRM answered ${r.status}.`)
}

let running = null
function pass() {
  running ??= one().finally(() => { running = null })
  return running
}

async function one() {
  let status
  try {
    if (!(await settings())?.token) return null
    const [tab] = await chrome.tabs.query({ url: 'https://web.whatsapp.com/*' })
    if (!tab) {
      status = { ok: false, message: SAY.no_tab }
    } else {
      const inPage = async (func, args) => (await chrome.scripting.executeScript(
        { target: { tabId: tab.id }, world: 'MAIN', func, args }))[0]?.result
      // storage.session: forgotten when Chrome closes, so each day starts by offering everything
      // WhatsApp holds. The CRM ignores what it already has.
      const { sent = {} } = await chrome.storage.session.get('sent')
      status = await runPass({ api, sent,
        read: async (ids) => (await inPage(readGroups, [ids])) ?? { ok: false, reason: 'loading' },
        readFile: (...args) => inPage(readFile, args),
        save: (s) => chrome.storage.session.set({ sent: s }) })
    }
  } catch (e) { status = { ok: false, message: e.message } }
  status.at = new Date().toISOString()
  const bad = !status.ok && ![SAY.no_tab, SAY.loading].includes(status.message)
  chrome.action.setBadgeText({ text: bad || status.errors?.length ? '!' : '' })
  const { status: last } = await chrome.storage.session.get('status')
  // Keep the last group list, so the popup can still show it while WhatsApp reloads.
  await chrome.storage.session.set({ status: { ...status, groups: status.groups ?? last?.groups ?? null } })
  return status
}

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  const work = msg.type === 'sync' ? pass()
    : msg.type === 'choose' ? api('POST', '/api/whatsapp/sync/groups', msg.body)
    : msg.type === 'connect' ? chrome.storage.local.set({ crm: msg.crm }).then(() => api('GET', '/api/whatsapp/sync'))
    : null
  if (!work) return false
  work.then((r) => reply({ ok: true, result: r }), (e) => reply({ ok: false, error: e.message }))
  return true
})
