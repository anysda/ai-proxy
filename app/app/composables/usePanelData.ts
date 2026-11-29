import type { ZodType } from 'zod'
import type { Provider } from '~/utils/schemas'
import { providersResponseSchema, vpnStateSchema } from '~/utils/schemas'

const pending = new Map<string, Promise<void>>()

function usePanelResource<T>(path: string, schema: ZodType<T>) {
  const data = useState<T | null>(path, () => null)
  const api = useApi()

  function refresh(): Promise<void> {
    // A mutation starts a fresh read immediately; superseded reads no longer own the cache.
    const request = api.get(path, schema).then((response) => {
      if (pending.get(path) === request) data.value = response
    }).catch((error: unknown) => {
      if (pending.get(path) === request) throw error
    }).finally(() => {
      if (pending.get(path) === request) pending.delete(path)
    })
    pending.set(path, request)
    return request
  }

  return { data, refresh, load: () => pending.get(path) ?? refresh() }
}

export function useProviderData(provider: Provider) {
  return usePanelResource(`/api/providers/${provider}`, providersResponseSchema)
}

export function useVpnData() {
  return usePanelResource('/api/vpn', vpnStateSchema)
}
