<script setup lang="ts">
import { TOKEN_LABEL_NOTE, tokenLabelSchema } from '~/utils/schemas'

const open = defineModel<boolean>('open', { required: true })
const props = withDefaults(
  defineProps<{
    mode: 'create' | 'rotate'
    initialLabel?: string
    objectLabel?: string
    usedLabels?: string[]
    busy: boolean
    error: string
  }>(),
  { initialLabel: '', objectLabel: '', usedLabels: () => [] }
)
const emit = defineEmits<{
  submit: [label: string]
  clearError: []
}>()

const label = ref('')
const localError = ref('')

const errorText = computed(() => localError.value || props.error)

watch(
  open,
  (isOpen) => {
    if (!isOpen) return
    label.value = props.initialLabel
    localError.value = ''
  },
  { immediate: true }
)

function onInput() {
  localError.value = ''
  if (props.error) emit('clearError')
}

function submit() {
  const parsed = tokenLabelSchema.safeParse(label.value)
  if (!parsed.success) {
    localError.value = parsed.error.issues[0]?.message ?? 'Invalid label'
    return
  }
  if (props.usedLabels.some((used) => used.toLowerCase() === parsed.data.toLowerCase())) {
    localError.value = 'Name already exists'
    return
  }
  localError.value = ''
  emit('submit', parsed.data)
}
</script>

<template>
  <UModal
    v-model:open="open"
    :title="props.mode === 'create' ? 'New token' : 'Rotate token'"
    :close="false"
    :ui="{ content: 'sm:max-w-md', footer: 'justify-end' }"
  >
    <template #body>
      <form class="space-y-4" @submit.prevent="submit">
        <p v-if="props.mode === 'rotate'" class="text-sm text-default">
          Rotate the token "{{ props.objectLabel }}"?
        </p>
        <UFormField label="Label" :error="errorText || undefined">
          <UInput
            v-model="label"
            class="w-full"
            autofocus
            autocomplete="off"
            maxlength="40"
            @input="onInput"
          />
          <template #help>
            <span class="text-xs text-muted">{{ TOKEN_LABEL_NOTE }}</span>
          </template>
        </UFormField>
      </form>
    </template>
    <template #footer>
      <UButton class="pill" label="Cancel" :disabled="props.busy" @click="open = false" />
      <UButton
        class="pill w"
        :label="props.mode === 'create' ? 'Create' : 'Rotate'"
        :loading="props.busy"
        @click="submit"
      />
    </template>
  </UModal>
</template>
