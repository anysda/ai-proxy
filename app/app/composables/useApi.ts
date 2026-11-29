import type { ZodType } from 'zod'
import { ApiError, apiFetch } from '~/utils/api'

interface CallOptions<T> {
  method?: 'GET' | 'POST' | 'DELETE'
  body?: unknown
  schema: ZodType<T>
}

export function useApi() {
  const authenticated = useSession()

  async function call<T>(path: string, options: CallOptions<T>): Promise<T> {
    try {
      return await apiFetch(path, options)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        authenticated.value = false
        await navigateTo('/panel/login')
      }
      throw error
    }
  }

  return {
    get: <T>(path: string, schema: ZodType<T>) => call(path, { schema }),
    post: <T>(path: string, body: unknown, schema: ZodType<T>) => call(path, { method: 'POST' as const, body, schema }),
    del: <T>(path: string, schema: ZodType<T>) => call(path, { method: 'DELETE' as const, schema })
  }
}
