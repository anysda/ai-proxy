<script setup lang="ts">
import type { Provider } from '~/utils/schemas'
import { ApiError, errorMessage } from '~/utils/api'
import { stopBrowserBeacon } from '~/utils/browser'
import { browserStateSchema, oauthStartSchema, oauthStatusSchema } from '~/utils/schemas'

const EXPIRY_MS = 5 * 60 * 1000
const STATUS_POLL_MS = 2_000
const STREAM_POLL_MS = 1_000
const STREAM_POLL_ATTEMPTS = 30

const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{ provider: Provider }>()
const emit = defineEmits<{ done: [] }>()

const api = useApi()
const phase = ref<'starting' | 'streaming' | 'error'>('starting')
const errorText = ref('')
const expired = ref(false)
const failed = ref(false)
const streamUrl = ref('')
const state = ref('')
// The browser may be restarted right after the modal closes; stopping with the
// generation of this run keeps a stale stop from killing the new one.
const browserGeneration = ref(0)

const streaming = computed(
  () => phase.value === 'streaming' && !expired.value && !failed.value && streamUrl.value !== ''
)

let statusTimer: ReturnType<typeof setInterval> | null = null
let expiryTimer: ReturnType<typeof setTimeout> | null = null
let generation = 0
let active = false
let stopped = false

function clearTimers() {
  if (statusTimer !== null) {
    clearInterval(statusTimer)
    statusTimer = null
  }
  if (expiryTimer !== null) {
    clearTimeout(expiryTimer)
    expiryTimer = null
  }
}

function stopBrowser() {
  if (stopped) return
  stopped = true
  if (!browserGeneration.value) return
  void api.post('/api/browser/stop', { generation: browserGeneration.value }, browserStateSchema).catch(() => undefined)
}

function stopBrowserOnUnload() {
  if (stopped) return
  stopped = true
  if (browserGeneration.value) stopBrowserBeacon(browserGeneration.value)
}

function fail(reason: unknown) {
  if (statusTimer !== null) {
    clearInterval(statusTimer)
    statusTimer = null
  }
  phase.value = 'error'
  failed.value = true
  errorText.value = errorMessage(reason)
  stopBrowser()
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function finish() {
  clearTimers()
  stopBrowser()
  active = false
  emit('done')
  open.value = false
}

function onExpired(run: number) {
  if (run !== generation || !active) return
  if (statusTimer !== null) {
    clearInterval(statusTimer)
    statusTimer = null
  }
  expired.value = true
  stopBrowser()
}

async function pollStatus(run: number) {
  if (run !== generation || !active || failed.value || expired.value) return
  try {
    const { status, message } = await api.get(
      `/api/providers/${props.provider}/oauth/status?state=${encodeURIComponent(state.value)}`,
      oauthStatusSchema
    )
    if (run !== generation || !active || failed.value || expired.value) return
    if (status === 'done') {
      finish()
    } else if (status === 'error') {
      fail(new ApiError(0, 'oauth_error', message || 'Sign-in failed'))
    }
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return
    // Poll failures are transient; the expiry timer bounds the wait.
  }
}

async function waitForStream(run: number) {
  for (let attempt = 0; attempt < STREAM_POLL_ATTEMPTS; attempt++) {
    if (run !== generation || !active || failed.value || expired.value) return
    try {
      const browser = await api.get('/api/browser', browserStateSchema)
      if (run !== generation || failed.value || expired.value) return
      if (browser.state === 'running' && browser.stream_url) {
        streamUrl.value = browser.stream_url
        if (browser.generation !== browserGeneration.value) {
          fail(new Error('Sign-in session ended'))
          return
        }
        phase.value = 'streaming'
        return
      }
      if (browser.state === 'error' || browser.state === 'stopped') {
        fail(new ApiError(0, 'browser_error', 'The browser did not start'))
        return
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return
    }
    await delay(STREAM_POLL_MS)
  }
  if (run !== generation || !active || failed.value || expired.value) return
  fail(new ApiError(0, 'browser_timeout', 'The browser did not start'))
}

async function begin() {
  clearTimers()
  generation += 1
  const run = generation
  active = true
  stopped = false
  phase.value = 'starting'
  errorText.value = ''
  expired.value = false
  failed.value = false
  streamUrl.value = ''
  state.value = ''
  browserGeneration.value = 0

  expiryTimer = setTimeout(() => onExpired(run), EXPIRY_MS)

  try {
    const started = await api.post(
      `/api/providers/${props.provider}/oauth/start`,
      {},
      oauthStartSchema
    )
    if (run !== generation || stopped) {
      void api.post('/api/browser/stop', { generation: started.generation }, browserStateSchema).catch(() => undefined)
      return
    }
    browserGeneration.value = started.generation
    state.value = started.state
    statusTimer = setInterval(() => void pollStatus(run), STATUS_POLL_MS)
    void pollStatus(run)
    await waitForStream(run)
  } catch (error) {
    if (run !== generation) return
    fail(error)
  }
}

// The RFB canvas owns the keyboard while the website is shown, so Escape is
// caught before it reaches the remote page and closes this window.
function onKeydown(event: KeyboardEvent) {
  if (!active || event.key !== 'Escape') return
  event.preventDefault()
  event.stopPropagation()
  finish()
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown, true)
  window.addEventListener('pagehide', stopBrowserOnUnload)
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown, true)
  window.removeEventListener('pagehide', stopBrowserOnUnload)
})

watch(
  open,
  (isOpen) => {
    if (isOpen) {
      void begin()
      return
    }
    if (!active) return
    active = false
    clearTimers()
    stopBrowser()
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  clearTimers()
  if (!active) return
  active = false
  stopBrowserOnUnload()
})

useBrowserHeartbeat(computed(() => open.value && !expired.value && phase.value !== 'error'))
</script>

<template>
  <UModal
    v-model:open="open"
    :close="false"
    :ui="{ content: 'browser-frame sm:max-w-4xl divide-y-0 ring-0 outline-none', body: 'p-0' }"
  >
    <template #body>
      <div class="browser-stage">
        <RemoteBrowser v-if="streaming" :key="browserGeneration" :stream-url="streamUrl" />
        <div v-else class="browser-center">
          <template v-if="expired">
            <p class="connect-note">Link expired, start again</p>
            <UButton class="pill" label="Try again" @click="begin" />
          </template>
          <template v-else-if="phase === 'error'">
            <p class="connect-note" role="alert">{{ errorText }}</p>
            <UButton class="pill" label="Try again" @click="begin" />
          </template>
          <UIcon v-else name="i-lucide-loader-circle" class="size-6 animate-spin text-dimmed" aria-hidden="true" />
        </div>
      </div>
    </template>
  </UModal>
</template>
