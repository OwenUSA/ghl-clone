import { useCallback, useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Sidebar } from './components/Sidebar'
import { SearchPalette } from './components/SearchPalette'
import { Softphone } from './components/Softphone'
import { InCallWindow } from './components/InCallWindow'
import { StatusIndicator } from './components/StatusIndicator'
import { SoftphoneProvider } from './lib/softphoneContext'
import { ContactsPage } from './pages/ContactsPage'
import { ConversationsPage } from './pages/ConversationsPage'
import { OpportunitiesPage } from './pages/OpportunitiesPage'
import { CalendarsPage } from './pages/CalendarsPage'
import { DashboardPage } from './pages/DashboardPage'
import { ReportingPage } from './pages/ReportingPage'
import { LoginPage } from './pages/LoginPage'
import { SettingsPage } from './pages/SettingsPage'
import { AiAgentsPage } from './pages/AiAgentsPage'
import { DispatchPage } from './pages/DispatchPage'
import { AccountingPage } from './pages/AccountingPage'
import { CollectionsPage } from './pages/CollectionsPage'
import { JobPhotosPage } from './pages/JobPhotosPage'
import { WhatsappPage } from './pages/WhatsappPage'
import { FollowupsPage } from './pages/FollowupsPage'
import { OwenAiPage } from './pages/OwenAiPage'
import { useOwenAiStatus } from './components/owenAi/useOwenAiStatus'
import { AiAlertBell } from './components/AiAlertBell'
import { LiveAgentCall } from './components/LiveAgentCall'
import { canOpenAiAgents } from './lib/aiAgents'
import { me } from './lib/auth'
import { viewFor } from './lib/access'
import { ChangePasswordScreen } from './pages/ChangePasswordScreen'
import { viewFromPath } from './lib/settingsSections'
import type { Focus } from './lib/focus'
import { registerOpenRecord } from './lib/openRecord'
import { recordFromLocation, withoutRecordParam } from './lib/zuper'
import { useIsPhone } from './lib/viewport'

// Paths that used to mean something and still turn up in bookmarks and pasted
// links. Launchpad was removed from the product on 2026-09-09 and Payments on
// 2026-09-10; the owner asked that each land on Dashboard rather than dead-end,
// so a link someone saved keeps working. There is no router yet (DECISIONS.md),
// so this is the whole of the app's URL handling: read the path once at boot,
// then rewrite it away.
const RETIRED_PATHS: Record<string, string> = {
  '/launchpad': 'dashboard',
  '/payments': 'dashboard',
}

// The view the app opens on. Was 'contacts'; the owner moved it to Dashboard
// when Launchpad was removed, so the first screen after signing in is a summary
// rather than a 268-row table.
const DEFAULT_VIEW = 'dashboard'

function initialView(): string {
  const path = window.location.pathname.replace(/\/+$/, '').toLowerCase() || '/'
  const retired = RETIRED_PATHS[path]
  if (retired) {
    // Replace, not push: Back must go where the user came from, not back to a
    // path that no longer exists and would redirect again.
    window.history.replaceState(null, '', '/')
    return retired
  }
  // Two paths are real links now, kept in the address bar so a reload stays put:
  // /opportunities?pipeline=<id> (the Pipelines tab's Copy link) and
  // /settings/custom-fields (where Custom Fields moved to on 2026-09-13).
  return viewFromPath(path) ?? DEFAULT_VIEW
}

// The phone top bar's title for each view (2026-12-21); the sidebar's own labels.
const VIEW_TITLES: Record<string, string> = {
  dashboard: 'Dashboard', conversations: 'Conversations', calendars: 'Calendars',
  contacts: 'Contacts', opportunities: 'Opportunities', reporting: 'Reporting',
  'ai-agents': 'AI Agents', dispatch: 'Dispatch', collections: 'Collections', accounting: 'Job accounting',
  'job-photos': 'Job Photos', whatsapp: 'WhatsApp', followups: 'Follow-ups', 'owen-ai': 'Owen AI', settings: 'Settings',
}

