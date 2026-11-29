import { afterEach, describe, expect, it, vi } from 'vitest'
import { browserWebSocketUrl, normalizeAddress, stopBrowserBeacon } from '../../app/utils/browser'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('browserWebSocketUrl', () => {
  it('converts the API HTTPS stream URL to secure WebSocket without changing its path', () => {
    expect(browserWebSocketUrl('https://203.0.113.10:8443/websockify')).toBe(
      'wss://203.0.113.10:8443/websockify'
    )
    expect(browserWebSocketUrl('http://127.0.0.1:4173/websockify')).toBe('ws://127.0.0.1:4173/websockify')
  })

  it('accepts a WebSocket URL and rejects other schemes', () => {
    expect(browserWebSocketUrl('wss://203.0.113.10:8443/websockify')).toBe(
      'wss://203.0.113.10:8443/websockify'
    )
    expect(() => browserWebSocketUrl('file:///tmp/browser')).toThrow('Invalid browser stream URL')
  })
})

describe('normalizeAddress', () => {
  it('keeps http and https URLs as they are', () => {
    expect(normalizeAddress('https://example.com/a?b=1')).toBe('https://example.com/a?b=1')
    expect(normalizeAddress('http://example.com:8080/x')).toBe('http://example.com:8080/x')
  })

  it('trims the input', () => {
    expect(normalizeAddress('  example.com  ')).toBe('https://example.com')
  })

  it('adds https to a bare domain', () => {
    expect(normalizeAddress('example.com')).toBe('https://example.com')
    expect(normalizeAddress('sub.example.co.uk/path?q=1')).toBe('https://sub.example.co.uk/path?q=1')
  })

  it('searches for plain words', () => {
    expect(normalizeAddress('hello world')).toBe('https://duckduckgo.com/?q=hello%20world')
    expect(normalizeAddress('news')).toBe('https://duckduckgo.com/?q=news')
  })

  it('never produces javascript, file or data URLs', () => {
    expect(normalizeAddress('javascript:alert(1)')).toBe('https://duckduckgo.com/?q=javascript%3Aalert(1)')
    expect(normalizeAddress('file:///etc/passwd')).toBe('https://duckduckgo.com/?q=file%3A%2F%2F%2Fetc%2Fpasswd')
    expect(normalizeAddress('data:text/html,<p>x.y</p>')).toContain('https://duckduckgo.com/?q=')
  })

  it('returns null for empty input', () => {
    expect(normalizeAddress('')).toBeNull()
    expect(normalizeAddress('   ')).toBeNull()
  })
})

describe('stopBrowserBeacon', () => {
  it('sends a stop beacon to the panel API', () => {
    const sendBeacon = vi.fn()
    vi.stubGlobal('navigator', { sendBeacon })

    stopBrowserBeacon()

    expect(sendBeacon).toHaveBeenCalledWith('/api/browser/stop')
  })

  it('does nothing when the browser has no beacon support', () => {
    vi.stubGlobal('navigator', {})
    expect(() => stopBrowserBeacon()).not.toThrow()
  })

  it('sends the start generation so a stale beacon cannot stop a new browser', async () => {
    const sendBeacon = vi.fn()
    vi.stubGlobal('navigator', { sendBeacon })

    stopBrowserBeacon(7)

    const [url, blob] = sendBeacon.mock.calls[0]
    expect(url).toBe('/api/browser/stop')
    expect(JSON.parse(await blob.text())).toEqual({ generation: 7 })
  })
})
