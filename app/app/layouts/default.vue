<script setup lang="ts">
import { signInViewportKey } from '~/utils/signInViewport'

const signInViewport = shallowRef<HTMLElement | null>(null)
provide(signInViewportKey, signInViewport)
const { browser, phase, retry } = usePanelBrowser()
const session = useSession()
const route = useRoute()
const isBrowser = computed(() => route.path === '/panel/browser')
</script>

<template>
  <div>
    <div class="light" />
    <div class="wrap" :class="isBrowser ? 'browser-wrap' : 'panel-wrap'">
      <AppHeader />
      <main v-show="!isBrowser" :key="route.path" class="tab" :class="{ on: !isBrowser }">
        <slot />
      </main>
      <main v-if="session" class="tab browser-main" :class="{ on: isBrowser }" :inert="!isBrowser">
        <div class="browser-shell">
          <BrowserWindow
            :stream-url="browser.stream_url" :generation="browser.generation" :state="phase"
            :sign-in-viewport="signInViewport" :active="isBrowser" @retry="retry"
          />
        </div>
      </main>
    </div>
  </div>
</template>
