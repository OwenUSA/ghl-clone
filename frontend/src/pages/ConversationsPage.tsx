import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import type { Me } from '../lib/auth'
import { PageTabs } from '../components/PageTabs'
import { ContactDetailsPanel } from '../components/ContactDetailsPanel'
import {
  FromQuo, NotAContactPill, NumberDetailsPanel, canAddContact, prefillFromQuo,
} from '../components/NumberDetailsPanel'
import { AddContactDialog } from '../components/AddContactDialog'
import { AiCallRecord } from '../components/AiCallRecord'
import { AiAuthorChip } from '../components/AiSuggestions'
import { CallRecordingPlayer } from '../components/CallRecordingPlayer'
import { CallNumberDialog } from '../components/CallNumberDialog'
import { NewMessageDialog } from '../components/NewMessageDialog'
import { MessageAttachments } from '../components/MessageAttachments'
import {
  AttachButton, PictureStrip, dropHandlers, usePictureTray,
} from '../components/AttachPictures'
import {
  IconCalendar, IconChat, IconChevronDown, IconClock, IconCompose, IconEye, IconFilter,
  IconFunnel, IconInbox, IconMail, IconPaperclip, IconPhone, IconPlus, IconRetry, IconSearch,
  IconChevronLeft, IconSort, IconStar, IconStarFilled, IconTrash, IconUser, IconUsers,
} from '../components/Icon'
import {
  ApiError, PANE, callThreadRinging, deleteThread, listConversations, listThreadEvents,
  patchThread, sendToThread,
  type AdoptedThread, type Attachment, type ContactDetail, type ConversationSummary,
  type NewMessageResult, type SendableType, type ThreadEvent,
} from '../lib/api'
import type { Focus } from '../lib/focus'
import {
  emptyInboxMessage, markConversationRead, railActive, shouldMarkRead,
  unreadTabCount, type InboxScope, type RailKey,
} from '../lib/inbox'
import { canRetry, deliveryExplanation, sendSentence } from '../lib/sendOutcome'
import { attachmentLabel, splitMmsNote } from '../lib/mmsNote'
import { useCallLauncher } from '../lib/callLauncher'
import { hasRecording } from '../lib/callPlayer'
import { formatPhone } from '../lib/phone'
import { useOurLine } from '../lib/useOurLine'
import { useIsPhone } from '../lib/viewport'

/**
 * Rebuilt from capture/spec.py geometry (captures/conversations, 1440x900).
 * The earlier label-only audit could not see icons or spacing, so this view read
 * as a different product despite matching fonts. Measured values used here:
 *
 *  icon rail      x=232..268, 36x36 buttons, 20x20 icons, y=116 then 48px pitch
 *  "Team inbox"   16px/600 rgb(16,24,40) at x=294 y=118.4
 *  header icons   24x24 at x=522.2 and x=555.2 (filter, sort) — icons, not buttons
 *  tabs           icon 20x20 at y=156, label 14px/500 at y=180, pitch 71.8, w 63.8
 *                 active rgb(16,24,40), inactive rgb(71,84,103)
 *  unread badge   18x15, 10px/600, #fff on rgb(21,112,239), radius 4px
 *  "Select all"   14px/500 rgb(71,84,103) at y=222
 *  row            pitch 89.2; phone 14px/**700** rgb(71,84,103);
 *                 date 12px/400 rgb(102,112,133); count badge on rgb(21,94,239)
 *                 radius 4px; channel label 14px/400 rgb(102,112,133);
 *                 star 14x14 rgb(152,162,179)
 *  thread header  phone 16px/500 rgb(16,24,40); five 24x24 icons from x=852, 40px pitch
 *  date divider   13px/500 rgb(71,84,103) + 16x16 calendar icon
 *  "New" divider  14px/500 rgb(41,112,255)
 *  composer       tray bg #F7F9FD, inner white, radius 4px, height 40
 */
const TABS = [
  { key: 'unread', label: 'Unread', Icon: IconMail },
  { key: 'all', label: 'All', Icon: IconInbox },
  { key: 'recent', label: 'Recent', Icon: IconClock },
  { key: 'starred', label: 'Starred', Icon: IconStar },
] as const

/**
 * The icon rail. Measured: 36x36 buttons at x=232, 20x20 icons, 48px pitch —
 * unchanged. What changed is that the six rows now do something.
 *
 * `key` is what `railActive` reads, so the highlight is derived from the state
 * actually applied to the list rather than from a `rail` index nothing else
 * looked at. `blocked` is the reason a row is dead, shown on hover; the row
 * renders disabled rather than vanishing, the precedent set by the Internal
 * Comment filter row and the Restore opportunities menu item.
 */
const RAIL = [
  { key: 'conversations', Icon: IconChat, label: 'Conversations' },
  // `aria` overrides the accessible name where the measured tooltip would
  // collide with another control on the same screen. The sidebar's ctrl+K row
  // is also called "Search", and these two do different jobs: that one finds
  // anything anywhere, this one narrows the list beside it. The visible
  // tooltip is untouched.
  {
    key: 'search', Icon: IconSearch, label: 'Search',
    aria: 'Search this inbox',
  },
  { key: 'mine', Icon: IconUser, label: 'Assigned to me' },
  { key: 'team', Icon: IconUsers, label: 'Team inbox' },
  {
    key: 'filters', Icon: IconFunnel, label: 'Filters',
    // The one row left dead, deliberately. It duplicates the toolbar's "Filter
    // conversations" icon, and THAT control is itself unimplemented — GHL's
    // measured filter builder (Filter Type / Is / Value, AND/OR, Cancel/Apply)
    // does not exist here. Wiring this one would mean inventing a second filter
    // model for the rail to own, which is precisely the forked state the rest
    // of this rail avoids.
    blocked: 'Filter conversations is not built — GHL’s filter builder is not '
      + 'implemented, and the toolbar filter beside the list is the control it '
      + 'would share.',
  },
  { key: 'unread', Icon: IconEye, label: 'Unread only' },
] as const

const SORTS = [
  { key: 'latest', label: 'Latest - All Messages' },
  { key: 'oldest', label: 'Oldest - All Messages' },
  { key: 'latest_manual', label: 'Latest - Manual Messages' },
  { key: 'oldest_manual', label: 'Oldest - Manual Messages' },
  { key: 'sla_overdue', label: 'Longest SLA Overdue' },
  { key: 'sla_next', label: 'Next SLA Target' },
]

const FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'conversations', label: 'Conversations' },
  { key: 'activities', label: 'Activities' },
  { key: 'sms', label: 'SMS' },
  { key: 'call', label: 'Call' },
  { key: 'whatsapp', label: 'WhatsApp', unimplemented: true },
  { key: 'internal_comment', label: 'Internal Comment' },
  { key: 'contact', label: 'Contacts' },
  { key: 'appointment', label: 'Appointments' },
  { key: 'opportunity', label: 'Opportunities' },
  { key: 'payment', label: 'Payments' },
  { key: 'invoice', label: 'Invoice' },
  { key: 'ai_logs', label: 'AI Action Logs', unimplemented: true },
  { key: 'sla', label: 'SLA', unimplemented: true },
  { key: 'wa_perm', label: 'WhatsApp Permission', unimplemented: true },
]

const dayLabel = (iso: string) =>
  new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
const timeLabel = (iso: string) =>
  new Date(iso).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' })

function IconBtn({
  children, title, onClick, size = 24, disabled = false,
}: {
  children: React.ReactNode
  title: string
  onClick?: () => void
  size?: number
  /**
   * A control a role may not use renders DISABLED with a title saying why, never
   * as a form that 403s on submit -- the precedent set by d1f7c50 / b943f4b and
   * followed by the Internal Comment row three inches away. Only the cursor and
   * the opacity change, so the measured 24x24 geometry is untouched.
   */
  disabled?: boolean
}) {
  return (
    <button
      title={title}
      aria-label={title}
      onClick={onClick}
      disabled={disabled}
      className="flex items-center justify-center"
      style={{
        width: size, height: size, color: 'rgb(71,84,103)',
        ...(disabled ? { opacity: 0.4, cursor: 'not-allowed' } : {}),
      }}
    >
      {children}
    </button>
  )
}

