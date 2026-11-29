<script setup lang="ts">
import keysymImport from '@novnc/novnc/lib/input/keysym'
import { browserWebSocketUrl } from '~/utils/browser'
import { writeLocalClipboard } from '~/utils/clipboard'

// noVNC is CommonJS; the bundler interop can nest its default export.
const KeySym = (keysymImport as unknown as { default?: typeof keysymImport }).default ?? keysymImport

// Time for the browser's own paste to arrive before the clipboard is read directly.
const PASTE_FALLBACK_MS = 150
// The browser unit may still be bringing websockify up when the first RFB
// handshake happens; a short retry window hides that startup race.
const CONNECT_ATTEMPTS = 10
const CONNECT_RETRY_MS = 500

const props = withDefaults(defineProps<{ streamUrl: string; active?: boolean }>(), { active: true })

const target = ref<HTMLElement>()
const pasteArea = ref<HTMLTextAreaElement>()
const connection = ref<'connecting' | 'connected' | 'lost'>('connecting')
let client: import('@novnc/novnc/lib/rfb').default | null = null
let generation = 0
let pasteTimer: ReturnType<typeof setTimeout> | null = null
let pendingRemoteText = ''
let retryTimer: ReturnType<typeof setTimeout> | null = null
let connectAttempts = 0
let established = false
let closing = false

function clearRetryTimer() {
  if (retryTimer === null) return
  clearTimeout(retryTimer)
  retryTimer = null
}

function scheduleConnect(run: number) {
  if (closing || run !== generation) return
  if (connectAttempts >= CONNECT_ATTEMPTS) {
    setConnection('lost')
    return
  }
  connectAttempts += 1
  setConnection('connecting')
  clearRetryTimer()
  retryTimer = setTimeout(() => {
    retryTimer = null
    if (!closing) void connect()
  }, CONNECT_RETRY_MS)
}

function setConnection(value: 'connecting' | 'connected' | 'lost') {
  connection.value = value
}

async function copyRemoteText(text: string) {
  if (await writeLocalClipboard(text)) {
    if (pendingRemoteText === text) pendingRemoteText = ''
    return
  }
  // The next user gesture retries the write with fresh transient activation.
  pendingRemoteText = text
}

function onRemoteClipboard(event: Event) {
  const text = (event as CustomEvent<{ text: string }>).detail.text
  if (!props.active || text === '') return
  void copyRemoteText(text)
}

function onUserGesture() {
  if (props.active && pendingRemoteText !== '') void copyRemoteText(pendingRemoteText)
}

function forwardLocalText(text: string) {
  if (!props.active || text === '' || client === null) return
  client.clipboardPasteFrom(text)
  client.sendKey(KeySym.XK_Control_L, 'ControlLeft', true)
  client.sendKey(KeySym.XK_v, 'KeyV', true)
  client.sendKey(KeySym.XK_v, 'KeyV', false)
  client.sendKey(KeySym.XK_Control_L, 'ControlLeft', false)
}

function restoreCanvasFocus() {
  pasteArea.value?.blur()
  if (props.active) client?.focus()
}

function clearPasteTimer() {
  if (pasteTimer === null) return
  clearTimeout(pasteTimer)
  pasteTimer = null
}

function onPaste(event: ClipboardEvent) {
  const text = event.clipboardData?.getData('text/plain') ?? ''
  event.preventDefault()
  clearPasteTimer()
  forwardLocalText(text)
  restoreCanvasFocus()
}

