import type { ZodType } from 'zod'
import { apiErrorSchema } from './schemas'

const FALLBACK_MESSAGES: Readonly<Record<number, string>> = {
  400: 'Invalid request',
  401: 'Unauthorized',
  403: 'Forbidden',
  404: 'Not found',
  409: 'Conflict',
  429: 'Too many attempts, try again later',
  502: 'Service unavailable'
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

export function defaultErrorMessage(status: number): string {
  return FALLBACK_MESSAGES[status] ?? 'Request failed'
}

export function errorFromResponse(status: number, payload: unknown): ApiError {
  const parsed = apiErrorSchema.safeParse(payload)
  if (parsed.success) return new ApiError(status, parsed.data.error, parsed.data.message)
  return new ApiError(status, 'unknown', defaultErrorMessage(status))
}

export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Cannot reach the server'
}

export interface RequestOptions<T> {
  method?: 'GET' | 'POST' | 'DELETE'
  body?: unknown
  schema: ZodType<T>
}

export async function apiFetch<T>(path: string, options: RequestOptions<T>): Promise<T> {
  const { method = 'GET', body, schema } = options
  let response: Response
  try {
    response = await fetch(path, {
      method,
      credentials: 'same-origin',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body)
    })
  } catch {
    throw new ApiError(0, 'network_error', 'Cannot reach the server')
  }

  let payload: unknown = null
  try {
    payload = await response.json()
  } catch {
    // A response without a JSON body keeps the fallback message.
  }

  if (!response.ok) throw errorFromResponse(response.status, payload)

  const parsed = schema.safeParse(payload)
  if (!parsed.success) throw new ApiError(response.status, 'invalid_response', 'Invalid server response')
  return parsed.data
}
