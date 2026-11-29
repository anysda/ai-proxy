<script setup lang="ts">
const route = useRoute()
</script>

<template>
  <div>
    <div class="light" />
    <div class="wrap panel-wrap">
      <AppHeader />
      <main :key="route.path" class="tab on">
        <slot />
      </main>
    </div>
  </div>
</template>
