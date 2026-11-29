<script setup lang="ts">
const route = useRoute()
</script>

<template>
  <div>
    <div class="light" />
    <div class="wrap browser-wrap">
      <AppHeader />
      <main :key="route.path" class="browser-main tab on">
        <slot />
      </main>
    </div>
  </div>
</template>
