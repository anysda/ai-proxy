<script setup lang="ts">
const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{
  title: string
  message: string
  confirmLabel: string
  busy: boolean
  error: string
}>()
const emit = defineEmits<{ confirm: [] }>()
</script>

<template>
  <UModal v-model:open="open" :title="props.title" :close="false" :ui="{ content: 'sm:max-w-md', footer: 'justify-end' }">
    <template #body>
      <div class="space-y-3">
        <p class="text-sm text-default whitespace-pre-wrap">{{ props.message }}</p>
        <p v-if="props.error" class="text-sm text-error">{{ props.error }}</p>
      </div>
    </template>
    <template #footer>
      <UButton class="pill" label="Cancel" :disabled="props.busy" @click="open = false" />
      <UButton class="pill redw" :label="props.confirmLabel" :loading="props.busy" @click="emit('confirm')" />
    </template>
  </UModal>
</template>
