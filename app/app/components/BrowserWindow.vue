<script setup lang="ts">
import gmailLogo from '~/assets/brands/gmail.svg'
import claudeLogo from '~/assets/brands/claude.svg'
import chatgptLogo from '~/assets/brands/chatgpt.svg'
import { ApiError, errorMessage } from '~/utils/api'
import { normalizeAddress } from '~/utils/browser'
import { browserTabsSchema } from '~/utils/schemas'
import type { BrowserTabs } from '~/utils/schemas'

const props = defineProps<{
  signInViewport: HTMLElement | null
  active: boolean
  streamUrl: string
  state: 'starting' | 'running' | 'ended'
  generation?: number
}>()
const emit = defineEmits<{ retry: [] }>()

const TABS_POLL_MS = 2_000

const shortcuts = [
  { name: 'Gmail', url: 'https://mail.google.com/', logo: gmailLogo },
  { name: 'Claude', url: 'https://claude.ai/', logo: claudeLogo },
  { name: 'ChatGPT', url: 'https://chatgpt.com/', logo: chatgptLogo }
]

const api = useApi()
const tabs = ref<BrowserTabs>({ active: null, tabs: [] })
const draftAddress = ref<string | null>(null)
const tabBusy = ref(false)
const actionError = ref('')
let tabsTimer: ReturnType<typeof setInterval> | null = null

const activeTab = computed(() => tabs.value.tabs.find((tab) => tab.id === tabs.value.active) ?? null)
const ready = computed(() => props.state === 'running' && activeTab.value !== null)
const controlsDisabled = computed(() => !ready.value || tabBusy.value)
const address = computed({
  get: () => draftAddress.value ?? activeTab.value?.url ?? 'https://duckduckgo.com/',
  set: (value: string) => { draftAddress.value = value }
})

let revision = 0
let polling = false

async function loadTabs() {
  if (tabBusy.value || polling) return
  polling = true
  const current = revision
  try {
    const snapshot = await api.get('/api/browser/tabs', browserTabsSchema)
    if (current !== revision) return
    tabs.value = snapshot
  } catch (error) {
    if (current !== revision || (error instanceof ApiError && error.status === 401)) return
    actionError.value = errorMessage(error)
  } finally {
    polling = false
  }
}

function stopTabsPolling() {
  revision++
  if (tabsTimer === null) return
  clearInterval(tabsTimer)
  tabsTimer = null
}

watch(
  [() => props.state, () => props.generation],
  ([state]) => {
    stopTabsPolling()
    tabs.value = { tabs: [], active: null }
    actionError.value = ''
    if (state === 'running') {
      tabsTimer = setInterval(() => void loadTabs(), TABS_POLL_MS)
      void loadTabs()
    }
  },
  { immediate: true }
)

async function changeTabs(request: () => Promise<BrowserTabs>) {
  if (controlsDisabled.value) return
  const current = ++revision
  const draft = draftAddress.value
  tabBusy.value = true
  actionError.value = ''
  try {
    const snapshot = await request()
    if (current !== revision) return
    tabs.value = snapshot
    if (draftAddress.value === draft) draftAddress.value = null
  } catch (error) {
    if (current !== revision || (error instanceof ApiError && error.status === 401)) return
    actionError.value = errorMessage(error)
  } finally {
    tabBusy.value = false
  }
}

function postAction(action: string, body = {}) {
  return changeTabs(() => api.post(`/api/browser/${action}`, body, browserTabsSchema))
}

function closeTab(id: string) {
  void changeTabs(() => api.del(`/api/browser/tabs/${id}`, browserTabsSchema))
}

function submitAddress() {
  const url = normalizeAddress(address.value)
  if (url === null) draftAddress.value = null
  else void postAction('navigate', { url })
}

// Fetch the decoder while the unit starts, not after it is ready to paint.
onMounted(() => { void import('@novnc/novnc/lib/rfb').catch(() => undefined) })
onBeforeUnmount(stopTabsPolling)
</script>

<template>
  <div class="browser-window">
    <div v-if="state !== 'ended'" class="browser-toolbar">
      <div class="browser-controls">
        <div class="btabs" role="tablist" aria-label="Browser tabs">
          <div v-if="!tabs.tabs.length" class="btab">
            <button type="button" class="btab-label" role="tab" aria-selected="false" disabled>
              DuckDuckGo · {{ state === 'starting' ? 'Starting…' : 'Loading tabs…' }}
            </button>
          </div>
          <div v-for="tab in tabs.tabs" :key="tab.id" class="btab" :class="{ on: tab.id === tabs.active }">
            <button
              type="button"
              role="tab"
              class="btab-label"
              :aria-selected="tab.id === tabs.active"
              :title="tab.url"
              :disabled="controlsDisabled"
              @click="tab.id !== tabs.active && postAction(`tabs/${tab.id}/activate`)"
            >
              {{ tab.title || tab.url }}
            </button>
            <button
              type="button"
              class="bx"
              :aria-label="`Close ${tab.title || tab.url}`"
              :disabled="controlsDisabled"
              @click.stop="closeTab(tab.id)"
            >
              <UIcon name="i-lucide-x" class="size-3" aria-hidden="true" />
            </button>
          </div>
        </div>
        <button type="button" class="badd" aria-label="New tab" :disabled="controlsDisabled" @click="postAction('tabs')">
          <UIcon name="i-lucide-plus" class="size-4" aria-hidden="true" />
        </button>
        <div class="browser-shortcuts" role="group" aria-label="Open in a new remote tab">
          <button
            v-for="site in shortcuts" :key="site.name" type="button" class="badd browser-shortcut"
            :aria-label="site.name" :title="`Open ${site.name} in a new remote tab`" :disabled="controlsDisabled"
            @click="postAction('tabs', { url: site.url })"
          >
            <img :src="site.logo" alt="" width="18" height="18">
          </button>
        </div>
      </div>
      <div class="browser-controls">
        <button type="button" class="badd" aria-label="Back" title="Back" :disabled="controlsDisabled" @click="postAction('back')">
          <UIcon name="i-lucide-arrow-left" class="size-4" aria-hidden="true" />
        </button>
        <button type="button" class="badd" aria-label="Reload" title="Reload" :disabled="controlsDisabled" @click="postAction('reload')">
          <UIcon name="i-lucide-rotate-cw" class="size-4" aria-hidden="true" />
        </button>
        <input
          v-model="address"
          class="in browser-address"
          type="text"
          inputmode="url"
          aria-label="Address or search"
          placeholder="Search or enter an address"
          @keydown.enter.prevent="submitAddress"
          @keydown.escape="draftAddress = null"
        >
      </div>
    </div>
    <p v-if="actionError" role="alert" class="browser-error">{{ actionError }}</p>
    <div class="browser-stage">
      <Teleport v-if="state === 'running'" :to="signInViewport ?? 'body'" :disabled="!signInViewport">
        <RemoteBrowser :key="`${streamUrl}#${props.generation ?? 0}`" :stream-url="streamUrl" :active="active || !!signInViewport" />
      </Teleport>
      <div v-else-if="state === 'ended'" class="browser-center">
        <UIcon name="i-lucide-unplug" class="size-5 text-dimmed" aria-hidden="true" />
        <UButton class="pill" label="Retry" @click="emit('retry')" />
      </div>
      <div v-else class="browser-center" data-testid="browser-loading">
        <UIcon name="i-lucide-loader-circle" class="size-6 animate-spin text-dimmed" aria-hidden="true" />
      </div>
    </div>
  </div>
</template>
