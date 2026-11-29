const SEARCH_URL = 'https://duckduckgo.com/?q='
// Schemes that must never reach the remote browser as a navigation target.
const BLOCKED_SCHEMES = /^(javascript|data|file|vbscript):/i

export function browserWebSocketUrl(streamUrl: string): string {
  const url = new URL(streamUrl)
  if (url.protocol === 'http:') url.protocol = 'ws:'
  else if (url.protocol === 'https:') url.protocol = 'wss:'
  else if (url.protocol !== 'ws:' && url.protocol !== 'wss:') throw new TypeError('Invalid browser stream URL')
  url.hash = ''
  return url.toString()
}

/** Turns an address-bar value into a navigation URL, or null when it is empty. */
export function normalizeAddress(input: string): string | null {
  const value = input.trim()
  if (value === '') return null
  if (/^https?:\/\/.+/i.test(value)) return value
  if (!/\s/.test(value) && !value.includes('://') && !BLOCKED_SCHEMES.test(value) && value.includes('.')) {
    return `https://${value}`
  }
  return `${SEARCH_URL}${encodeURIComponent(value)}`
}

/**
 * Stops the browser owned by the page that is being left. The generation keeps
 * a late beacon from stopping a browser that a new page has already started.
 */
export function stopBrowserBeacon(generation?: number): void {
  if (typeof navigator === 'undefined' || typeof navigator.sendBeacon !== 'function') return
  if (generation === undefined) {
    navigator.sendBeacon('/api/browser/stop')
    return
  }
  const payload = new Blob([JSON.stringify({ generation })], { type: 'application/json' })
  navigator.sendBeacon('/api/browser/stop', payload)
}