function Dropdown({
  items, value, onPick, onClose, right = false, up = false,
}: {
  items: { key: string; label: string; unimplemented?: boolean; blocked?: string }[]
  value: string
  onPick: (k: string) => void
  onClose: () => void
  right?: boolean
  /**
   * Open upward. The composer's channel picker sits on the last 40px of the
   * viewport, so a menu dropped below it renders outside the thread pane and is
   * clipped away entirely -- the same class of bug as the missing `top` below,
   * at the other end of the window.
   */
  up?: boolean
}) {
  return (
    <div
      role="menu"
      className={`absolute z-30 bg-white ${up ? 'mb-1' : 'mt-1'}`}
      style={{
        // `top` must be set explicitly. Without it the menu falls back to its static
        // position, and its `relative` parent is a flex row with `items-center`, so the
        // menu is vertically CENTRED on the 24px icon row and overflows upward off the
        // top of the window. 100% drops it below the row, where `mt-1` spaces it.
        // Written as two literal properties rather than one computed key, so the
        // anchoring stays greppable — test_frontend_layout reads this style block.
        top: up ? undefined : '100%',
        bottom: up ? '100%' : undefined,
        [right ? 'right' : 'left']: 0,
        minWidth: 224,
        borderRadius: 8,
        border: '1px solid rgb(234,236,240)',
        boxShadow: '0 12px 16px -4px rgba(16,24,40,0.08)',
        padding: 4,
      } as React.CSSProperties}
    >
      {items.map((it) => {
        // Two reasons a row can be dead, and they say different things. Either
        // way it renders disabled rather than absent -- the precedent set by Add
        // Contact and the Actions tab (DECISIONS.md): a gap the user can see
        // beats a menu that quietly gets shorter, and beats clicking into a 403.
        const off = it.unimplemented || Boolean(it.blocked)
        return (
          <button
            key={it.key}
            role="menuitem"
            disabled={off}
            title={it.blocked
              ?? (it.unimplemented ? 'Present in GHL, not implemented in v1' : undefined)}
            onClick={() => { if (!off) { onPick(it.key); onClose() } }}
            className="block w-full text-left"
            style={{
              padding: '8px 12px',
              borderRadius: 6,
              fontSize: 14,
              color: off ? 'rgb(152,162,179)' : 'rgb(52,64,84)',
              backgroundColor: value === it.key ? 'rgb(239,244,255)' : 'transparent',
              cursor: off ? 'not-allowed' : 'pointer',
            }}
          >
            {it.label}
          </button>
        )
      })}
    </div>
  )
}

/**
 * A call row used to say "Call completed" unconditionally, which was true of every
 * call in the database while the only ones were inbound records the feed had already
 * closed out. It is not true now: the thread can place an outbound call, and that
 * call has no outcome until it has one. A missed call labelled "completed" is
 * precisely the kind of wrong the owner would catch before we did.
 */
const CALL_TONE: Record<string, string> = {
  completed: 'rgb(18,183,106)',
  'no-answer': 'rgb(181,71,8)',
  busy: 'rgb(181,71,8)',
  voicemail: 'rgb(102,112,133)',
  failed: 'rgb(180,35,24)',
}

const CALL_WORD: Record<string, string> = {
  completed: 'completed',
  'no-answer': 'no answer',
  busy: 'busy',
  voicemail: 'went to voicemail',
  failed: 'failed',
}

function callLabel(e: ThreadEvent): string {
  const way = e.direction === 'INBOUND' ? 'Inbound call' : 'Outbound call'
  const word = e.call_status ? CALL_WORD[e.call_status] ?? e.call_status : null
  return word ? `${way} ${word}` : way
}

/**
 * How each delivery state reads under a message, and in what colour.
 *
 * The owner's requirement was "i want to know if the text arrived or not", so the
 * six states have to stay six states on the screen:
 *
 *  - QUEUED/SENT are on the way and not yet confirmed — grey, no alarm.
 *  - DELIVERED is the only one that means it arrived — green, and the only one
 *    allowed to say so.
 *  - FAILED and REFUSED both mean it did not arrive, and they are kept apart
 *    because the answer differs: FAILED might work on a retry, REFUSED will not
 *    until something is switched on. Both carry `delivery_detail` beside them.
 *  - LOGGED_ONLY is the stub transport. It keeps saying "not sent" in plain words
 *    so a recorded-only message can never be mistaken for a real one sitting in the
 *    same thread as real ones.
 *
 * An unknown status (a state added on the server before this file catches up) falls
 * through to the raw word rather than being hidden — an unexplained label is a
 * question someone asks; a silently dropped one is a message that looks delivered.
 */
const DELIVERY: Record<string, { label: string; color: string }> = {
  QUEUED: { label: 'queued', color: 'rgb(102,112,133)' },
  SENT: { label: 'sent', color: 'rgb(102,112,133)' },
  DELIVERED: { label: 'delivered', color: 'rgb(2,122,72)' },
  FAILED: { label: 'failed — not delivered', color: 'rgb(180,35,24)' },
  REFUSED: { label: 'not sent', color: 'rgb(181,71,8)' },
  LOGGED_ONLY: { label: 'not sent (recorded only)', color: 'rgb(102,112,133)' },
  PENDING: { label: 'pending', color: 'rgb(102,112,133)' },
}

/**
 * Which phone system and which line carried this event.
 *
 * A thread can now hold events from TWO phone systems at once: the BulkVS number
 * this CRM sends from, and the OpenPhone line the company is migrating away from,
 * mirrored read-only by owen-main. An operator who cannot tell them apart cannot
 * answer the question that actually matters -- which number does this customer
 * know us by? -- and might reply on a line the customer has never seen.
 *
 * Renders NOTHING when the source was not recorded. Every event written before the
 * mirror existed has no observed source, and defaulting those to "BulkVS" would put
 * a guess on a customer's record to make the UI look tidier.
 *
 * OpenPhone is tinted (amber) and BulkVS is not. The asymmetry is deliberate rather
 * than decorative: BulkVS is the normal case and needs no attention, while an
 * OpenPhone row is the one that changes what a reply means.
 */
const SOURCE_TONE: Record<string, { fg: string; bg: string }> = {
  OpenPhone: { fg: 'rgb(181,71,8)', bg: 'rgb(254,240,199)' },
  BulkVS: { fg: 'rgb(71,84,103)', bg: 'rgb(242,244,247)' },
}

/**
 * The name the owner uses for each system (2026-09-13). OpenPhone rebranded as Quo;
 * the feed still says "OpenPhone" on the wire, and the screen says what he calls it.
 */
const SOURCE_LABEL: Record<string, string> = { OpenPhone: 'Quo', BulkVS: 'BulkVS' }

/** Does this event come through the Quo (OpenPhone) line? */
export const isQuo = (e: Pick<ThreadEvent, 'source_system'>) =>
  e.source_system === 'OpenPhone' || e.source_system === 'Quo'

export function SourceChip({ e }: { e: ThreadEvent }) {
  if (!e.source_system && !e.source_number) return null
  const system = e.source_system ?? ''
  const tone = SOURCE_TONE[isQuo(e) ? 'OpenPhone' : system] ?? SOURCE_TONE.BulkVS
  const line = e.source_number ? formatPhone(e.source_number) : ''
  // Both facts, in one chip: the system names WHICH app owns it, the number names
  // the line the customer actually dialled or was texted from.
  const label = [SOURCE_LABEL[system] ?? system, line].filter(Boolean).join(' · ')
  return (
    <span
      title={isQuo(e)
        ? `Through Quo ${line} — read-only here. A reply from here goes out on the BulkVS number.`
        : `Sent and received on ${line || 'the BulkVS line'}.`}
      style={{
        marginLeft: 6, padding: '1px 6px', borderRadius: 10, fontSize: 11,
        color: tone.fg, backgroundColor: tone.bg, whiteSpace: 'nowrap',
      }}
    >
      {label}
    </span>
  )
}

function DeliveryNote({ e, onRetry, retrying }: {
  e: ThreadEvent
  onRetry?: (e: ThreadEvent) => void
  retrying?: boolean
}) {
  // Inbound messages and internal notes are delivered to nobody, so they carry no
  // status and get no line.
  if (!e.delivery_status) return null
  const known = DELIVERY[e.delivery_status]
  const label = known?.label ?? e.delivery_status.toLowerCase().replace(/_/g, ' ')
  const color = known?.color ?? 'rgb(102,112,133)'
  const explain = deliveryExplanation(e.delivery_status, e.delivery_detail)
  return (
    <>
      <span data-testid="delivery-status" data-status={e.delivery_status} style={{ color }}>
        {' '}· {label}
      </span>
      {explain && (
        // The reason gets its own line rather than being appended to the timestamp
        // row: these are whole sentences ("This number has opted out of texts"), and
        // squeezing one onto the end of "10:42 AM · not sent" produces a line nobody
        // finishes reading.
        <div data-testid="delivery-detail" style={{ color, marginTop: 2, maxWidth: 460 }}>
          {explain}
          {onRetry && canRetry(e) && (
            <button type="button" onClick={() => onRetry(e)} disabled={retrying}
              className="inline-flex items-center gap-1"
              style={{ marginLeft: 8, fontSize: 12, fontWeight: 600, color: 'rgb(0,78,235)',
                opacity: retrying ? 0.5 : 1 }}>
              <IconRetry size={12} color="rgb(0,78,235)" />
              {retrying ? 'Sending…' : 'Retry'}
            </button>
          )}
        </div>
      )}
    </>
  )
}

