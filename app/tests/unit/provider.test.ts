import { describe, expect, it } from 'vitest'
import { providerEndpoint, providerTitle } from '../../app/utils/provider'

describe('providerEndpoint', () => {
  it('builds the endpoint from the panel origin', () => {
    expect(providerEndpoint('https://203.0.113.10', 'anthropic')).toBe('https://203.0.113.10/anthropic')
    expect(providerEndpoint('https://203.0.113.10', 'openai')).toBe('https://203.0.113.10/openai/v1')
  })

  it('ignores a trailing slash in the origin', () => {
    expect(providerEndpoint('https://203.0.113.10/', 'openai')).toBe('https://203.0.113.10/openai/v1')
  })

  it('prefers the endpoint supplied by the API', () => {
    expect(providerEndpoint('http://127.0.0.1:4901', 'anthropic', 'https://203.0.113.10/anthropic')).toBe(
      'https://203.0.113.10/anthropic'
    )
    expect(providerEndpoint('http://127.0.0.1:4901', 'anthropic', null)).toBe(
      'http://127.0.0.1:4901/anthropic'
    )
  })
})

describe('providerTitle', () => {
  it('names the tab', () => {
    expect(providerTitle('anthropic')).toBe('Anthropic')
    expect(providerTitle('openai')).toBe('OpenAI')
  })
})