function onKeyDown(event: KeyboardEvent) {
  if ((!event.ctrlKey && !event.metaKey) || event.altKey) return
  if (event.code !== 'KeyV' && event.key.toLowerCase() !== 'v') {
    // The remote desktop uses US shortcut letters even when the owner types Russian.
    if (event.ctrlKey && /^[а-яё]$/iu.test(event.key) && /^Key[A-Z]$/.test(event.code)) {
      event.preventDefault()
      event.stopPropagation()
      client?.sendKey(event.code.slice(3).toLowerCase().charCodeAt(0), event.code)
    }
    return
  }
  const area = pasteArea.value
  if (area === undefined) return
  // The canvas is not editable, so the browser's own paste needs a focused field.
  // The keydown itself stays unprevented: its default action pastes into the field.
  event.stopPropagation()
  area.value = ''
  area.focus()
  clearPasteTimer()
  pasteTimer = setTimeout(() => {
    pasteTimer = null
    // No paste event followed; read the clipboard while the key gesture is fresh.
    const current = client
    if (!navigator.clipboard) {
      restoreCanvasFocus()
      return
    }
    navigator.clipboard.readText().then((text) => {
      if (client === current) forwardLocalText(text)
    }).catch(() => undefined).finally(restoreCanvasFocus)
  }, PASTE_FALLBACK_MS)
}

async function connect() {
  const run = ++generation
  const previous = client
  client = null
  established = false
  previous?.disconnect()
  clearRetryTimer()
  setConnection('connecting')
  await nextTick()

  try {
    const url = browserWebSocketUrl(props.streamUrl)
    const module = await import('@novnc/novnc/lib/rfb')
    // noVNC is CommonJS; Nuxt's dynamic-import interop can nest its default export.
    const wrapped = module.default as unknown as { default?: typeof module.default }
    const RFB = wrapped.default ?? module.default
    if (run !== generation || !target.value) return

    const next = new RFB(target.value, url)
    client = next
    next.background = '#ffffff'
    next.scaleViewport = true
    next.clipViewport = false
    next.dragViewport = false
    next.resizeSession = false
    next.showDotCursor = false
    next.qualityLevel = 6
    next.compressionLevel = 2
    next.addEventListener('clipboard', onRemoteClipboard)
    next.addEventListener('connect', () => {
      if (run !== generation || client !== next) return
      connectAttempts = 0
      established = true
      setConnection('connected')
      // A late handshake must not take the Enter key from the address bar.
      if (props.active && document.activeElement === document.body) next.focus()
    })
    next.addEventListener('disconnect', () => {
      if (run !== generation || client !== next) return
      // A connection that used to work is reported to the owner instead of
      // retrying forever; only the initial handshake gets the retry window.
      if (established) setConnection('lost')
      else scheduleConnect(run)
    })
  } catch {
    scheduleConnect(run)
  }
}

function disconnect() {
  closing = true
  generation += 1
  clearPasteTimer()
  clearRetryTimer()
  const current = client
  client = null
  current?.disconnect()
}

watch(() => props.streamUrl, () => void connect())
onMounted(() => {
  window.addEventListener('pointerdown', onUserGesture, true)
  window.addEventListener('keydown', onUserGesture, true)
  void connect()
})
onBeforeUnmount(() => {
  window.removeEventListener('pointerdown', onUserGesture, true)
  window.removeEventListener('keydown', onUserGesture, true)
  disconnect()
})
</script>

<template>
  <div class="remote-client" data-testid="remote-browser-screen" @keydown.capture="onKeyDown">
    <div ref="target" class="remote-target" aria-label="Remote Chrome screen" />
    <textarea
      ref="pasteArea"
      class="paste-area"
      aria-hidden="true"
      tabindex="-1"
      autocomplete="off"
      autocapitalize="off"
      spellcheck="false"
      @paste="onPaste"
    />
    <div v-if="connection !== 'connected'" class="remote-overlay">
      <template v-if="connection === 'connecting'">
        <UIcon name="i-lucide-loader-circle" class="size-5 animate-spin text-dimmed" aria-hidden="true" />
      </template>
      <template v-else>
        <UIcon name="i-lucide-unplug" class="size-5 text-dimmed" aria-hidden="true" />
        <p>Connection lost</p>
        <UButton class="pill" label="Retry" @click="connect" />
      </template>
    </div>
  </div>
</template>