function EventBubble({ e, onRetry, retrying, who, onPicturesChanged }: {
  e: ThreadEvent
  onRetry?: (e: ThreadEvent) => void
  retrying?: boolean
  /** Who the customer is on this thread, for the picture viewer's header. */
  who?: string
  onPicturesChanged?: () => void
}) {
  const inbound = e.direction === 'INBOUND'
  const isActivity = !['SMS', 'EMAIL', 'CALL', 'INTERNAL_COMMENT'].includes(e.type)

  if (isActivity) {
    return (
      <div className="my-3 flex justify-center">
        <div style={{
          fontSize: 12, color: 'rgb(102,112,133)',
          backgroundColor: 'rgb(242,244,247)', borderRadius: 16, padding: '4px 12px',
        }}>
          {e.body} · {timeLabel(e.occurred_at)}
          <SourceChip e={e} />
        </div>
      </div>
    )
  }

  return (
    <div className={`my-2 flex items-end gap-2 ${inbound ? 'justify-start' : 'justify-end'}`}>
      {inbound && (
        <div
          className="flex shrink-0 items-center justify-center"
          style={{
            width: 28, height: 28, borderRadius: '50%',
            backgroundColor: 'rgb(185,230,254)', fontSize: 11,
            color: 'rgb(71,84,103)',
          }}
        >
          +1
        </div>
      )}
      <div>
        <div style={{
          maxWidth: 460, borderRadius: 8, padding: '10px 12px', fontSize: 14,
          backgroundColor: inbound ? 'rgb(242,244,247)' : 'rgb(239,244,255)',
          color: 'rgb(52,64,84)',
        }}>
          {e.type === 'CALL' ? (
            <div>
              {/* measured: "Call completed" 14px/400 rgb(16,24,40), then a player
                  row: play, seek bar, 0:00 / 0:13, 1x. A call with no recording
                  gets no player at all — never a dead "0:00 / 0:00". */}
              <div className="flex items-center gap-1"
                style={{ fontSize: 14, fontWeight: 400, color: 'rgb(16,24,40)' }}>
                <IconPhone size={14} color={CALL_TONE[e.call_status ?? ''] ?? 'rgb(102,112,133)'} />
                {callLabel(e)}
              </div>
              {hasRecording(e) && (
                <CallRecordingPlayer src={e.recording_url as string}
                  knownDuration={e.duration_seconds} />
              )}
              {e.transcript && (
                // Quo transcribes its calls, and so does the AI agent's own runtime; the
                // words are part of the record either way.
                <details style={{ marginTop: 6, fontSize: 13, color: 'rgb(71,84,103)' }}>
                  <summary style={{ cursor: 'pointer', color: 'rgb(0,78,235)' }}>Transcript</summary>
                  <div style={{ whiteSpace: 'pre-wrap', marginTop: 4 }}>{e.transcript}</div>
                </details>
              )}
              {/* An AI agent answered this one: who, how it ended, and what it wrote
                  down (2026-09-22). Draws nothing for every other call. */}
              <AiCallRecord call={e.ai_call} />
            </div>
          ) : (
            <MessageBody
              body={e.body}
              pictures={e.attachments ?? []}
              who={inbound ? (who ?? 'Customer') : 'You'}
              when={timeLabel(e.occurred_at)}
              onPicturesChanged={onPicturesChanged}
            />
          )}
        </div>
        <div style={{ fontSize: 12, color: 'rgb(102,112,133)', marginTop: 4 }}>
          {timeLabel(e.occurred_at)}
          <SourceChip e={e} />
          <AiAuthorChip author={(e as ThreadEvent & { ai_author?: string | null }).ai_author} />
          <DeliveryNote e={e} onRetry={onRetry} retrying={retrying} />
        </div>
      </div>
    </div>
  )
}

/**
 * A text's words, and its pictures (2026-09-16).
 *
 * The machine note owen-main appends — "[2 attachments — view in OWEN]" — is stripped
 * either way (`lib/mmsNote.ts`); it is a marker, not something a customer wrote. What
 * replaces it depends on what we actually have:
 *
 *   * the pictures themselves, when the CRM holds them — the ordinary case since the
 *     fetch shipped, including the ones that are still on their way or could not be had,
 *     which say so individually and keep the words intact;
 *   * the count, from the note alone, for a message ingested before this existed. Kept
 *     rather than dropped: "2 pictures" is a fact about that conversation, and a bubble
 *     that silently lost it would read as though the customer sent nothing.
 */
function MessageBody({ body, pictures, who, when, onPicturesChanged }: {
  body: string | null
  pictures?: Attachment[]
  who?: string
  when?: string
  onPicturesChanged?: () => void
}) {
  const { text, attachments } = splitMmsNote(body)
  const have = pictures ?? []
  return (
    <div>
      {text && <div style={{ whiteSpace: 'pre-wrap' }}>{text}</div>}
      {have.length > 0 && (
        <MessageAttachments items={have} who={who ?? 'Customer'} when={when ?? ''}
          onChanged={onPicturesChanged} />
      )}
      {have.length === 0 && attachments > 0 && (
        <div data-testid="mms-attachments" className="flex items-center gap-1"
          style={{ marginTop: text ? 6 : 0, fontSize: 13, color: 'rgb(71,84,103)' }}>
          <IconPaperclip size={14} color="rgb(71,84,103)" />
          {attachmentLabel(attachments)}
        </div>
      )}
    </div>
  )
}

