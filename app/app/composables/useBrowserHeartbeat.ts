import type { Ref } from 'vue'
import { onBeforeUnmount, watch } from 'vue'
import type { BrowserState } from '~/utils/schemas'
import { browserStateSchema } from '~/utils/schemas'

const HEARTBEAT_INTERVAL_MS = 30_000

/** Keeps the viewed browser alive and reports server-side stops to its page. */
export function useBrowserHeartbeat(active: Ref<boolean>, onState?: (state: BrowserState) => void) {
  const api = useApi()
  let timer: ReturnType<typeof setInterval> | null = null
  let sending = false

  function clear() {
    if (timer === null) return
    clearInterval(timer)
    timer = null
  }

  async function send() {
    if (sending || document.visibilityState !== 'visible') return
    sending = true
    try {
      const state = await api.post('/api/browser/heartbeat', {}, browserStateSchema)
      if (active.value) onState?.(state)
    } catch {
      // The next heartbeat or stream disconnect exposes a persistent failure.
    } finally {
      sending = false
    }
  }

  function onVisibilityChange() {
    if (document.visibilityState === 'visible' && active.value) void send()
  }

  watch(
    active,
    (value) => {
      clear()
      if (!value) return
      void send()
      timer = setInterval(() => void send(), HEARTBEAT_INTERVAL_MS)
    },
    { immediate: true }
  )

  document.addEventListener('visibilitychange', onVisibilityChange)
  onBeforeUnmount(() => {
    clear()
    document.removeEventListener('visibilitychange', onVisibilityChange)
  })
}
