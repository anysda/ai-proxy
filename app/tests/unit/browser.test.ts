import { describe, expect, it } from 'vitest'
import { browserWebSocketUrl, normalizeAddress } from '../../app/utils/browser'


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
