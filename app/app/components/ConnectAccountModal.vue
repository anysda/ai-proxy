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
const phase = ref<'starting' | 'streaming' | 'error' | 'expired'>('starting')
const errorText = ref('')
let flowState = ''

let statusTimer: ReturnType<typeof setInterval> | null = null
let expiryTimer: ReturnType<typeof setTimeout> | null = null
let currentFlowId = 0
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
  if (flowState) cancelFlow(provider, flowState)
}

function fail(reason: unknown) {
  clearTimers()
  phase.value = 'error'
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

function onExpired(flowId: number) {
  if (flowId !== currentFlowId || !active) return
  clearTimers()
  phase.value = 'expired'
  stopFlow()
}

async function pollStatus(flowId: number) {
  if (flowId !== currentFlowId || !active || stopped) return
  try {
    const { status, message } = await api.post(
      `/api/providers/${provider}/oauth/status`, { state: flowState },
      oauthStatusSchema
    )
    if (flowId !== currentFlowId || !active || stopped) return
    if (status === 'done') {
      finish()
    } else if (status === 'error') {
      fail(new ApiError(0, 'oauth_error', message || 'Sign-in failed'))
    }
  } catch (error) {
    if (flowId !== currentFlowId || !active || stopped) return
    if (error instanceof ApiError && error.status >= 400 && error.status < 500) fail(error)
    // Poll failures are transient; the expiry timer bounds the wait.
  }
}

async function waitForStream(flowId: number, expectedGeneration: number) {
  for (let attempt = 0; attempt < STREAM_POLL_ATTEMPTS; attempt++) {
    if (flowId !== currentFlowId || !active || stopped) return
    try {
      const browser = await api.get('/api/browser', browserStateSchema)
      if (flowId !== currentFlowId || !active || stopped) return
      if (browser.state === 'running' && browser.stream_url) {
        if (browser.generation !== expectedGeneration) {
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
  if (flowId !== currentFlowId || !active || stopped) return
  fail(new ApiError(0, 'browser_timeout', 'The browser did not start'))
}

async function begin() {
  clearTimers()
  const flowId = ++currentFlowId
  const owner = props.provider
  provider = owner
  active = true
  stopped = false
  phase.value = 'starting'
  errorText.value = ''
  flowState = ''

  expiryTimer = setTimeout(() => onExpired(flowId), EXPIRY_MS)

  try {
    const started = await api.post(
      `/api/providers/${owner}/oauth/start`,
      {},
      oauthStartSchema
    )
    if (flowId !== currentFlowId || stopped) {
      cancelFlow(owner, started.state)
      return
    }
    flowState = started.state
    statusTimer = setInterval(() => void pollStatus(flowId), STATUS_POLL_MS)
    void pollStatus(flowId)
    await waitForStream(flowId, started.generation)
  } catch (error) {
    if (flowId !== currentFlowId) return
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
  window.removeEventListener('keydown', onKeydown, true)
  window.removeEventListener('pagehide', stopFlow)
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
      <div v-if="phase === 'streaming'" ref="viewport" class="browser-stage" />
      <div v-else class="browser-stage">
        <div class="browser-center">
          <template v-if="phase === 'expired'">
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
