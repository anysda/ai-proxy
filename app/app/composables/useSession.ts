import { apiFetch } from '~/utils/api'
import { sessionSchema } from '~/utils/schemas'

let pendingSession: Promise<boolean> | null = null

export function useSession() {
  return useState<boolean | null>('authenticated', () => null)
}

async function fetchSession(): Promise<boolean> {
  const { authenticated } = await apiFetch('/api/session', { schema: sessionSchema })
  return authenticated
}

export async function ensureSessionLoaded(): Promise<boolean> {
  const authenticated = useSession()
  if (authenticated.value !== null) return authenticated.value

  pendingSession ??= fetchSession().finally(() => {
    pendingSession = null
  })

  try {
    authenticated.value = await pendingSession
  } catch {
    authenticated.value = false
  }
  return authenticated.value
}
