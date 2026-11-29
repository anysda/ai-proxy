import { describe, expect, it } from 'vitest'
import {
  browserStateSchema,
  browserTabsSchema,
  loginRequestSchema,
  newPasswordSchema,
  passwordChangeRequestSchema,
  tokenLabelSchema
} from '../../app/utils/schemas'

function labelError(value: string): string | undefined {
  const result = tokenLabelSchema.safeParse(value)
  return result.success ? undefined : result.error.issues[0]?.message
}

describe('tokenLabelSchema', () => {
  it('accepts letters, digits, spaces, dashes, underscores and dots', () => {
    expect(tokenLabelSchema.parse('my laptop')).toBe('my laptop')
    expect(tokenLabelSchema.parse('work-laptop_2.old')).toBe('work-laptop_2.old')
    expect(tokenLabelSchema.parse('Рабочий  Ноутбук_Ї.Ё')).toBe('Рабочий  Ноутбук_Ї.Ё')
  })

  it('accepts a 40 character label', () => {
    expect(labelError('a'.repeat(40))).toBeUndefined()
  })

  it('rejects an empty label', () => {
    expect(labelError('')).toBe('Enter a label')
  })

  it('rejects a label longer than 40 characters', () => {
    expect(labelError('a'.repeat(41))).toBe('Use at most 40 characters')
  })

  it('rejects a label with disallowed characters', () => {
    expect(labelError('bad/name')).toBe('Use Latin or Cyrillic letters, digits, space, - _ .')
    expect(labelError('café')).toBe('Use Latin or Cyrillic letters, digits, space, - _ .')
  })

  it('rejects leading and trailing spaces', () => {
    expect(labelError(' leading')).toBe('No leading or trailing spaces')
    expect(labelError('trailing ')).toBe('No leading or trailing spaces')
  })
})

describe('newPasswordSchema', () => {
  it('accepts a password that meets the panel policy', () => {
    expect(newPasswordSchema.parse('NewPassword123')).toBe('NewPassword123')
  })

  it.each([
    ['Short1', 'Use at least 12 characters'],
    ['alllowercase123', 'Add an uppercase letter'],
    ['ALLUPPERCASE123', 'Add a lowercase letter'],
    ['NoDigitsHereAB', 'Add a digit']
  ])('rejects %s', (password, message) => {
    const result = newPasswordSchema.safeParse(password)
    expect(result.success).toBe(false)
    expect(result.error?.issues[0]?.message).toBe(message)
  })

  it('requires the current password for a change', () => {
    expect(
      passwordChangeRequestSchema.safeParse({ current_password: '', new_password: 'NewPassword123' }).success
    ).toBe(false)
  })
})

describe('loginRequestSchema', () => {
  it('requires a non-empty password', () => {
    expect(loginRequestSchema.safeParse({ password: '' }).success).toBe(false)
    expect(loginRequestSchema.safeParse({ password: 'secret' }).success).toBe(true)
  })
})

describe('browserStateSchema', () => {
  it('accepts a browser state with its start generation', () => {
    expect(
      browserStateSchema.parse({ state: 'running', stream_url: 'wss://example/websockify', generation: 3 })
    ).toEqual({
      state: 'running',
      stream_url: 'wss://example/websockify',
      generation: 3
    })
  })

  it('rejects a missing generation', () => {
    expect(browserStateSchema.safeParse({ state: 'stopped', stream_url: '' }).success).toBe(false)
  })

  it('ignores a legacy reason field', () => {
    const parsed = browserStateSchema.parse({ state: 'stopped', reason: 'manual', stream_url: '', generation: 1 })
    expect(parsed).toEqual({ state: 'stopped', stream_url: '', generation: 1 })
  })
})

describe('browserTabsSchema', () => {
  it('accepts the tabs view of the browser API', () => {
    const view = {
      active: 'tab-2',
      tabs: [
        { id: 'tab-1', title: 'duckduckgo.com', url: 'https://duckduckgo.com/' },
        { id: 'tab-2', title: 'example.com', url: 'https://example.com/' }
      ]
    }
    expect(browserTabsSchema.parse(view)).toEqual(view)
  })

  it('accepts no active tab and rejects a missing tab id', () => {
    expect(browserTabsSchema.safeParse({ active: null, tabs: [] }).success).toBe(true)
    expect(browserTabsSchema.safeParse({ active: null, tabs: [{ title: 'x', url: 'https://x.com' }] }).success).toBe(
      false
    )
  })
})
