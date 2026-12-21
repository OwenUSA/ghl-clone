import { useSyncExternalStore } from 'react'

/**
 * Phone layout (2026-12-21). Below Tailwind's `md` (768 px) the shell is a top bar with the
 * menu in a drawer, and the pages that have several panes show one at a time. The CSS side
 * uses the same breakpoint (`md:` classes, the media block in index.css), so the two never
 * disagree about which layout is on screen.
 */
export const PHONE_QUERY = '(max-width: 767px)'

function subscribe(on: () => void): () => void {
  const mq = window.matchMedia(PHONE_QUERY)
  mq.addEventListener('change', on)
  return () => mq.removeEventListener('change', on)
}

export function isPhoneNow(): boolean {
  return typeof window !== 'undefined' && window.matchMedia(PHONE_QUERY).matches
}

/** True while the window is phone-sized; re-renders when that changes (rotation, resize). */
export function useIsPhone(): boolean {
  return useSyncExternalStore(subscribe, isPhoneNow, () => false)
}