export default function App() {
  const [active, setActiveState] = useState(initialView)
  // Phone layout (2026-12-21): the sidebar becomes a drawer behind the top bar's menu button,
  // and choosing anything in it (or the palette opening a record) closes it.
  const phone = useIsPhone()
  const [menuOpen, setMenuOpen] = useState(false)
  const setActive = useCallback((v: string) => { setActiveState(v); setMenuOpen(false) }, [])

  // Leaving the view a deep link opened drops the link from the address bar, so a
  // reload after navigating elsewhere does not jump back to it.
  useEffect(() => {
    if (viewFromPath(window.location.pathname) && viewFromPath(window.location.pathname) !== active) {
      window.history.replaceState(null, '', '/')
    }
  }, [active])
  const [searchOpen, setSearchOpen] = useState(false)
  const qc = useQueryClient()

  // What the palette asked a page to open. `n` makes every request a new object
  // even when it names the same record, so searching for the same contact twice
  // in a row reopens the panel the user just closed instead of doing nothing.
  const [focus, setFocus] = useState<(Focus & { view: string }) | null>(null)
  const seq = useRef(0)
  const openRecord = useCallback((view: string, id: number, key?: string) => {
    seq.current += 1
    setActive(view)
    setFocus({ view, id, n: seq.current, ...(key ? { key } : {}) })
  }, [setActive])
  const focusFor = (view: string) => (focus?.view === view ? focus : null)
  useEffect(() => registerOpenRecord(openRecord), [openRecord])
  // The headless screenshot checks switch pages through this; never in a production build.
  useEffect(() => {
    if (!import.meta.env.DEV) return
    ;(window as unknown as { __ghlNavigate?: (v: string) => void }).__ghlNavigate = setActive
  }, [setActive])

  // The "CRM Link" the Zuper sync writes into Zuper (2026-09-16): /opportunities?opportunity=<id>
  // and /contacts?contact=<id> open that record, through the palette's own path; so does
  // /conversations?thread=<c12|n3>, the office's text after an AI call (2026-10-08). Read once at
  // boot; the parameter is then dropped so a reload after closing the record does not reopen
  // it. Signing in first is fine: the request waits in `focus` for the page to mount.
  useEffect(() => {
    const link = recordFromLocation(window.location.pathname, window.location.search)
    if (!link) return
    window.history.replaceState(null, '',
      withoutRecordParam(window.location.pathname, window.location.search))
    openRecord(link.view, link.id, link.key)
  }, [openRecord])

  // ctrl+K, and cmd+K on a Mac. Bound on the window so it works from anywhere,
  // including with the caret inside a page's own filter box -- which is exactly
  // when someone reaches for it. preventDefault stops Chrome's own ctrl+K
  // (focus the address bar as a search) from swallowing it.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setSearchOpen(true)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // The whole app is gated on this one query. There is no router yet
  // (DECISIONS.md), so a conditional render at the root is the whole mechanism.
  const session = useQuery({
    queryKey: ['me'],
    queryFn: me,
    retry: false,
    refetchInterval: false,
    staleTime: Infinity,
  })

  // Owen AI (2026-11-02): drawn only for the one user GET /api/owen-ai/status answers for (the
  // server 404s everyone else; a 404 is not retried). Asked once signed in; the Sidebar reads
  // the same cached query.
  const owenAi = useOwenAiStatus({ enabled: !!session.data?.user })

  // api.ts fires this when a request 401s and the token could not be renewed —
  // for instance after "log out everywhere" from another browser.
  useEffect(() => {
    const drop = () => qc.setQueryData(['me'], null)
    window.addEventListener('ghl:unauthorized', drop)
    return () => window.removeEventListener('ghl:unauthorized', drop)
  }, [qc])

  if (session.isLoading) {
    return <div style={{ height: '100dvh', width: '100vw' }} />
  }

  if (session.isError || !session.data) {
    return <LoginPage onSignedIn={() => session.refetch()} />
  }

  const user = session.data.user

  // My Staff (2026-09-15): an admin created this account or reset its password. The API
  // answers nothing else until a new one is chosen, so nothing else is drawn either.
  if (user.must_change_password) {
    return <ChangePasswordScreen user={user} onChanged={() => session.refetch()} />
  }

  // "Only assigned data": Dashboard and Reporting are not a restricted user's to open —
  // including the landing view and a pasted link — so they land on their jobs.
  const view = viewFor(user, active)

  // The softphone is mounted HERE, around the whole shell, for two reasons: a
  // registration is scarce (the operator AOR holds one contact, so the hook must
  // exist exactly once), and a call rings the browser rather than a screen -- the
  // incoming card has to appear whatever page is open. Nothing about it belongs to
  // Conversations. See components/Softphone.tsx.
  //
  // The status dot sits beside it for the same reason (2026-09-14): it is on every page,
  // top right, and it reads the one softphone rather than starting another.
  return (
    <SoftphoneProvider>
    <div className="flex w-screen flex-col overflow-hidden md:flex-row" style={{ height: '100dvh' }}>
      <Softphone />
      <StatusIndicator />
      <AiAlertBell user={user} />
      {/* "AI is on a call with …" with Listen / Take over (2026-09-23). Left of the bell;
          draws and polls nothing unless the user can open AI Agents. */}
      <LiveAgentCall user={user} />
      {/* The one in-call window, for every call this browser is on (2026-09-14). */}
      <InCallWindow user={user} />
      <Sidebar
        active={view}
        onNavigate={setActive}
        onOpenSearch={() => { setMenuOpen(false); setSearchOpen(true) }}
        user={user}
        phone={phone}
        open={menuOpen}
        onClose={() => setMenuOpen(false)}
      />
      {phone && (
        <PhoneTopBar title={VIEW_TITLES[view] ?? ''} onMenu={() => setMenuOpen(true)}
          onSearch={() => setSearchOpen(true)} />
      )}
      {searchOpen && (
        <SearchPalette onClose={() => setSearchOpen(false)} onOpen={openRecord} />
      )}
      <main className="flex min-h-0 min-w-0 flex-1">
      {view === 'contacts' ? (
        <ContactsPage user={user} focus={focusFor('contacts')} />
      ) : view === 'conversations' ? (
        <ConversationsPage user={user} focus={focusFor('conversations')} />
      ) : view === 'opportunities' ? (
        <OpportunitiesPage
          user={user}
          focus={focusFor('opportunities')}
          onNavigate={setActive}
        />
      ) : view === 'calendars' ? (
        <CalendarsPage user={user} />
      ) : view === 'dashboard' ? (
        <DashboardPage />
      ) : view === 'reporting' ? (
        <ReportingPage user={user} />
      ) : view === 'dispatch' && canOpenAiAgents(user) ? (
        // Dispatch (2026-09-30): the AI Agents audience; anyone else falls through.
        <DispatchPage user={user} />
      ) : view === 'collections' && canOpenAiAgents(user) ? (
        <CollectionsPage user={user} />
      ) : view === 'accounting' && user.role === 'ADMIN' ? (
        // Job accounting (2026-12-23, app/accounting): technician pay, so ADMIN only.
        <AccountingPage />
      ) : view === 'job-photos' && canOpenAiAgents(user) ? (
        // Job Photos (2026-12-21, app/job_photos): the CompanyCam copy, by Workiz job.
        <JobPhotosPage user={user} />
      ) : view === 'whatsapp' && canOpenAiAgents(user) ? (
        // WhatsApp groups (2026-12-23, app/whatsapp): copied by the Chrome extension.
        <WhatsappPage user={user} />
      ) : view === 'followups' && canOpenAiAgents(user) ? (
        // Follow-ups (2026-11-11, app/cadences): the Dispatch audience.
        <FollowupsPage user={user} focus={focusFor('followups')} />
      ) : view === 'owen-ai' && owenAi.visible ? (
        <OwenAiPage focus={focusFor('owen-ai')} />
      ) : view === 'ai-agents' && canOpenAiAgents(user) ? (
        // AI Agents (2026-09-15) is ADMIN / DISPATCHER only, never a restricted user: anyone
        // else asking for it (a pasted /ai-agents link) falls through to the landing view.
        <AiAgentsPage user={user} />
      ) : view === 'settings' ? (
        <SettingsPage user={user} />
      ) : (
        // Every sidebar key above renders a real page. Payments was the last
        // key that fell through to a "not built yet" card, and it went with the
        // nav row on 2026-09-10, so this branch is now only reachable by an
        // unknown key -- send that to the landing view rather than a blank pane.
        viewFor(user, 'dashboard') === 'dashboard'
          ? <DashboardPage />
          : <OpportunitiesPage user={user} focus={null} onNavigate={setActive} />
      )}
      </main>
    </div>
    </SoftphoneProvider>
  )
}

