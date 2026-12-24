const $ = (id) => document.getElementById(id)
const ask = (msg) => chrome.runtime.sendMessage(msg)
const KINDS = [['crew', 'Technicians'], ['job', 'One job'], ['office', 'Office (admins only)'], ['supplier', 'Suppliers']]
let status = null
let busy = false

const say = (text, bad = false) => { $('status').textContent = text; $('status').className = bad ? 'bad' : '' }

function describe() {
  if (!status) return say('Open WhatsApp Web, then press Sync now.')
  if (!status.ok) return say(status.message, true)
  if (status.errors.length) return say(status.errors[0], true)
  const time = new Date(status.at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  say(`Synced at ${time}: ${status.saved} new or changed messages, ${status.files} files.`)
}

function row(g, saved, canChoose) {
  const on = !!saved?.active
  const el = document.createElement('div')
  el.className = 'group'
  const label = document.createElement('label')
  const box = Object.assign(document.createElement('input'), { type: 'checkbox', checked: on, disabled: !canChoose })
  label.append(box, g.name)
  const more = document.createElement('div')
  more.className = 'more'
  const kind = document.createElement('select')
  kind.setAttribute('aria-label', `What ${g.name} is`)
  for (const [v, t] of KINDS) kind.append(new Option(t, v))
  kind.value = saved?.kind ?? 'crew'
  const job = Object.assign(document.createElement('input'),
    { type: 'text', placeholder: 'Job number, then Enter', value: saved?.job_number ?? '' })
  job.setAttribute('aria-label', `Job number of ${g.name}`)
  kind.disabled = job.disabled = !canChoose
  more.append(kind, job)
  more.hidden = !on
  job.hidden = kind.value !== 'job'
  const store = async (active) => {
    const r = await ask({ type: 'choose', body: { wa_id: g.wa_id, name: g.name, kind: kind.value,
      active, job_number: kind.value === 'job' ? job.value.trim() || null : null } })
    if (!r.ok) return say(r.error, true)
    await sync()
  }
  box.onchange = () => {
    more.hidden = !box.checked
    if (box.checked && kind.value === 'job' && !job.value.trim()) return job.focus()
    store(box.checked)
  }
  kind.onchange = () => {
    job.hidden = kind.value !== 'job'
    if (kind.value === 'job' && !job.value.trim()) return job.focus()
    store(true)
  }
  job.onchange = () => store(true)
  el.append(label, more)
  const waiting = status?.waiting?.[g.wa_id]
  if (on && waiting) {
    const p = document.createElement('div')
    p.className = 'small'
    p.textContent = `${waiting} ${waiting === 1 ? 'file' : 'files'} not downloaded by WhatsApp yet. Open the group to get ${waiting === 1 ? 'it' : 'them'}.`
    el.append(p)
  }
  return el
}

function draw() {
  describe()
  const saved = new Map((status?.state?.groups ?? []).map((g) => [g.wa_id, g]))
  const all = new Map([...saved.values(), ...(status?.groups ?? [])].map((g) => [g.wa_id, { wa_id: g.wa_id, name: g.name }]))
  const words = $('search').value.trim().toLowerCase()
  const shown = [...all.values()].filter((g) => g.name.toLowerCase().includes(words))
    .sort((a, b) => (saved.get(b.wa_id)?.active ?? false) - (saved.get(a.wa_id)?.active ?? false)
      || a.name.localeCompare(b.name))
  $('groups').replaceChildren(...shown.map((g) => row(g, saved.get(g.wa_id), !!status?.state?.can_choose)))
}

async function sync() {
  if (busy) return
  busy = true
  $('sync').disabled = true
  say('Syncing…')
  await ask({ type: 'sync' })
  status = (await chrome.storage.session.get('status')).status ?? null
  busy = false
  $('sync').disabled = false
  draw()
}

async function open() {
  const { crm } = await chrome.storage.local.get('crm')
  $('connect').hidden = !!crm?.token
  $('list').hidden = !crm?.token
  if (!crm?.token) return say('Paste the token made in the CRM for this extension.')
  status = (await chrome.storage.session.get('status')).status ?? null
  draw()
  await sync()
}

$('connect').onsubmit = async (e) => {
  e.preventDefault()
  const crm = { url: $('url').value.trim().replace(/\/+$/, ''), token: $('token').value.trim() }
  const r = await ask({ type: 'connect', crm })
  if (!r.ok) {
    await chrome.storage.local.remove('crm')
    return say(r.error, true)
  }
  $('token').value = ''
  open()
}
$('sync').onclick = sync
$('search').oninput = draw
$('disconnect').onclick = async () => {
  await chrome.storage.local.remove('crm')
  await chrome.storage.session.clear()
  status = null
  open()
}
open()
