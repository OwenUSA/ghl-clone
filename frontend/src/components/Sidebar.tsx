/**
 * App shell sidebar.
 *
 * Every value here is measured from captures/contacts/*__1440x900__top__*.json,
 * not eyeballed from a screenshot:
 *   aside      w=224  bg rgb(45,55,72)  h=100vh
 *   nav row    h=36   radius 6px  padding 8px/16px  pitch 36px
 *   active row bg rgb(26,32,44)
 *   label      14px / weight 500 / line-height 20px / white
 *   location   12px / weight 500 (name) and 400 (city) / white
 *   68.8px gap after the last primary row -> section divider
 */
import {
  IconCalendar, IconChart, IconChat, IconGrid, IconImage,
  IconDispatch, IconCollections, IconAccounting, IconFollowups, IconJobPhotos, IconPlay, IconSettings, IconSearch, IconSparkle, IconUser, IconUsers,
} from './Icon'
import { logout } from '../lib/auth'
import { navKeys } from '../lib/access'
import { canOpenAiAgents } from '../lib/aiAgents'
import { useOwenAiStatus } from './owenAi/useOwenAiStatus'

const PRIMARY = [
  { key: 'dashboard', label: 'Dashboard', Icon: IconGrid },
  { key: 'conversations', label: 'Conversations', Icon: IconChat },
  { key: 'calendars', label: 'Calendars', Icon: IconCalendar },
  { key: 'contacts', label: 'Contacts', Icon: IconUser },
  { key: 'opportunities', label: 'Opportunities', Icon: IconUsers },
  { key: 'reporting', label: 'Reporting', Icon: IconChart },
]

// Out of scope for this build (DECISIONS.md) but present in GHL's shell.
// Rendered dimmed so the shell reads the same and the omission stays visible.
//
// Marketing, Sites, Memberships, Reputation and App Marketplace used to sit here
// and Launchpad sat at the top of PRIMARY. All six were removed outright on
// 2026-09-09 at the owner's request -- they are not merely out of scope for v1,
// they are out of the product, so showing them dimmed advertised something that
// is never coming. The Payments row went the same way on 2026-09-10; it sat in
// PRIMARY as a real button onto a "not built yet" screen, which is a worse
// promise than a dimmed row. The two below stay dimmed on purpose
// (DECISIONS.md); AI Agents, the third, became a real module on 2026-09-15.
type IconCmp = (p: { size?: number; color?: string }) => React.ReactElement

const SECONDARY: { label: string; Icon: IconCmp }[] = [
  { label: 'Automation', Icon: IconPlay },
  { label: 'Media Storage', Icon: IconImage },
]

