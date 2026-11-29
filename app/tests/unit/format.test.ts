import { describe, expect, it } from 'vitest'
import { formatDate } from '../../app/utils/format'

describe('formatDate', () => {
  it('formats an ISO timestamp as a short English date in UTC', () => {
    expect(formatDate('2026-01-05T10:20:30Z')).toBe('Jan 5, 2026')
    expect(formatDate('2026-11-28T23:59:59Z')).toBe('Nov 28, 2026')
  })

  it('returns an empty string for an invalid timestamp', () => {
    expect(formatDate('not a date')).toBe('')
  })
})
