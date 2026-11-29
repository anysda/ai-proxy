<script setup lang="ts">
import { ApiError, apiFetch, errorMessage } from '~/utils/api'
import { passwordChangeRequestSchema, sessionSchema } from '~/utils/schemas'

const open = defineModel<boolean>('open', { required: true })
const session = useSession()
const currentPassword = ref('')
const newPassword = ref('')
const confirmation = ref('')
const currentError = ref('')
const newError = ref('')
const requestError = ref('')
const busy = ref(false)

watch(open, (isOpen) => {
  if (!isOpen) return
  currentPassword.value = ''
  newPassword.value = ''
  confirmation.value = ''
  currentError.value = ''
  newError.value = ''
  requestError.value = ''
})

function clearErrors() {
  currentError.value = ''
  newError.value = ''
  requestError.value = ''
}

async function submit() {
  if (busy.value) return
  clearErrors()
  const parsed = passwordChangeRequestSchema.safeParse({
    current_password: currentPassword.value,
    new_password: newPassword.value
  })
  if (!parsed.success) {
    for (const issue of parsed.error.issues) {
      if (issue.path[0] === 'current_password') currentError.value = issue.message
      else newError.value = issue.message
    }
    return
  }
  if (confirmation.value !== parsed.data.new_password) {
    newError.value = 'Passwords do not match'
    return
  }

  busy.value = true
  try {
    await apiFetch('/api/password', { method: 'POST', body: parsed.data, schema: sessionSchema })
    open.value = false
  } catch (error) {
    if (error instanceof ApiError && error.status === 401 && error.code !== 'wrong_password') {
      session.value = false
      await navigateTo('/panel/login')
      return
    }
    requestError.value = errorMessage(error)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <UModal
    v-model:open="open"
    title="Change password"
    :close="false"
    :ui="{ content: 'sm:max-w-md', footer: 'justify-end' }"
  >
    <template #body>
      <form class="space-y-4" @submit.prevent="submit">
        <UFormField label="Current password" :error="currentError || undefined">
          <UInput
            v-model="currentPassword"
            type="password"
            class="w-full"
            autofocus
            autocomplete="current-password"
            @input="clearErrors"
          />
        </UFormField>
        <UFormField label="New password" :error="newError || undefined">
          <UInput
            v-model="newPassword"
            type="password"
            class="w-full"
            autocomplete="new-password"
            @input="clearErrors"
          />
        </UFormField>
        <UFormField label="Repeat new password">
          <UInput
            v-model="confirmation"
            type="password"
            class="w-full"
            autocomplete="new-password"
            @input="newError = ''"
          />
        </UFormField>
        <p v-if="requestError" role="alert" class="text-sm text-error">{{ requestError }}</p>
      </form>
    </template>
    <template #footer>
      <UButton class="pill" label="Cancel" :disabled="busy" @click="open = false" />
      <UButton class="pill w" label="Change password" :loading="busy" @click="submit" />
    </template>
  </UModal>
</template>
