<script setup lang="ts">
const props = defineProps<{ endpoint: string }>()
const toast = useToast()

async function copy() {
  try {
    await navigator.clipboard.writeText(props.endpoint)
    toast.add({ title: 'Copied' })
  } catch {
    // The clipboard can be unavailable outside a secure context.
  }
}
</script>

<template>
  <section class="card endpoint-card">
    <div class="fhead">
      <h2>Client endpoint</h2>
      <UButton class="pill table-action" label="Copy" @click="copy" />
    </div>
    <div class="endpoint-value">
      <code :title="props.endpoint">{{ props.endpoint }}</code>
    </div>
  </section>
</template>
