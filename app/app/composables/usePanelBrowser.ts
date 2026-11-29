import { browserStateSchema, type BrowserState } from '~/utils/schemas'

export function usePanelBrowser() {
  const api = useApi()
  const session = useSession()
  const route = useRoute()
  const documentActive = ref(true)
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

  watch(() => documentActive.value && session.value === true, enabled => {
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
    documentActive.value = false
  }
  function show() { documentActive.value = true }
  window.addEventListener('pagehide', hide)
  window.addEventListener('pageshow', show)
  onBeforeUnmount(() => {
    release()
    window.removeEventListener('pagehide', hide)
    window.removeEventListener('pageshow', show)
  })
  function retry() {
    phase.value = 'starting'
    void refresh()
  }
  return { browser, phase, retry }
}
