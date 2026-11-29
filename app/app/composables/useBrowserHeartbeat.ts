import type { Ref } from 'vue'
import { onBeforeUnmount, watch } from 'vue'
import { browserStateSchema } from '~/utils/schemas'

const HEARTBEAT_INTERVAL_MS = 30_000

/** Renews the lease even when a panel document is open in a background tab. */
export function useBrowserHeartbeat(active: Ref<boolean>, renew?: () => Promise<void>) {
  const api = useApi()
  let pending: symbol | undefined

  async function send() {
    if (pending || !active.value) return
    const run = Symbol()
    pending = run
    try {
      if (renew) await renew()
      else await api.post('/api/browser/heartbeat', {}, browserStateSchema)
    } catch {
      // A transient network failure can be retried at the next heartbeat.
    } finally {
      if (pending === run) pending = undefined
    }
  }

  watch(active, (value, _, onCleanup) => {
    if (!value) return
    void send()
    const timer = setInterval(() => void send(), HEARTBEAT_INTERVAL_MS)
    onCleanup(() => {
      pending = undefined
      clearInterval(timer)
    })
  }, { immediate: true, flush: 'sync' })

  function onVisibilityChange() {
    if (document.visibilityState === 'visible') void send()
  }
  document.addEventListener('visibilitychange', onVisibilityChange)
  onBeforeUnmount(() => document.removeEventListener('visibilitychange', onVisibilityChange))
  return send
}
