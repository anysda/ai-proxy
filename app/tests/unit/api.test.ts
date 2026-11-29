import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  apiFetch,
  defaultErrorMessage,
  errorFromResponse,
  errorMessage
} from '../../app/utils/api'
import { sessionSchema } from '../../app/utils/schemas'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('errorFromResponse', () => {
  it('keeps the code and message from the API error body', () => {
    const error = errorFromResponse(409, {
      error: 'limit_reached',
      message: 'Limit reached (10)'
    })
    expect(error).toBeInstanceOf(ApiError)
    expect(error.status).toBe(409)
    expect(error.code).toBe('limit_reached')
    expect(error.message).toBe('Limit reached (10)')
  })

  it('falls back to a status based message for an empty body', () => {
    expect(errorFromResponse(401, null).message).toBe('Unauthorized')
    expect(errorFromResponse(429, null).message).toBe('Too many attempts, try again later')
    expect(errorFromResponse(502, '').message).toBe('Service unavailable')
    expect(errorFromResponse(500, null).message).toBe('Request failed')
  })

  it('ignores an error body of the wrong shape', () => {
    const error = errorFromResponse(400, { error: 1, message: 2 })
    expect(error.code).toBe('unknown')
    expect(error.message).toBe('Invalid request')
  })
})

describe('defaultErrorMessage', () => {
  it('maps known statuses and falls back for unknown ones', () => {
    expect(defaultErrorMessage(403)).toBe('Forbidden')
    expect(defaultErrorMessage(404)).toBe('Not found')
    expect(defaultErrorMessage(418)).toBe('Request failed')
  })
})

describe('errorMessage', () => {
  it('uses the API text and a network fallback', () => {
    expect(errorMessage(new ApiError(409, 'duplicate_name', 'Name already exists'))).toBe(
      'Name already exists'
    )
    expect(errorMessage(new Error('boom'))).toBe('Cannot reach the server')
  })
})

describe('apiFetch', () => {
  it('sends credentials, a JSON body and parses the response with the schema', async () => {
    const fetchMock = vi.fn(async () =>
      new Response(JSON.stringify({ authenticated: true }), {
        status: 200,
        headers: { 'content-type': 'application/json' }
      })
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await apiFetch('/api/login', {
      method: 'POST',
      body: { password: 'secret' },
      schema: sessionSchema
    })

    expect(result).toEqual({ authenticated: true })
    const [path, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(path).toBe('/api/login')
    expect(init.method).toBe('POST')
    expect(init.credentials).toBe('same-origin')
    expect(init.body).toBe(JSON.stringify({ password: 'secret' }))
    expect(init.headers).toEqual({ 'Content-Type': 'application/json' })
  })

  it('throws an ApiError for a non-JSON error response', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('', { status: 401 })))

    await expect(
      apiFetch('/api/providers/anthropic', { schema: sessionSchema })
    ).rejects.toMatchObject({ status: 401, message: 'Unauthorized' })
  })

  it('throws an ApiError when the server is unreachable', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('fetch failed')
      })
    )

    await expect(
      apiFetch('/api/session', { schema: sessionSchema })
    ).rejects.toMatchObject({ status: 0, code: 'network_error' })
  })

  it('throws an ApiError when the response does not match the schema', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ authenticated: 'yes' }), { status: 200 }))
    )

    await expect(apiFetch('/api/session', { schema: sessionSchema })).rejects.toMatchObject({
      code: 'invalid_response'
    })
  })
})
