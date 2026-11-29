<script setup lang="ts">
const route = useRoute()
const isBrowser = computed(() => route.path === '/panel/browser')
</script>

<template>
  <div>
    <div class="light" />
    <div class="wrap" :class="isBrowser ? 'browser-wrap' : 'panel-wrap'">
      <AppHeader />
      <main :key="route.path" class="tab on" :class="{ 'browser-main': isBrowser }">
        <slot />
      </main>
    </div>
  </div>
</template>
