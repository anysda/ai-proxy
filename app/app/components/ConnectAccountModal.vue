<script setup lang="ts">
import { signInViewportKey } from '~/utils/signInViewport'
import type { Provider } from '~/utils/schemas'
import { ApiError, errorMessage } from '~/utils/api'
import { browserStateSchema, oauthStartSchema, oauthStatusSchema } from '~/utils/schemas'

const EXPIRY_MS = 5 * 60 * 1000
const STATUS_POLL_MS = 2_000
const STREAM_POLL_MS = 1_000
const STREAM_POLL_ATTEMPTS = 30

const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{ provider: Provider }>()
const emit = defineEmits<{ done: [] }>()

const signInViewport = inject(signInViewportKey)!
const viewport = useTemplateRef<HTMLElement>('viewport')
watch(viewport, element => { signInViewport.value = element }, { flush: 'sync' })
const api = useApi()
const phase = ref<'starting' | 'streaming' | 'error'>('starting')
const errorText = ref('')
const expired = ref(false)
const failed = ref(false)
const streamUrl = ref('')
const state = ref('')
const browserGeneration = ref(0)

const streaming = computed(
  () => phase.value === 'streaming' && !expired.value && !failed.value && streamUrl.value !== ''
)

let statusTimer: ReturnType<typeof setInterval> | null = null
let expiryTimer: ReturnType<typeof setTimeout> | null = null
let generation = 0
let active = false
let stopped = false
let provider: Provider = props.provider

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

function cancelFlow(owner: Provider, flowState: string) {
  // A pagehide can arrive after a new flow has opened in another panel.
  void fetch(`/api/providers/${owner}/oauth/cancel`, {
    method: 'POST', credentials: 'same-origin', keepalive: true,
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ state: flowState })
  }).catch(() => undefined)
}

function stopFlow() {
  if (stopped) return
  stopped = true
  if (state.value) cancelFlow(provider, state.value)
}

function fail(reason: unknown) {
  if (statusTimer !== null) {
    clearInterval(statusTimer)
    statusTimer = null
  }
  phase.value = 'error'
  failed.value = true
  errorText.value = errorMessage(reason)
  stopFlow()
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function finish() {
  clearTimers()
  stopFlow()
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
  stopFlow()
}

async function pollStatus(run: number) {
  if (run !== generation || !active || failed.value || expired.value) return
  try {
    const { status, message } = await api.post(
      `/api/providers/${provider}/oauth/status`, { state: state.value },
      oauthStatusSchema
    )
    if (run !== generation || !active || failed.value || expired.value) return
    if (status === 'done') {
      finish()
    } else if (status === 'error') {
      fail(new ApiError(0, 'oauth_error', message || 'Sign-in failed'))
    }
  } catch (error) {
    if (run !== generation || !active || stopped) return
    if (error instanceof ApiError && error.status >= 400 && error.status < 500) fail(error)
    // Poll failures are transient; the expiry timer bounds the wait.
  }
}

async function waitForStream(run: number) {
  for (let attempt = 0; attempt < STREAM_POLL_ATTEMPTS; attempt++) {
    if (run !== generation || !active || failed.value || expired.value) return
    try {
      const browser = await api.get('/api/browser', browserStateSchema)
      if (run !== generation || !active || stopped || failed.value || expired.value) return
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
  const owner = props.provider
  provider = owner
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
      `/api/providers/${owner}/oauth/start`,
      {},
      oauthStartSchema
    )
    if (run !== generation || stopped) {
      cancelFlow(owner, started.state)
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
  window.addEventListener('pagehide', stopFlow)
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown, true)
  window.removeEventListener('pagehide', stopFlow)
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
    stopFlow()
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  clearTimers()
  if (!active) return
  active = false
  stopFlow()
})

</script>

<template>
  <UModal
    v-model:open="open"
    :close="false"
    :ui="{ content: 'browser-frame sm:max-w-4xl divide-y-0 ring-0 outline-none', body: 'p-0' }"
  >
    <template #body>
      <div v-if="streaming" ref="viewport" class="browser-stage" />
      <div v-else class="browser-stage">
        <div class="browser-center">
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