/**
 * The phone's top bar (2026-12-21): the menu button, the page's name and search. The status
 * dot, the bell and a live AI call are fixed to the top right on every screen size
 * (StatusIndicator, AiAlertBell, LiveAgentCall), so the bar leaves that corner free for them.
 */
function PhoneTopBar({ title, onMenu, onSearch }: { title: string; onMenu: () => void; onSearch: () => void }) {
  return (
    <header className="flex shrink-0 items-center bg-white"
      style={{ height: 52, padding: '0 128px 0 4px', borderBottom: '1px solid rgb(234,236,240)' }}>
      <button type="button" onClick={onMenu} aria-label="Open menu"
        className="flex shrink-0 items-center justify-center"
        style={{ width: 44, height: 44, borderRadius: 10, color: 'rgb(52,64,84)' }}>
        <svg width={22} height={22} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}
          strokeLinecap="round" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16" /></svg>
      </button>
      <span className="truncate" style={{ fontSize: 17, fontWeight: 600, color: 'rgb(16,24,40)', marginLeft: 2 }}>
        {title}</span>
      <button type="button" onClick={onSearch} aria-label="Search"
        className="ml-auto flex shrink-0 items-center justify-center"
        style={{ width: 40, height: 40, borderRadius: 10, color: 'rgb(71,84,103)' }}>
        <svg width={19} height={19} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}
          strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
      </button>
    </header>
  )
}
