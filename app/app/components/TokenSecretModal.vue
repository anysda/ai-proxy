<script setup lang="ts">
const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{
  title: string
  label: string
  token: string
}>()
const toast = useToast()

async function copy() {
  try {
    await navigator.clipboard.writeText(props.token)
    toast.add({ title: 'Copied' })
  } catch {
    // The clipboard can be unavailable outside a secure context.
  }
}
</script>

<template>
  <UModal v-model:open="open" :title="props.title" :close="false" :ui="{ content: 'sm:max-w-xl' }">
    <template #body>
      <div class="space-y-3">
        <div>
          <p class="text-sm text-muted whitespace-pre-wrap">{{ props.label }}</p>
          <div class="mt-2 flex items-start gap-2">
            <code class="secret-value font-mono">
              {{ props.token }}
            </code>
            <UButton class="pill" label="Copy" @click="copy" />
          </div>
        </div>
        <p class="text-xs text-muted">Shown once.</p>
      </div>
    </template>
  </UModal>
</template>
