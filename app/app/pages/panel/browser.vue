<script setup lang="ts">
import { ApiError } from '~/utils/api'
import { stopBrowserBeacon } from '~/utils/browser'
import { browserStateSchema } from '~/utils/schemas'
import type { BrowserState } from '~/utils/schemas'

const START_TIMEOUT_MS = 30_000
const STATE_POLL_MS = 500
// One silent restart after an unexpected stop; a browser that keeps dying is
// left to the owner instead of looping forever.
const RECOVER_ATTEMPTS = 1

definePageMeta({ layout: 'browser' })

const api = useApi()
const browser = ref<BrowserState>({ state: 'stopped', stream_url: '', generation: 0 })
const loaded = ref(false)
const ended = ref(false)
let generation = 0
let ownsBrowser = false
let recoverAttempts = RECOVER_ATTEMPTS
let recovering = false

const phase = computed<'starting' | 'running' | 'ended'>(() => {
  if (ended.value) return 'ended'
  if (browser.value.state === 'running' && browser.value.stream_url !== '') return 'running'
  return 'starting'
})
const heartbeatActive = computed(
  () => loaded.value && (browser.value.state === 'starting' || browser.value.state === 'running')
)

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function fail() {
  ended.value = true
}

function applyState(state: BrowserState) {
  const previous = browser.value.state
  // A heartbeat can overtake the start request; a stopped answer then is stale.
  if (state.state === 'stopped' && previous === 'starting') return
  browser.value = state
  if (state.state === 'running') {
    ownsBrowser = true
    ended.value = false
    return
  }
  if (state.state === 'error' || (state.state === 'stopped' && previous === 'running')) {
    ownsBrowser = false
    void recover()
  }
}

async function waitForRunning(run: number) {
  const deadline = Date.now() + START_TIMEOUT_MS
  while (run === generation && browser.value.state === 'starting' && Date.now() < deadline) {
    await delay(STATE_POLL_MS)
    if (run !== generation) return
    try {
      applyState(await api.get('/api/browser', browserStateSchema))
    } catch (error) {
      if (run !== generation || (error instanceof ApiError && error.status === 401)) return
      fail()
      return
    }
  }
  if (run !== generation || browser.value.state !== 'starting') return
  fail()
  void api.post('/api/browser/stop', {}, browserStateSchema).catch(() => undefined)
}

async function ensureRunning() {
  const run = ++generation
  ended.value = false
  loaded.value = true
  try {
    const started = await api.post('/api/browser/start', {}, browserStateSchema)
    applyState(started)
    if (started.state === 'error') {
      fail()
      return
    }
    if (run !== generation) return
    await waitForRunning(run)
  } catch (error) {
    if (run !== generation || (error instanceof ApiError && error.status === 401)) return
    fail()
  }
}

async function recover() {
  if (recovering) return
  if (recoverAttempts <= 0) {
    fail()
    return
  }
  recoverAttempts -= 1
  recovering = true
  try {
    await ensureRunning()
  } finally {
    recovering = false
  }
}

function retry() {
  recoverAttempts = RECOVER_ATTEMPTS
  void ensureRunning()
}

function stopOnExit() {
  if (!ownsBrowser) return
  ownsBrowser = false
  stopBrowserBeacon(browser.value.generation || undefined)
}

onMounted(() => {
  window.addEventListener('pagehide', stopOnExit)
  void ensureRunning()
})
onBeforeUnmount(() => {
  generation += 1
  window.removeEventListener('pagehide', stopOnExit)
  stopOnExit()
})

useBrowserHeartbeat(heartbeatActive, applyState)
</script>

<template>
  <div class="browser-shell">
    <BrowserWindow :stream-url="browser.stream_url" :generation="browser.generation" :state="phase" @retry="retry" />
  </div>
</template>