export function Sidebar({
  active,
  onNavigate,
  onOpenSearch,
  user,
  phone = false,
  open = false,
  onClose,
}: {
  active: string
  onNavigate: (key: string) => void
  /** Opens the ctrl+K palette. The row used to be an inert <div>. */
  onOpenSearch: () => void
  user?: { name: string; role: string; only_assigned_data?: boolean | null }
  /** Phone layout (2026-12-21): the sidebar is a drawer over the page, opened from the top bar.
      On a desktop it is the measured 224 px column and none of this applies. */
  phone?: boolean
  open?: boolean
  onClose?: () => void
}) {
  // "Only assigned data" (2026-09-15): Dashboard and Reporting are not drawn at all for
  // a restricted user — they show money and other people's work, and the API refuses.
  const shown = navKeys(user, PRIMARY.map((p) => p.key))
  // Owen AI (2026-11-02): only when GET /api/owen-ai/status succeeds — a 404 (anyone but the
  // owner) hides the row. Same cached query as App.tsx's view gate.
  const owenAi = useOwenAiStatus({ enabled: !!user })
  const row = (key: string, label: string, Icon: IconCmp) => (
    <NavRow key={key} label={label} Icon={Icon} active={active === key} phone={phone}
      onClick={() => onNavigate(key)} />
  )

  const aside = (
    <aside
      className="relative flex flex-col shrink-0"
      aria-label="Main menu"
      style={{
        width: phone ? 'min(288px, 86vw)' : 224,
        height: phone ? '100dvh' : '100vh',
        backgroundColor: 'rgb(45,55,72)',
        ...(phone ? {
          position: 'fixed', top: 0, left: 0, zIndex: 85,
          paddingTop: 'env(safe-area-inset-top)', paddingBottom: 'env(safe-area-inset-bottom)',
          transform: open ? 'translateX(0)' : 'translateX(-100%)',
          transition: 'transform 200ms ease, visibility 200ms',
          boxShadow: open ? '8px 0 32px rgba(16,24,40,0.28)' : 'none',
          visibility: open ? 'visible' : 'hidden',
        } : {}),
      }}
    >
      <div className="flex items-center gap-2 px-4 pt-6 pb-2" style={phone ? { paddingTop: 16 } : undefined}>
        <div
          className="flex items-center justify-center shrink-0"
          style={{
            width: phone ? 36 : 28,
            height: phone ? 36 : 28,
            borderRadius: phone ? 8 : 6,
            backgroundColor: 'rgb(26,32,44)',
          }}
        >
          <span style={{ color: '#fff', fontSize: 12, fontWeight: 600 }}>DT</span>
        </div>
        <div className="min-w-0 flex-1">
          <div
            className="truncate"
            style={{ color: '#fff', fontSize: phone ? 14 : 12, fontWeight: phone ? 600 : 500,
              lineHeight: phone ? '18px' : '16px' }}
          >
            Dream Team Roofing
          </div>
          <div
            className="truncate"
            style={{ color: phone ? 'rgb(152,162,179)' : '#fff', fontSize: 12, fontWeight: 400, lineHeight: '16px' }}
          >
            Bradenton, FL
          </div>
        </div>
        {phone && (
          <button type="button" onClick={onClose} aria-label="Close menu"
            className="flex shrink-0 items-center justify-center"
            style={{ width: 40, height: 40, borderRadius: 10, color: 'rgb(208,213,221)' }}>
            <svg width={20} height={20} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}
              strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
          </button>
        )}
      </div>

      {/* A <button>, not the <div> this used to be. Every measured value on the
          row is unchanged -- the shell still matches the capture -- but the row
          now opens the palette, and the ctrlK badge it has always shown is
          finally telling the truth. */}
      <div className="px-4 pb-2 pt-3">
        <button
          onClick={onOpenSearch}
          aria-label="Search"
          className="flex w-full items-center gap-2 px-2 text-left"
          style={{
            height: phone ? 40 : 32,
            borderRadius: phone ? 8 : 6,
            backgroundColor: 'rgb(26,32,44)',
            color: 'rgb(152,162,179)',
            fontSize: phone ? 15 : 14,
            border: 'none',
            cursor: 'pointer',
          }}
        >
          <IconSearch size={16} color="rgb(152,162,179)" />
          <span className="flex-1">Search</span>
          {/* measured: GHL shows a "ctrlK" hint badge inside the search row; a phone has no keyboard */}
          {!phone && (
            <span style={{
              fontSize: 11, color: 'rgb(152,162,179)',
              backgroundColor: 'rgb(45,55,72)', borderRadius: 4, padding: '1px 5px',
            }}>ctrlK</span>
          )}
        </button>
      </div>

      <nav className="flex-1 overflow-y-auto px-0 pt-2" style={phone ? { padding: '8px 8px 0' } : undefined}>
        {PRIMARY.filter((item) => shown.includes(item.key)).map((item) => row(item.key, item.label, item.Icon))}

        {/* Measured 68.8px pitch here vs 36px elsewhere */}
        {phone ? (
          <div style={{ height: 1, margin: '10px 8px', background: 'rgba(255,255,255,0.08)' }} />
        ) : (
          <div style={{ height: 32.8 }} />
        )}

        {/* AI Agents (2026-09-15) is a real module now: the first row after the divider,
            where GoHighLevel has it (refs/round3/43). Drawn only for a user who can open
            it — ADMIN and DISPATCHER, never a TECH or "Only assigned data" — and not at
            all for anyone else, rather than dimmed. */}
        {canOpenAiAgents(user) && row('ai-agents', 'AI Agents', IconSparkle)}
        {/* Dispatch (2026-09-30): the office's queue — what to do next, from Zuper and
            every call. Same audience as AI Agents, and drawn only for it. */}
        {canOpenAiAgents(user) && row('dispatch', 'Dispatch', IconDispatch)}
        {/* Collections (2026-10-21): what customers agreed to pay, what is due, the proof. */}
        {canOpenAiAgents(user) && row('collections', 'Collections', IconCollections)}
        {/* Job accounting (2026-12-23): line items and technician pay, with the proof. */}
        {user?.role === 'ADMIN' && row('accounting', 'Job accounting', IconAccounting)}
        {/* Follow-ups (2026-11-11): customers who did not answer, followed up until they do. */}
        {canOpenAiAgents(user) && row('followups', 'Follow-ups', IconFollowups)}
        {/* Job Photos (2026-12-21): the CompanyCam copy on our server, by Workiz job. */}
        {canOpenAiAgents(user) && row('job-photos', 'Job Photos', IconJobPhotos)}
        {/* WhatsApp (2026-12-23): the groups an admin chose to copy, by group and by job. */}
        {canOpenAiAgents(user) && row('whatsapp', 'WhatsApp', IconChat)}
        {owenAi.visible && row('owen-ai', 'Owen AI', IconSparkle)}

        {/* Dimmed on a desktop to say "not in this product"; on a phone they are only two
            rows to scroll past. */}
        {!phone && SECONDARY.map((item) => (
          <div
            key={item.label}
            title="Out of scope for v1"
            className="flex w-full items-center gap-3"
            style={{
              height: 36,
              paddingLeft: 16,
              paddingRight: 16,
              color: 'rgba(255,255,255,0.35)',
              fontSize: 14,
              fontWeight: 500,
              lineHeight: '20px',
            }}
          >
            <item.Icon size={18} color="rgba(255,255,255,0.35)" />
            {item.label}
          </div>
        ))}
      </nav>

      {/* Settings was a label with nothing behind it; it is now a real target,
          because it is where API tokens are minted and revoked. */}
      {phone ? (
        <div style={{ padding: '0 8px' }}>{row('settings', 'Settings', IconSettings)}</div>
      ) : (
        <button
          onClick={() => onNavigate('settings')}
          className="flex items-center gap-3 w-full"
          style={{
            height: 36,
            paddingLeft: 16,
            color: '#fff',
            fontSize: 14,
            fontWeight: 500,
            background: active === 'settings' ? 'rgb(26,32,44)' : 'transparent',
            border: 'none',
            cursor: 'pointer',
            textAlign: 'left',
          }}
        >
          <IconSettings size={18} color="#fff" />
          Settings
        </button>
      )}

      {user && (
        <div
          style={{
            padding: phone ? '12px 16px 16px' : '10px 16px 16px',
            borderTop: '1px solid rgba(255,255,255,0.08)',
            marginTop: 8,
          }}
        >
          <div style={{ color: '#fff', fontSize: 13, fontWeight: 500 }}>
            {user.name}
          </div>
          <div
            style={{
              color: 'rgb(152,162,179)',
              fontSize: 12,
              marginTop: 2,
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
            }}
          >
            <span>{user.role}</span>
            <button
              onClick={async () => {
                await logout()
                // Full reload rather than clearing the cache by hand: it
                // guarantees no fetched record outlives the session.
                window.location.reload()
              }}
              style={{
                border: 'none',
                background: 'transparent',
                color: 'rgb(152,162,179)',
                fontSize: phone ? 13 : 12,
                cursor: 'pointer',
                padding: phone ? '8px 0' : 0,
              }}
            >
              Sign out
            </button>
          </div>
        </div>
      )}
    </aside>
  )

  if (!phone) return aside
  return (
    <>
      <div aria-hidden="true" onClick={onClose}
        style={{ position: 'fixed', inset: 0, zIndex: 84, background: 'rgba(16,24,40,0.45)',
          opacity: open ? 1 : 0, pointerEvents: open ? 'auto' : 'none', transition: 'opacity 200ms ease' }} />
      {aside}
    </>
  )
}

/** One menu row. The desktop values are the measured ones (header comment); a phone gets a
    44 px touch target with rounded corners inside the drawer's padding. */
function NavRow({ label, Icon, active, phone, onClick }: {
  label: string; Icon: IconCmp; active: boolean; phone: boolean; onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      aria-current={active ? 'page' : undefined}
      className="flex w-full items-center gap-3 text-left"
      style={{
        height: phone ? 44 : 36,
        borderRadius: phone ? 10 : 6,
        paddingTop: 8,
        paddingBottom: 8,
        paddingLeft: phone ? 12 : 16,
        paddingRight: 16,
        color: '#fff',
        fontSize: phone ? 15 : 14,
        fontWeight: 500,
        lineHeight: '20px',
        backgroundColor: active ? (phone ? 'rgba(255,255,255,0.1)' : 'rgb(26,32,44)') : 'transparent',
      }}
    >
      <Icon size={18} color="#fff" />
      {label}
    </button>
  )
}
