import type { InjectionKey, Ref } from 'vue'
import { browserStateSchema, type BrowserState } from '~/utils/schemas'

const panelBrowser: InjectionKey<{
  browser: Ref<BrowserState>
  phase: Ref<'starting' | 'running' | 'ended'>
  retry: () => void
}> = Symbol('panel browser')

export function providePanelBrowser() {
  const api = useApi()
  const session = useSession()
  const route = useRoute()
  const present = ref(true)
  const browser = ref<BrowserState>({ state: 'stopped', stream_url: '', generation: 0 })
  const phase = ref<'starting' | 'running' | 'ended'>('starting')
  const documentId = ref<string | null>(null)

  function release() {
    const id = documentId.value
    if (!id) return
    documentId.value = null
    const body = new Blob([JSON.stringify({ document_id: id })], { type: 'application/json' })
    if (!navigator.sendBeacon?.('/api/browser/release', body)) {
      void fetch('/api/browser/release', { method: 'POST', body, keepalive: true }).catch(() => undefined)
    }
  }

  watch(() => present.value && session.value === true, enabled => {
    if (enabled) {
      phase.value = 'starting'
      documentId.value = crypto.randomUUID()
    } else {
      // Logout releases server-side, even after the authentication cookie is gone.
      documentId.value = null
    }
  }, { immediate: true, flush: 'sync' })

  const refresh = useBrowserHeartbeat(computed(() => documentId.value !== null), async () => {
    const id = documentId.value
    try {
      const state = await api.post('/api/browser/acquire', { document_id: id }, browserStateSchema)
      if (documentId.value !== id) return
      browser.value = state
      phase.value = state.state === 'running' ? 'running' : state.state === 'starting' ? 'starting' : 'ended'
    } catch {
      if (documentId.value === id && phase.value !== 'running') phase.value = 'ended'
    }
  })

  watch(() => route.path, path => {
    if (path === '/panel/browser') void refresh()
  })
  function hide() {
    release()
    present.value = false
  }
  function show() { present.value = true }
  window.addEventListener('pagehide', hide)
  window.addEventListener('pageshow', show)
  onBeforeUnmount(() => {
    window.removeEventListener('pagehide', hide)
    window.removeEventListener('pageshow', show)
  })
  function retry() {
    phase.value = 'starting'
    void refresh()
  }
  provide(panelBrowser, { browser, phase, retry })
}

export function usePanelBrowser() {
  const lifecycle = inject(panelBrowser)
  if (!lifecycle) throw new Error('Missing panel browser lifecycle')
  return lifecycle
}
