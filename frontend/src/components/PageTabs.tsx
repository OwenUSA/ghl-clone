import { tabLook, type PageTab } from '../lib/pageTabs'
import { useIsPhone } from '../lib/viewport'

/**
 * The page header every module shares: the module title, then its tabs.
 *
 * Extracted verbatim from the Opportunities bar rebuilt on 2026-09-13
 * (refs/round3/23) so Opportunities, Contacts, Conversations and Calendars draw
 * one look. Each page keeps its own tab list and what each tab does — a tab with
 * no `onSelect` is a label, as it was before the bar was shared.
 */
export function PageTabs({ title, label, tabs, active }: {
  title: string
  /** aria-label for the tablist. */
  label: string
  tabs: PageTab[]
  active: string
}) {
  // A phone (2026-12-21): the top bar already names the module, so the bar is only the tabs,
  // one row that scrolls sideways instead of wrapping into a 90 px block.
  const phone = useIsPhone()
  return (
    <div
      className="flex shrink-0 items-end gap-6 bg-white px-4"
      style={phone ? { height: 44, padding: '0 8px', borderBottom: '1px solid rgb(234,236,240)' }
        : { height: 90, borderBottom: '1px solid rgb(234,236,240)' }}
    >
      {!phone && (
        <div style={{ fontSize: 18, fontWeight: 500, color: 'rgb(31,41,55)', paddingBottom: 10,
          lineHeight: '24px' }}>
          {title}
        </div>
      )}
      <div role="tablist" aria-label={label} className="flex items-stretch"
        style={{ height: 44, gap: phone ? 2 : 6, marginLeft: -2,
          ...(phone ? { overflowX: 'auto', scrollbarWidth: 'none', maxWidth: '100%' } : {}) }}>
        {tabs.map((t) => {
          const on = active === t.key
          const style = {
            fontSize: 14,
            fontWeight: 500,
            padding: '0 7px',
            borderTop: '2px solid transparent',
            ...tabLook(on, !!t.blocked),
            ...(phone ? { whiteSpace: 'nowrap' as const, flexShrink: 0 } : {}),
          }
          // A label that never did anything stays a label: no pointer, no button.
          if (!t.onSelect && !t.blocked) {
            return (
              <span key={t.key} role="tab" aria-selected={on} className="flex items-center"
                style={{ ...style, cursor: 'default' }}>
                {t.label}
              </span>
            )
          }
          return (
            <button
              key={t.key}
              role="tab"
              aria-selected={on}
              onClick={() => !t.blocked && t.onSelect?.()}
              disabled={!!t.blocked}
              title={t.blocked}
              style={{ ...style, cursor: t.blocked ? 'not-allowed' : 'pointer' }}
            >
              {t.label}
            </button>
          )
        })}
      </div>
    </div>
  )
}