export function ConversationsPage({ user, focus }: { user: Me; focus?: Focus | null }) {
  const [tab, setTab] = useState<string>('all')
  const [sort, setSort] = useState('latest')
  const [filter, setFilter] = useState('all')
  // A row KEY ("c12" / "n3"), not an id: contact threads and number-only threads
  // share the list and their ids come from different tables.
  const [selected, setSelected] = useState<string | null>(null)
  // Phone layout (2026-12-21): one pane at a time — the inbox, the open thread, or the
  // contact panel — with Back in the thread's header. A desktop draws all three as measured.
  const phone = useIsPhone()
  const [pane, setPane] = useState<'list' | 'thread' | 'details'>('list')
  useEffect(() => { setPane(selected ? 'thread' : 'list') }, [selected])
  const [draft, setDraft] = useState('')
  // Pictures attached to the message being typed (2026-09-16). Uploaded on pick so they can
  // be previewed and so a refusal arrives before the operator presses Send; see
  // components/AttachPictures.tsx.
  const tray = usePictureTray()
  // The line a reply from this CRM actually leaves on, as the SERVER has it configured.
  //
  // It used to be read off the newest outbound event on the thread, falling back to a
  // hard-coded DID. Both are now wrong for the same reason: the owner moved the CRM to a
  // new number on 2026-09-16, so the line an OLD message went out on is not the line the
  // next one will. The banner's whole job is to name the number the customer is about to
  // see, and only the server knows it.
  //
  // Old events keep their own number: `SourceChip` reads `e.source_number`, never this.
  const ourNumber = useOurLine()
  const [showSort, setShowSort] = useState(false)
  const [showFilter, setShowFilter] = useState(false)
  // The rail has NO state of its own. Scope is the only thing it owns; "Unread
  // only" writes `tab`, the same state the tab row writes, and the highlight is
  // derived from both. Two controls with two copies of one setting drift apart.
  const [scope, setScope] = useState<InboxScope>('team')
  const [q, setQ] = useState('')
  const [searching, setSearching] = useState(false)
  const [checked, setChecked] = useState<string[]>([])
  // "Add as contact" opened from the thread header (the panel has its own button).
  const [addingContact, setAddingContact] = useState(false)
  const [composerType, setComposerType] = useState<SendableType>('SMS')
  const [showComposerType, setShowComposerType] = useState(false)
  const [sending, setSending] = useState(false)
  // One place for whatever the last action wants to tell the operator: a refused
  // send, a call that is ringing, a suppression. Rendered above the composer.
  // `for` pins a note to the thread it is about (a row key), so opening another thread does
  // not leave "Not sent…" hanging over a conversation it says nothing about.
  const [note, setNote] = useState<{ text: string; bad: boolean; for?: string | null } | null>(null)
  const [calling, setCalling] = useState(false)
  // "Call a number" (2026-09-14): the dialer modal.
  const [dialing, setDialing] = useState(false)
  // "New message" to any number (2026-09-15): its modal, and the failed text being re-sent.
  const [composing, setComposing] = useState(false)
  const [retryingId, setRetryingId] = useState<number | null>(null)
  const { launch } = useCallLauncher()
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  // Is this tab in front? A thread left open on a background tab must keep its
  // badge when a text arrives -- nobody read it. See `shouldMarkRead`.
  const [visible, setVisible] = useState(
    () => typeof document === 'undefined' || document.visibilityState === 'visible')
  // The (conversation, count) pair already asked about, so an effect that re-runs
  // for an unrelated reason does not fire a second PATCH, and a REFUSED one is
  // not retried every ten seconds against a server that has already said no.
  const asked = useRef<string | null>(null)
  const qc = useQueryClient()

  // Internal notes are STAFF-only as of 2026-09-10 (DECISIONS.md), and the
  // backend answers a TECH's ?filter=internal_comment with 403. Disable the row
  // rather than let them pick it and read an error.
  const filters =
    user.role === 'TECH'
      ? FILTERS.map((f) =>
          f.key === 'internal_comment'
            ? { ...f, blocked: 'Internal notes are staff-only' }
            : f,
        )
      : FILTERS

  // The ctrl+K palette asked for one record. Opening it here, rather than
  // teaching the palette how each page's detail panel works, keeps a searched
  // record and a clicked row on exactly the same path.
  useEffect(() => {
    if (!focus) return
    // The palette names a CONVERSATION id; its row key is "c<id>". The deep link
    // (/conversations?thread=) names the row key itself, which may be a number thread's "n<id>".
    setSelected(focus.key ?? `c${focus.id}`)
    // The palette searches the whole account, so the thread it just asked for
    // can easily sit outside the scope or the search the inbox is narrowed to.
    // Widen back to the team inbox rather than open a thread the list cannot
    // show — the alternative is a selection the next effect immediately drops.
    setScope('team')
    setQ('')
    setSearching(false)
  }, [focus])

  /**
   * Inbound activity has to appear without a manual reload, and POLLING is the
   * mechanism — deliberately, not for lack of alternatives.
   *
   * A websocket or SSE would be the reflex, and both are the wrong trade here: the
   * app is four users in one office, it sits behind the shared Traefik with no
   * websocket route configured, and the API is a synchronous FastAPI app with no
   * pub/sub of any kind. A push channel would mean new infrastructure on the server
   * and a reconnect/backoff state machine in the client, to deliver rows that a
   * `SELECT` already returns in single-digit milliseconds against a 13-contact
   * database.
   *
   * Ten seconds is the compromise: a missed call's auto-text-back and the inbound
   * SMS after it land while the dispatcher is still looking at the thread, and the
   * cost is six requests a minute per open tab. `refetchOnWindowFocus` is what
   * actually covers the common case — coming back to the tab shows current data
   * immediately rather than up to ten seconds late.
   */
  const LIVE = { refetchInterval: 10_000, refetchOnWindowFocus: true } as const

  // Scope and the search term are part of the key, so switching either does not
  // show the previous set while the new one loads.
  const convs = useQuery({
    queryKey: ['conversations', tab, sort, scope, q.trim()],
    queryFn: () => listConversations(tab, sort, scope === 'mine' ? 'me' : 'all', q),
    ...LIVE,
  })
  const active = selected ?? convs.data?.[0]?.key ?? null
  const current: ConversationSummary | undefined = convs.data?.find((c) => c.key === active)
  const events = useQuery({
    queryKey: ['events', active, filter],
    queryFn: () => listThreadEvents(current as ConversationSummary, filter),
    enabled: current != null,
    ...LIVE,
  })
  const isNumber = current?.kind === 'number'

  useEffect(() => {
    const on = () => setVisible(document.visibilityState === 'visible')
    document.addEventListener('visibilitychange', on)
    return () => document.removeEventListener('visibilitychange', on)
  }, [])

  /**
   * Narrowing the inbox can drop the open thread out of the list.
   *
   * Falling back to the first row of what is now showing beats leaving the pane
   * rendering a thread the list no longer contains — the header would read "—"
   * and the contact panel would vanish, which looks like a broken screen rather
   * than a filter doing its job. `isFetching` guards the frame between changing
   * the scope and the new rows arriving, where the old data is still in hand.
   */
  useEffect(() => {
    if (selected == null || convs.isFetching || !convs.data) return
    if (!convs.data.some((c) => c.key === selected)) setSelected(null)
  }, [selected, convs.data, convs.isFetching])

  /**
   * The rail. Every branch writes state that already exists somewhere else on
   * the screen, except the scope, which is the rail's own.
   */
  const onRail = (key: RailKey) => {
    if (key === 'search') {
      // Closing the search clears it, so the rail's highlight and the list
      // cannot end up saying different things about whether a query is applied.
      if (searching) { setSearching(false); setQ('') } else setSearching(true)
    } else if (key === 'mine' || key === 'team') {
      setScope(key === 'mine' ? 'mine' : 'team')
    } else if (key === 'unread') {
      // THE SAME `tab` the Unread tab writes. Not a parallel "unread only"
      // flag: two of those drift, and the one nobody fixed wins silently.
      setTab((t) => (t === 'unread' ? 'all' : 'unread'))
    }
    // 'conversations' is the screen you are already on, and 'filters' is
    // disabled — neither has anything to do.
  }

  /**
   * What the thread was holding when it was opened, captured BEFORE the badge is
   * cleared.
   *
   * The measured "New" divider is drawn from the unread count, so clearing the
   * count on open would delete a measured element from the screen by a side
   * door: the divider would exist only in the instant before the PATCH came
   * back. The snapshot keeps it for as long as the thread stays open, which is
   * also what it means -- "this is where you were up to".
   */
  const [openedWith, setOpenedWith] = useState<{ id: string; unread: number } | null>(null)
  useEffect(() => {
    if (active == null) { setOpenedWith(null); return }
    // Wait for the row: on a cold load `current` is undefined for a frame, and a
    // snapshot of 0 taken then would stick for the whole visit.
    if (!current) return
    setOpenedWith((s) =>
      s && s.id === active ? s : { id: active, unread: current.unread_count })
  }, [active, current])

  /**
   * Mark one thread read: ask the server, and only then clear the badge.
   *
   * `update.apply` is applied to EVERY cached conversation list rather than just
   * the one on screen -- the cache is keyed by (tab, sort), so the Unread tab's
   * copy of this row would otherwise still be carrying the old count when the
   * user switches to it. Nothing else is invalidated; the list refetch below is
   * the only request this triggers beyond the PATCH itself.
   */
  const markRead = async (key: string): Promise<boolean> => {
    const row = convs.data?.find((c) => c.key === key)
    if (!row) return false
    const update = await markConversationRead(key, () => patchThread(row, { read: true }))
    qc.setQueriesData<ConversationSummary[]>({ queryKey: ['conversations'] }, update.apply)
    if (update.error) {
      // The badge stays where it was -- `apply` is identity on a failure -- and
      // the operator is told, rather than being shown a cleared badge for a
      // thread the server still considers unread.
      setNote({ text: update.error.message, bad: true })
      return false
    }
    void qc.invalidateQueries({ queryKey: ['conversations'] })
    return true
  }

  /**
   * Opening a thread marks it read. So does a new message ARRIVING on a thread
   * that is already open and in front of somebody.
   *
   * That second half is a decision, and the alternative was to let the badge come
   * back: the poll raises `unread_count` and the row lights up again while the
   * dispatcher is looking straight at the message. "Unread" has to mean "nobody
   * has seen this", and somebody has -- it is on their screen, ten seconds after
   * it landed. A badge that reappears on the thread you are reading is the same
   * complaint the owner already made, arriving by a different route.
   *
   * The guard against that being wrong is `visible`: on a background tab the
   * badge stays and clears when the tab comes forward.
   *
   * There is no hover handler and no keyboard navigation in this list, so
   * "opened" and "selected" are the same event and nothing else can trigger
   * this. The first row is auto-selected when nothing is chosen, and that counts
   * as opening -- its thread is rendered in full beside the list, so a badge on
   * it would be claiming nobody had seen messages that are on screen.
   */
  const openUnread = current?.unread_count ?? 0
  useEffect(() => {
    if (!shouldMarkRead(active, openUnread, visible)) return
    const key = `${active}:${openUnread}`
    if (asked.current === key) return
    asked.current = key
    void markRead(active as string)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, openUnread, visible])

  // Switching threads must not carry a half-answered "are you sure" across to
  // the next one -- the same rule the contact panel's delete follows.
  useEffect(() => {
    setConfirmDelete(false)
    setDeleteError(null)
    setNote((n) => (n && n.for != null && n.for !== active ? null : n))
  }, [active])

  // `DELETE /api/conversations/{id}` is ADMIN. Mirror it here so the other two
  // roles are never offered a control that can only answer 403.
  const canDelete = user.role === 'ADMIN'

  const onDelete = async () => {
    if (!current || deleting) return
    setDeleting(true)
    setDeleteError(null)
    const gone = current.key
    try {
      await deleteThread(current)
      setConfirmDelete(false)
      // Close the thread first, then drop the row from every cached list, so the
      // pane is never rendering a conversation that no longer exists.
      setSelected(null)
      setChecked((s) => s.filter((x) => x !== gone))
      qc.setQueriesData<ConversationSummary[]>(
        { queryKey: ['conversations'] },
        (rows) => (rows ?? []).filter((c) => c.key !== gone))
      // Its timeline is gone too; invalidating instead would refetch a 404 over
      // a pane that is on its way out.
      qc.removeQueries({ queryKey: ['events', gone] })
      void qc.invalidateQueries({ queryKey: ['conversations'] })
      setNote(null)
    } catch (err) {
      setDeleteError(
        err instanceof ApiError ? err.message : 'The conversation could not be deleted.')
    } finally {
      setDeleting(false)
    }
  }

  // Internal notes are STAFF-only (DECISIONS.md, 2026-09-10) and the backend
  // refuses a TECH's write with 403. The same rule that disables the filter row
  // disables the composer's Internal Comment mode.
  const canWriteInternal = user.role !== 'TECH'
  const composerModes = [
    { key: 'SMS', label: 'SMS' },
    {
      key: 'INTERNAL_COMMENT',
      label: 'Internal Comment',
      blocked: canWriteInternal ? undefined : 'Internal notes are staff-only',
    },
  ]

  /**
   * Why Send is dead, or null when it is live.
   *
   * Every one of these is a condition the SERVER also enforces -- this is not the
   * gate, it is the explanation. Letting someone type a message and only then
   * discover it was never going anywhere is the failure this avoids, and it is the
   * same precedent as the disabled Internal Comment row rather than a missing one.
   */
  const sendBlocked = (): string | null => {
    if (!current) return 'No conversation selected.'
    if (composerType === 'INTERNAL_COMMENT') {
      return canWriteInternal ? null : 'Internal notes are staff-only.'
    }
    if (!current.contact_phone) return 'This contact has no phone number.'
    if (current.contact_dnd) return 'This contact is on Do Not Disturb.'
    // A number-only thread has a number by construction and no DND: DND is a
    // contact's setting. Its texts still go through the same transport and are
    // refused, logged or queued exactly as a contact's would be.
    return null
  }
  const blocked = sendBlocked()

  // Send is live when there is something to send: words, or a picture, or both.
  const sendOff = Boolean(blocked) || sending || tray.busy
    || (!draft.trim() && tray.ids.length === 0)

  /**
   * THE REPLY WARNING.
   *
   * A thread can hold mirrored OpenPhone events. The composer does not, cannot and
   * will never send through OpenPhone -- there is no OpenPhone send path anywhere in
   * this product, not even a disabled one -- so a reply typed under a text that
   * arrived on the OpenPhone line goes out on the BulkVS number instead.
   *
   * From the customer's side that is a text from a number they have never seen, in
   * the middle of a conversation they were having with a different one. The operator
   * has to know that BEFORE they type, which is why this is a banner above the box
   * and not a note beside the sent message.
   *
   * Only shown when the thread actually contains an OpenPhone event. On an ordinary
   * BulkVS thread there is nothing to warn about, and a banner that is always there
   * is a banner nobody reads.
   */
  const mirrored = events.data?.find((e) => isQuo(e))

  const onSend = async () => {
    const text = draft.trim()
    // A picture with no words is a message; the server agrees. Only both empty is nothing.
    if ((!text && !tray.ids.length) || blocked || !current || sending) return
    setSending(true)
    setNote(null)
    try {
      const r = await sendToThread(current, text, composerType, tray.ids)
      // The draft is cleared for anything that was RECORDED -- including a refusal,
      // which writes a row carrying the text. It is kept only when nothing was
      // written at all (a suppression), so the operator does not have to retype a
      // message that never existed.
      if (!r.suppressed) {
        setDraft('')
        // FORGOTTEN, not deleted: they belong to the message now, and deleting them would
        // take the pictures straight back off the thread they were just put on. A
        // SUPPRESSED send keeps them attached, so the operator can fix whatever was wrong
        // and press Send again without picking them a second time.
        tray.clear()
      }
      // "queued" and "recorded" are the only two outcomes where the message is
      // actually on its way (or was never meant to leave). Everything else -- a
      // refusal, a failure, a suppression, and the stub transport's "sent" --
      // means it did not go, and is shown as a problem rather than a confirmation.
      const went = r.reason === 'queued' || r.reason === 'recorded'
      setNote({ text: sendSentence(r.reason), bad: !went, for: current.key })
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['events', active] }),
        qc.invalidateQueries({ queryKey: ['conversations'] }),
      ])
    } catch (err) {
      setNote({
        text: err instanceof ApiError ? err.message : 'The message could not be sent.',
        bad: true,
      })
    } finally {
      setSending(false)
    }
  }

  /**
   * Send a FAILED text again. A failure means owen-main could not be reached, which a
   * retry may fix; a refusal will not, so it gets no button. The retry is a NEW message on
   * the thread — the failed one stays, because it is what happened.
   */
  const onRetry = async (e: ThreadEvent) => {
    if (!current || retryingId != null || !e.body) return
    setRetryingId(e.id)
    setNote(null)
    try {
      const r = await sendToThread(current, e.body, 'SMS')
      const went = r.reason === 'queued'
      setNote({ text: sendSentence(r.reason), bad: !went, for: current.key })
      await Promise.all([
        qc.invalidateQueries({ queryKey: ['events', active] }),
        qc.invalidateQueries({ queryKey: ['conversations'] }),
      ])
    } catch (err) {
      setNote({
        text: err instanceof ApiError ? err.message : 'The message could not be sent.',
        bad: true,
      })
    } finally {
      setRetryingId(null)
    }
  }

  /**
   * "New message" recorded a text. Open the thread it is on — the contact's, or the
   * number's own — with the inbox widened so the list can show it: a text we sent is not
   * unread and not starred, and a search or "Assigned to me" could hide a number thread.
   * The list is refetched BEFORE the row is selected, or the "selection dropped out of the
   * list" effect would clear it in the frame before the new row arrives.
   */
  const onNewMessageSent = async (r: NewMessageResult) => {
    setComposing(false)
    setNote({ text: sendSentence(r.reason), bad: r.reason !== 'queued', for: r.key })
    await qc.invalidateQueries({ queryKey: ['conversations'] })
    void qc.invalidateQueries({ queryKey: ['events'] })
    setScope('team')
    setQ('')
    setSearching(false)
    setFilter('all')
    if (tab === 'unread' || tab === 'starred') setTab('all')
    if (r.key) setSelected(r.key)
  }

  const onCall = async () => {
    if (!current || calling) return
    setCalling(true)
    setNote(null)
    try {
      // Through the launcher: when this browser's phone is Ready the call rings HERE
      // first and opens the in-call window; otherwise owen-main rings its default
      // operator, exactly as before.
      const r = await launch(
        { number: current.contact_phone, contactId: current.contact_id,
          contactName: current.contact_name, conversationId: isNumber ? null : current.id },
        (ringBrowser) => callThreadRinging(current, ringBrowser))
      setNote({ text: r.reason, bad: !r.placed })
      if (r.placed) {
        await Promise.all([
          qc.invalidateQueries({ queryKey: ['events', active] }),
          qc.invalidateQueries({ queryKey: ['conversations'] }),
        ])
      }
    } catch (err) {
      setNote({
        text: err instanceof ApiError ? err.message : 'The call could not be placed.',
        bad: true,
      })
    } finally {
      setCalling(false)
    }
  }

  // The badge over the Unread TAB counts CONVERSATIONS, because that is what the
  // tab filters. Summing unread messages made it read "2" above a list of one
  // row. The per-row badge further down keeps the message total -- there it
  // labels a single thread, so "2" means two unread texts, which is true.
  const unreadTotal = unreadTabCount(convs.data)

  /** Star / unstar — the same PATCH for either kind of thread. */
  const onStar = async () => {
    if (!current) return
    try {
      const row = await patchThread(current, { starred: !current.starred })
      qc.setQueriesData<ConversationSummary[]>(
        { queryKey: ['conversations'] },
        (rows) => rows?.map((c) => (c.key === row.key ? { ...c, starred: row.starred } : c)))
      void qc.invalidateQueries({ queryKey: ['conversations'] })
    } catch (err) {
      setNote({
        text: err instanceof ApiError ? err.message : 'The conversation could not be starred.',
        bad: true,
      })
    }
  }

  /**
   * A contact now exists with this number. The server already moved the number's
   * whole history onto the contact's thread in the same save, so the number-only row
   * is gone: open the contact's thread, which is where every one of those events is.
   */
  const onAdopted = (c: ContactDetail & { adopted_number_thread?: AdoptedThread }) => {
    setAddingContact(false)
    const conv = c.adopted_number_thread?.conversation_id
    setSelected(conv != null ? `c${conv}` : null)
    setNote({ text: `Saved ${c.name || 'the contact'}. This thread is now theirs.`, bad: false })
    void qc.invalidateQueries({ queryKey: ['conversations'] })
    void qc.invalidateQueries({ queryKey: ['events'] })
  }
  const allChecked = (convs.data ?? []).length > 0 && checked.length === convs.data!.length

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col" style={{ backgroundColor: 'rgb(249,250,251)' }}>
      {(!phone || pane === 'list') && (
        <PageTabs title="Conversations" label="Conversations views" active="Conversations"
          tabs={['Conversations', 'Manual Actions', 'Snippets', 'Trigger Links', 'Analytics', 'Settings']
            .map((t) => ({ key: t, label: t }))} />
      )}

      <div className={phone ? 'flex min-h-0 flex-1 flex-col' : 'flex min-h-0 flex-1'}>
        {/* icon rail — measured 36x36 buttons at x=232, 20x20 icons, 48px pitch. On a phone it
            is a row above the inbox, and only while the inbox is what is on screen. */}
        <div className={phone ? 'flex shrink-0 flex-row items-center gap-2 px-2 py-2'
          : 'flex shrink-0 flex-col items-center gap-3 pt-3'}
          style={phone ? { display: pane === 'list' ? undefined : 'none', overflowX: 'auto' } : { width: PANE.rail }}>
          {RAIL.map((r) => {
            // Derived, never stored. The highlight is a statement about the
            // filter actually applied to the list beside it.
            const on = railActive(r.key, { scope, tab, searching })
            const blocked = 'blocked' in r ? r.blocked : undefined
            return (
              <button
                key={r.label}
                title={blocked ?? r.label}
                aria-label={'aria' in r ? r.aria : r.label}
                aria-pressed={on}
                disabled={Boolean(blocked)}
                onClick={() => onRail(r.key)}
                className="flex items-center justify-center"
                style={{
                  width: 36, height: 36, borderRadius: 6,
                  backgroundColor: on ? 'rgb(0,78,235)' : 'transparent',
                  color: on ? '#fff' : 'rgb(52,64,84)',
                  ...(blocked ? { opacity: 0.4, cursor: 'not-allowed' } : {}),
                }}
              >
                <r.Icon size={20} color={on ? '#fff' : 'rgb(52,64,84)'} />
              </button>
            )
          })}
        </div>

        <div className={phone ? 'flex min-h-0 flex-1' : 'flex min-h-0 flex-1 gap-3 pb-3 pr-3'}>
          {/* inbox list */}
          <div className="flex shrink-0 flex-col overflow-hidden bg-white"
            style={phone
              ? { flex: 1, minWidth: 0, borderTop: '1px solid rgb(234,236,240)', display: pane === 'list' ? undefined : 'none' }
              : { width: PANE.list, borderRadius: 8, border: '1px solid rgb(234,236,240)' }}>
            <div className="flex shrink-0 items-center px-3 pt-3">
              <div style={{ fontSize: 16, fontWeight: 600, color: 'rgb(16,24,40)' }}>
                Team inbox
              </div>
              <div className="relative ml-auto flex items-center gap-2">
                {/* Call a number (2026-09-14). In the inbox header, left of the measured
                    filter and sort icons so neither moves: it is an ACTION on the inbox,
                    like GoHighLevel's compose icon in this row. The rail is the wrong
                    place — every rail row is a view whose highlight states the filter
                    applied to the list, and a dialer is not a view. */}
                {/* New message (2026-09-15): the dialer's sibling, beside it. */}
                <IconBtn title="New message" onClick={() => setComposing(true)}>
                  <IconCompose size={20} color="rgb(71,84,103)" />
                </IconBtn>
                <IconBtn title="Call a number" onClick={() => setDialing(true)}>
                  <IconPhone size={20} color="rgb(71,84,103)" />
                </IconBtn>
                <IconBtn title="Filter conversations" onClick={() => setShowFilter(false)}>
                  <IconFilter size={20} color="rgb(71,84,103)" />
                </IconBtn>
                <IconBtn title="Sort conversations" onClick={() => setShowSort((s) => !s)}>
                  <IconSort size={20} color="rgb(71,84,103)" />
                </IconBtn>
                {showSort && (
                  <Dropdown items={SORTS} value={sort} onPick={setSort} right
                    onClose={() => setShowSort(false)} />
                )}
              </div>
            </div>

            {/* In-place search. It narrows THIS list; the ctrl+K palette is the
                one that finds anything anywhere, and this is the control that
                was missing beside it.

                Rendered only while it is open, so the default screen is byte
                for byte the measured one — nothing here moves until the
                operator clicks Search on the rail. */}
            {searching && (
              <div className="shrink-0 px-3 pt-2">
                <input
                  autoFocus
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') { setQ(''); setSearching(false) }
                  }}
                  placeholder="Search this inbox by name or phone"
                  aria-label="Search conversations"
                  className="w-full outline-none"
                  style={{
                    height: 32, borderRadius: 4, padding: '0 8px', fontSize: 14,
                    border: '1px solid rgb(234,236,240)',
                  }}
                />
              </div>
            )}

            {/* tabs: icon above label, 71.8px pitch, badge on Unread */}
            <div className="flex shrink-0 px-2 pt-3">
              {TABS.map((t) => {
                const on = tab === t.key
                return (
                  <button key={t.key} onClick={() => setTab(t.key)}
                    className="relative flex flex-1 flex-col items-center justify-center"
                    style={{ paddingBottom: 8 }}>
                    <div className="relative">
                      <t.Icon size={20} color={on ? 'rgb(16,24,40)' : 'rgb(102,112,133)'} />
                      {t.key === 'unread' && unreadTotal > 0 && (
                        <span style={{
                          position: 'absolute', top: -6, left: 14,
                          minWidth: 18, height: 15, padding: '0 4px',
                          fontSize: 10, fontWeight: 600, color: '#fff',
                          backgroundColor: 'rgb(21,112,239)', borderRadius: 4,
                          display: 'flex', alignItems: 'center', justifyContent: 'center',
                        }}>{unreadTotal}</span>
                      )}
                    </div>
                    <span style={{
                      marginTop: 4, fontSize: 14, fontWeight: 500,
                      color: on ? 'rgb(16,24,40)' : 'rgb(71,84,103)',
                    }}>{t.label}</span>
                    {on && (
                      <span style={{
                        position: 'absolute', bottom: 0, left: 6, right: 6, height: 2,
                        backgroundColor: 'rgb(0,78,235)',
                      }} />
                    )}
                  </button>
                )
              })}
            </div>

            {/* Select all — measured 14px/500 rgb(71,84,103) */}
            <label className="flex shrink-0 items-center gap-2 px-3"
              style={{ height: 36, borderTop: '1px solid rgb(242,244,247)' }}>
              <input
                type="checkbox"
                checked={allChecked}
                onChange={(e) =>
                  setChecked(e.target.checked ? (convs.data ?? []).map((c) => c.key) : [])}
              />
              <span style={{ fontSize: 14, fontWeight: 500, color: 'rgb(71,84,103)' }}>
                Select all
              </span>
            </label>

            <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
              {convs.isLoading && <div className="p-3" style={{ fontSize: 14 }}>Loading…</div>}
              {/* An empty pane reads as a broken screen, so each narrowing
                  control explains its own emptiness -- a search that matched
                  nothing is a different problem from nothing being assigned to
                  you, and both are different from an empty queue. */}
              {convs.data?.length === 0 && (
                <div className="p-3" style={{ fontSize: 14, color: 'rgb(102,112,133)' }}>
                  {emptyInboxMessage({ scope, tab, searching, q })}
                </div>
              )}
              {convs.data?.map((c) => {
                const on = c.key === active
                const numberOnly = c.kind === 'number'
                return (
                  <div
                    key={c.key}
                    onClick={() => { setSelected(c.key); setPane('thread') }}
                    className="cursor-pointer"
                    style={{
                      display: 'flex', gap: 8, padding: '10px 8px', marginTop: 6,
                      borderRadius: 8,
                      border: on ? '1px solid rgb(0,78,235)' : '1px solid transparent',
                      backgroundColor: on ? 'rgb(247,249,253)' : 'transparent',
                    }}
                  >
                    <input
                      type="checkbox"
                      checked={checked.includes(c.key)}
                      onClick={(e) => e.stopPropagation()}
                      onChange={(e) =>
                        setChecked((s) =>
                          e.target.checked ? [...s, c.key] : s.filter((x) => x !== c.key))}
                      style={{ marginTop: 3 }}
                    />
                    <div className="relative shrink-0">
                      <div className="flex items-center justify-center"
                        style={{
                          width: 26, height: 26, borderRadius: '50%',
                          backgroundColor: 'rgb(185,230,254)', fontSize: 10,
                          color: 'rgb(71,84,103)',
                        }}>
                        {(c.contact_name ?? c.quo_name ?? '+1').slice(0, 2)}
                      </div>
                      <span style={{
                        position: 'absolute', right: -4, bottom: -2,
                        color: 'rgb(107,114,128)',
                      }}>
                        <IconPhone size={14} color="rgb(107,114,128)" />
                      </span>
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-start">
                        <span className="truncate" style={{
                          fontSize: 14, fontWeight: 700, color: 'rgb(71,84,103)',
                        }}>
                          {numberOnly ? (c.quo_name || c.phone_display) : (c.contact_name ?? c.contact_phone)}
                        </span>
                        {numberOnly && c.quo_name && (
                          <span className="shrink-0" style={{ marginLeft: 6 }}><FromQuo /></span>
                        )}
                        <span className="ml-auto flex items-center gap-1 pl-2">
                          <span style={{ fontSize: 12, color: 'rgb(102,112,133)' }}>
                            {dayLabel(c.last_event_at)}
                          </span>
                          {c.unread_count > 0 && (
                            <span style={{
                              minWidth: 17, height: 20, padding: '0 5px', fontSize: 12,
                              color: '#fff', backgroundColor: 'rgb(21,94,239)',
                              borderRadius: 4, display: 'flex', alignItems: 'center',
                              justifyContent: 'center',
                            }}>{c.unread_count}</span>
                          )}
                        </span>
                      </div>
                      <div className="mt-1 flex items-center">
                        <span style={{ fontSize: 14, color: 'rgb(102,112,133)' }}>
                          {c.contact_phone}
                        </span>
                        {numberOnly && <span className="ml-2"><NotAContactPill /></span>}
                        <span className="ml-auto">
                          {c.starred
                            ? <IconStarFilled size={14} color="rgb(247,144,9)" />
                            : <IconStar size={14} color="rgb(152,162,179)" />}
                        </span>
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          </div>

          {/* thread */}
          <div className="flex min-w-0 flex-1 flex-col overflow-hidden bg-white"
            style={phone ? { display: pane === 'thread' ? undefined : 'none' }
              : { borderRadius: 8, border: '1px solid rgb(234,236,240)' }}>
            <div className="flex shrink-0 items-center gap-2"
              style={{ height: 56, borderBottom: '1px solid rgb(234,236,240)', padding: phone ? '0 8px 0 4px' : '0 4px' }}>
              {phone && (
                <button type="button" aria-label="Back to the inbox" onClick={() => setPane('list')}
                  className="flex shrink-0 items-center justify-center" style={{ width: 40, height: 40, borderRadius: 10 }}>
                  <IconChevronLeft size={22} color="rgb(52,64,84)" />
                </button>
              )}
              <div className="flex items-center justify-center shrink-0"
                style={{
                  width: 28, height: 28, borderRadius: '50%',
                  backgroundColor: 'rgb(185,230,254)', fontSize: 11,
                  color: 'rgb(71,84,103)',
                }}>+1</div>
              {/* Title and, on a number-only thread, its extras share one box that
                  takes the header's spare width and clips — so a long name can never
                  push the measured icon row, or the panel beside it, off screen. */}
              <div className="flex items-center gap-2 overflow-hidden"
                style={{ flex: '1 1 0%', minWidth: 0, width: 0 }}>
              <div className="truncate" style={{
                fontSize: 16, fontWeight: 500, color: 'rgb(16,24,40)', minWidth: 0,
              }}>
                {isNumber
                  ? current?.phone_display
                  : (current?.contact_name ?? current?.contact_phone ?? '—')}
              </div>
              {/* A number-only thread's header is its NUMBER and the one action that
                  changes what it is. Quo's name and the not-a-contact marker are on
                  the row and in the panel beside it; at 1440 the header has room for
                  the number, the button and the measured icon row, and no more. */}
              {isNumber && current && (
                <>
                  <button
                    onClick={() => setAddingContact(true)}
                    disabled={!canAddContact(user)}
                    title={canAddContact(user)
                      ? 'Save this number as a contact — its history moves with it'
                      : 'Only staff can add contacts'}
                    className="flex shrink-0 items-center gap-1"
                    style={{
                      marginLeft: 4, height: 28, padding: '0 10px', borderRadius: 6,
                      whiteSpace: 'nowrap',
                      fontSize: 13, fontWeight: 500, color: 'rgb(0,78,235)',
                      border: '1px solid rgb(178,204,255)', backgroundColor: '#fff',
                      ...(canAddContact(user) ? {} : { opacity: 0.5, cursor: 'not-allowed' }),
                    }}
                  >
                    <IconPlus size={14} color="rgb(0,78,235)" />
                    Add as contact
                  </button>
                </>
              )}
              </div>
              {/* five 24x24 icons at a 40px pitch — measured x=852..1036 */}
              <div className="relative ml-auto flex items-center" style={{ gap: phone ? 10 : 16 }}>
                {phone && current && (
                  <IconBtn title={isNumber ? 'Number details' : 'Contact details'} onClick={() => setPane('details')}>
                    <IconUser size={22} color="rgb(71,84,103)" />
                  </IconBtn>
                )}
                <IconBtn title="Filter messages" onClick={() => setShowFilter((s) => !s)}>
                  <span className="flex items-center">
                    <IconChat size={24} color="rgb(71,84,103)" />
                    <IconChevronDown size={16} color="rgb(29,41,57)" />
                  </span>
                </IconBtn>
                {/* Click-to-call. owen-main rings an operator's handset first and
                    then the customer, and bridges them -- so this places a real
                    call without a browser softphone. */}
                <IconBtn
                  title={calling
                    ? 'Placing the call…'
                    : 'Call %s'.replace('%s', current?.contact_phone ?? 'this contact')}
                  disabled={current == null}
                  onClick={() => void onCall()}
                >
                  <IconPhone size={24}
                    color={calling ? 'rgb(152,162,179)' : 'rgb(71,84,103)'} />
                </IconBtn>
                <IconBtn
                  title={current?.starred ? 'Remove from Favorites' : 'Add to Favorites'}
                  disabled={current == null}
                  onClick={() => void onStar()}
                >
                  {current?.starred
                    ? <IconStarFilled size={24} color="rgb(247,144,9)" />
                    : <IconStar size={24} color="rgb(71,84,103)" />}
                </IconBtn>
                {/* Was decorative. It now runs exactly the same PATCH that opening
                    the thread does, so the two can never disagree about what
                    "read" means. */}
                <IconBtn
                  title="Mark as read"
                  disabled={active == null}
                  onClick={() => {
                    if (active == null) return
                    // Clear the guard: this is a person asking, so it must go to
                    // the server even if the same (thread, count) was tried and
                    // refused a moment ago.
                    asked.current = null
                    void markRead(active)
                  }}
                >
                  <IconMail size={24} color="rgb(71,84,103)" />
                </IconBtn>
                <IconBtn
                  title={canDelete
                    ? 'Delete Conversation'
                    : 'Only an admin can delete a conversation'}
                  disabled={!canDelete || active == null}
                  onClick={() => { setDeleteError(null); setConfirmDelete(true) }}
                >
                  <IconTrash size={24}
                    color={canDelete ? 'rgb(71,84,103)' : 'rgb(152,162,179)'} />
                </IconBtn>
                {showFilter && (
                  <Dropdown items={filters} value={filter} onPick={setFilter} right
                    onClose={() => setShowFilter(false)} />
                )}
              </div>
            </div>

            {/* The confirmation names the contact and how much correspondence is
                about to go. A bare "are you sure" tells the person nothing they
                did not already know, and this is irreversible: there is no soft
                delete anywhere in this codebase (DECISIONS.md). */}
            {confirmDelete && current && (
              <div
                role="dialog"
                aria-label="Delete conversation"
                className="shrink-0"
                style={{
                  margin: 12, padding: 12, borderRadius: 8,
                  backgroundColor: 'rgb(254,243,242)',
                  border: '1px solid rgb(253,162,155)',
                }}
              >
                <div style={{ fontSize: 13, color: 'rgb(180,35,24)' }}>
                  Delete the conversation with{' '}
                  <strong>
                    {isNumber
                      ? current.phone_display
                      : (current.contact_name ?? current.contact_phone ?? 'this contact')}
                  </strong>
                  {' '}and all {current.event_count}{' '}
                  {current.event_count === 1 ? 'message' : 'messages'} on it —
                  texts, calls, recordings and internal notes? This cannot be undone.
                </div>
                <div style={{ fontSize: 12, color: 'rgb(102,112,133)', marginTop: 6 }}>
                  {isNumber
                    ? 'This number is not a contact, so there is nothing else to keep. Only this thread is removed.'
                    : 'The contact, their opportunities and their appointments are kept. Only this thread is removed.'}
                </div>
                {deleteError && (
                  <div role="alert" style={{
                    marginTop: 8, fontSize: 13, color: 'rgb(180,35,24)',
                  }}>{deleteError}</div>
                )}
                <div className="mt-3 flex gap-2">
                  <button
                    onClick={() => { setConfirmDelete(false); setDeleteError(null) }}
                    style={{
                      height: 30, padding: '0 12px', borderRadius: 6, fontSize: 13,
                      fontWeight: 500, color: 'rgb(52,64,84)', backgroundColor: '#fff',
                      border: '1px solid rgb(234,236,240)',
                    }}
                  >
                    Cancel
                  </button>
                  <button
                    onClick={() => void onDelete()}
                    disabled={deleting}
                    style={{
                      height: 30, padding: '0 12px', borderRadius: 6, fontSize: 13,
                      fontWeight: 500, color: '#fff', backgroundColor: 'rgb(180,35,24)',
                      opacity: deleting ? 0.6 : 1,
                    }}
                  >
                    {deleting ? 'Deleting…' : 'Delete conversation'}
                  </button>
                </div>
              </div>
            )}

            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-2">
              {events.isLoading && <div style={{ fontSize: 14 }}>Loading…</div>}
              {events.data?.length === 0 && (
                <div style={{ fontSize: 14, color: 'rgb(102,112,133)', padding: 16 }}>
                  Nothing matches “{filters.find((f) => f.key === filter)?.label}”.
                </div>
              )}
              {events.data && events.data.length > 0 && (
                <>
                  {/* date divider — measured 13px/500 rgb(71,84,103) + calendar icon */}
                  <div className="my-3 flex items-center justify-center gap-1">
                    <IconCalendar size={16} color="rgb(71,84,103)" />
                    <span style={{ fontSize: 13, fontWeight: 500, color: 'rgb(71,84,103)' }}>
                      {dayLabel(events.data[0].occurred_at)}
                    </span>
                  </div>
                  {/* unread divider — measured 14px/500 rgb(41,112,255).
                      Drawn from the snapshot taken when the thread was opened,
                      not from the live count: opening now clears that count, and
                      reading it here would make the divider flash and vanish. */}
                  {(openedWith?.unread ?? 0) > 0 && (
                    <div className="flex items-center gap-2">
                      <span style={{ fontSize: 14, fontWeight: 500, color: 'rgb(41,112,255)' }}>
                        New
                      </span>
                      <span className="flex-1" style={{ borderTop: '1px solid rgb(41,112,255)' }} />
                    </div>
                  )}
                </>
              )}
              {events.data?.map((e) => (
                <EventBubble key={e.id} e={e} onRetry={(ev) => void onRetry(ev)}
                  retrying={retryingId === e.id}
                  who={current?.contact_name ?? current?.quo_name
                       ?? (current?.contact_phone ? formatPhone(current.contact_phone) : undefined)}
                  onPicturesChanged={() => {
                    void qc.invalidateQueries({ queryKey: ['events', active] })
                  }} />
              ))}
            </div>

            {/* composer — measured tray #F7F9FD, inner white radius 4, height 40 */}
            <div className="shrink-0" style={{ backgroundColor: '#F7F9FD', padding: 8 }}>
              {note && (note.for == null || note.for === active) && (
                <div
                  role="status"
                  style={{
                    marginBottom: 6, padding: '6px 10px', borderRadius: 4, fontSize: 13,
                    color: note.bad ? 'rgb(180,35,24)' : 'rgb(2,122,72)',
                    backgroundColor: note.bad ? 'rgb(254,243,242)' : 'rgb(236,253,243)',
                    border: '1px solid '
                      + (note.bad ? 'rgb(254,205,202)' : 'rgb(171,239,198)'),
                  }}
                >
                  {note.text}
                </div>
              )}
              {mirrored && composerType === 'SMS' && (
                <div
                  role="note"
                  style={{
                    marginBottom: 6, padding: '6px 10px', borderRadius: 4, fontSize: 13,
                    color: 'rgb(181,71,8)', backgroundColor: 'rgb(255,250,235)',
                    border: '1px solid rgb(254,240,199)',
                  }}
                >
                  This thread includes messages through Quo
                  {mirrored.source_number ? ` (${formatPhone(mirrored.source_number)})` : ''},
                  which is read&#8209;only here. This reply goes from
                  {' '}{formatPhone(ourNumber)}
                  {' '}— a different number from the one the customer used. To reply on the
                  Quo line, use the Quo app.
                </div>
              )}
              {blocked && composerType === 'SMS' && (
                <div style={{ marginBottom: 6, fontSize: 13, color: 'rgb(181,71,8)' }}>
                  {blocked}
                </div>
              )}
              <PictureStrip tray={tray} />
              <div className="flex items-center"
                // Drop or paste anywhere on the composer row, not only on the paperclip:
                // an operator dragging a photo aims at the message box.
                {...dropHandlers(tray, Boolean(blocked) || composerType !== 'SMS')}
                style={{
                  minHeight: 40, borderRadius: 4, backgroundColor: '#fff',
                  border: '1px solid rgb(234,236,240)',
                }}>
                {/* The channel picker. It rendered as decoration before there was
                    anything to pick; it now chooses what the composer writes. */}
                <div className="relative flex shrink-0 items-center justify-center"
                  style={{ width: 54 }}>
                  <button
                    title={composerType === 'SMS' ? 'Sending as SMS' : 'Writing an internal note'}
                    aria-label="Message type"
                    onClick={() => setShowComposerType((s) => !s)}
                    className="flex items-center gap-1"
                  >
                    <IconChat size={16}
                      color={composerType === 'SMS' ? 'rgb(21,112,239)' : 'rgb(181,71,8)'} />
                    <IconChevronDown size={14} color="rgb(102,112,133)" />
                  </button>
                  {showComposerType && (
                    <Dropdown
                      items={composerModes}
                      value={composerType}
                      onPick={(k) => setComposerType(k as SendableType)}
                      onClose={() => setShowComposerType(false)}
                      up
                    />
                  )}
                </div>
                {composerType === 'SMS' && (
                  <AttachButton tray={tray} disabled={Boolean(blocked)}
                    title={blocked ?? 'Attach a picture'} />
                )}
                <input
                  value={draft}
                  onChange={(ev) => setDraft(ev.target.value)}
                  onKeyDown={(ev) => {
                    // Enter sends, Shift+Enter does not. This is a single-line input
                    // measured at 40px, so Shift+Enter cannot insert a newline
                    // either -- it is reserved rather than implemented, so that
                    // teaching this composer multi-line later does not change what
                    // a key people are already pressing does.
                    if (ev.key === 'Enter' && !ev.shiftKey) {
                      ev.preventDefault()
                      void onSend()
                    }
                  }}
                  placeholder={composerType === 'SMS'
                    ? 'Type a message'
                    : 'Type an internal note — the customer never sees it'}
                  className="min-w-0 flex-1 outline-none"
                  style={{ fontSize: 14, height: 38 }}
                />
                <button
                  onClick={() => void onSend()}
                  disabled={sendOff}
                  title={blocked ?? (composerType === 'SMS'
                    ? 'Send this text message'
                    : 'Save this internal note')}
                  className="mr-1 flex items-center gap-1"
                  style={{
                    height: 30, padding: '0 10px', borderRadius: 4,
                    color: '#fff', backgroundColor: 'rgb(21,112,239)',
                    opacity: sendOff ? 0.5 : 1,
                    cursor: sendOff ? 'not-allowed' : 'pointer',
                  }}
                >
                  <IconChat size={14} color="#fff" />
                  <span style={{ fontSize: 13 }}>{sending ? 'Sending…' : 'Send'}</span>
                </button>
              </div>
            </div>
          </div>

          {/* On a phone the panel is its own full-width screen, with Back to the thread. */}
          <div className={phone ? 'flex min-h-0 min-w-0 flex-1 flex-col [&>*:last-child]:!w-full [&>*:last-child]:!max-w-full [&>*:last-child]:!flex-1 [&>*:last-child]:!min-h-0'
            : 'contents'}
            style={phone && pane !== 'details' ? { display: 'none' } : undefined}>
          {phone && (
            <div className="flex shrink-0 items-center bg-white"
              style={{ height: 48, padding: '0 4px', borderBottom: '1px solid rgb(234,236,240)' }}>
              <button type="button" onClick={() => setPane('thread')} aria-label="Back to the conversation"
                className="flex items-center" style={{ gap: 2, height: 40, padding: '0 8px 0 2px', fontSize: 15,
                  fontWeight: 500, color: 'rgb(0,78,235)' }}>
                <IconChevronLeft size={22} color="rgb(0,78,235)" />Conversation
              </button>
            </div>
          )}
          {current && isNumber && (
            <NumberDetailsPanel row={current} user={user} onAdopted={onAdopted} />
          )}
          {current && !isNumber && current.contact_id != null && (
            <ContactDetailsPanel
              contactId={current.contact_id}
              user={user}
              // Deleting the contact deletes its conversations, so the thread this
              // pane is showing goes with it. Without this, `selected` still holds
              // the dead id and the thread pane sits empty after the list refetches.
              onDeleted={() => setSelected(null)}
            />
          )}
          </div>
          {composing && (
            <NewMessageDialog user={user} onClose={() => setComposing(false)}
              onSent={(r) => void onNewMessageSent(r)} />
          )}
          {dialing && <CallNumberDialog onClose={() => {
            setDialing(false)
            void qc.invalidateQueries({ queryKey: ['conversations'] })
            void qc.invalidateQueries({ queryKey: ['events'] })
          }} />}
          {addingContact && current && isNumber && (
            <AddContactDialog
              initial={prefillFromQuo(current)}
              onClose={() => setAddingContact(false)}
              onCreated={onAdopted}
            />
          )}
        </div>
      </div>
    </div>
  )
}
