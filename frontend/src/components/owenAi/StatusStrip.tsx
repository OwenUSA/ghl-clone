import { useState } from 'react'
import type { OwenAiStatus } from '../../lib/api'
import { LINE, MUTED } from './tokens'

/** The strip above the chat: the server's sentence when Owen AI cannot answer, and what it can reach.
 *  `compact` (a narrow screen, 2026-12-21): the sentence is two lines until tapped and the
 *  connections are one row that scrolls sideways, so the strip never takes half a phone. */
export function StatusStrip({ status, compact = false }: { status: OwenAiStatus | undefined; compact?: boolean }) {
  const [more, setMore] = useState(false)
  if (!status) return null
  const clamp = compact && !more
  return (
    <div style={{ background: '#fff', borderBottom: `1px solid ${LINE}` }}>
      {status.sentence && (
        <div role="alert" onClick={compact ? () => setMore(!more) : undefined}
          style={{ padding: compact ? '8px 12px' : '8px 16px', fontSize: 13, lineHeight: '19px', color: 'rgb(181,71,8)',
            background: 'rgb(255,250,235)', borderBottom: '1px solid rgb(254,223,137)', wordBreak: 'break-word',
            cursor: compact ? 'pointer' : undefined }}>
          <div style={clamp ? { display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }
            : undefined}>{status.sentence}</div></div>
      )}
      <div style={{ display: 'flex', flexWrap: compact ? 'nowrap' : 'wrap', alignItems: 'center', gap: 6,
        padding: compact ? '6px 12px' : '6px 16px', fontSize: 12, color: MUTED,
        ...(compact ? { overflowX: 'auto', scrollbarWidth: 'none' } : {}) }}>
        <Badge on={status.zuper} label="Zuper" />
        <Badge on={status.quo} label="Quo" />
        <Badge on={status.claude_login} label="Claude login" />
        <Badge on={status.frontdoor} label="Frontdoor" />
        {status.model && <span style={{ marginLeft: 4, whiteSpace: 'nowrap' }}>Model: {status.model}</span>}
      </div>
    </div>
  )
}

function Badge({ on, label }: { on: boolean; label: string }) {
  return (
    <span title={`${label}: ${on ? 'connected' : 'not connected'}`}
      style={{ display: 'inline-flex', alignItems: 'center', gap: 5, padding: '1px 8px', borderRadius: 10,
        fontSize: 12, fontWeight: 500, whiteSpace: 'nowrap',
        color: on ? 'rgb(2,122,72)' : 'rgb(71,84,103)', background: on ? 'rgb(236,253,243)' : 'rgb(242,244,247)' }}>
      <span aria-hidden="true" style={{ width: 6, height: 6, borderRadius: 3,
        background: on ? 'rgb(18,183,106)' : 'rgb(152,162,179)' }} />
      {label}
    </span>
  )
}
