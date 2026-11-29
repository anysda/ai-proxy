<script setup lang="ts">
const { browser, phase, retry } = usePanelBrowser()
</script>

<template>
  <div class="browser-shell">
    <BrowserWindow :stream-url="browser.stream_url" :generation="browser.generation" :state="phase" @retry="retry" />
  </div>
</template>
