import { IconChevronLeft } from './Icon'

/**
 * Phone layout (2026-12-21): the "‹ Back" row over a detail that, on a desktop, sits beside its
 * list. Pages with a list + detail show one at a time on a phone and draw this above the detail.
 */
export function PhoneBack({ label, onBack }: { label: string; onBack: () => void }) {
  return (
    <div className="flex shrink-0 items-center bg-white"
      style={{ height: 48, padding: '0 4px', borderBottom: '1px solid rgb(234,236,240)' }}>
      <button type="button" onClick={onBack} className="flex items-center"
        style={{ gap: 2, height: 40, padding: '0 8px 0 2px', fontSize: 15, fontWeight: 500, color: 'rgb(0,78,235)' }}>
        <IconChevronLeft size={22} color="rgb(0,78,235)" />{label}
      </button>
    </div>
  )
}

/** Two or three choices as one segmented control, for a phone screen that shows one pane at a time. */
export function PhoneSegments<K extends string>({ value, options, onChange }: {
  value: K; options: { key: K; label: string }[]; onChange: (k: K) => void
}) {
  return (
    <div role="tablist" className="flex shrink-0" style={{ margin: '8px 12px', padding: 2, borderRadius: 10,
      background: 'rgb(234,236,240)' }}>
      {options.map((o) => {
        const on = o.key === value
        return (
          <button key={o.key} type="button" role="tab" aria-selected={on} onClick={() => onChange(o.key)}
            style={{ flex: 1, height: 34, borderRadius: 8, fontSize: 14, fontWeight: 500,
              color: on ? 'rgb(16,24,40)' : 'rgb(102,112,133)', background: on ? '#fff' : 'transparent',
              boxShadow: on ? '0 1px 2px rgba(16,24,40,0.08)' : undefined }}>
            {o.label}
          </button>
        )
      })}
    </div>
  )
}
