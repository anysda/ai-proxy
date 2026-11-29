<script setup lang="ts">
import type { AuthMethods } from '~/utils/schemas'

definePageMeta({ layout: 'auth' })

const password = ref('')
const error = ref('')
const busy = ref(false)
const session = useSession()
const route = useRoute()
const methods = ref<AuthMethods | null>(null)
// Nothing is rendered until the methods are known: showing the password form
// first and replacing it with the OIDC button made the field flash.
const methodsLoaded = ref(false)

const SSO_ERRORS: Readonly<Record<string, string>> = {
  sso_failed: 'OIDC did not complete the sign-in. Try again.',
  sso_not_allowed: 'This account is not allowed to sign in.'
}

// The ?error= code arrives after an unsuccessful return from Authentik.
const ssoError = computed(() => {
  const code = typeof route.query.error === 'string' ? route.query.error : ''
  return code === '' ? '' : (SSO_ERRORS[code] ?? 'OIDC sign-in failed.')
})
const shownError = computed(() => error.value || ssoError.value)
const ssoLabel = computed(() => methods.value?.oidc_label ?? 'OIDC')
const showSso = computed(() => methods.value?.oidc === true)
// While the methods are loading or /api/auth/methods is unreachable the password
// form stays: an older API without the route must not lock the owner out.
const showPasswordForm = computed(() => methodsLoaded.value && (methods.value === null || methods.value.password))
const showDivider = computed(() => showSso.value && showPasswordForm.value)

onMounted(async () => {
  try {
    methods.value = await apiFetch('/api/auth/methods', { schema: authMethodsSchema })
  } catch {
    // An older API without the route still has the password form.
    methods.value = null
  } finally {
    methodsLoaded.value = true
  }
})

async function submit() {
  if (busy.value) return
  const parsed = loginRequestSchema.safeParse({ password: password.value })
  if (!parsed.success) {
    error.value = parsed.error.issues[0]?.message ?? 'Enter the password'
    return
  }

  error.value = ''
  busy.value = true
  try {
    await apiFetch('/api/login', {
      method: 'POST',
      body: parsed.data,
      schema: sessionSchema
    })
    session.value = true
    await navigateTo('/panel/vpn')
  } catch (caught) {
    if (caught instanceof ApiError) {
      error.value = caught.status === 401 ? 'Wrong password' : caught.message
    } else {
      error.value = 'Cannot reach the server'
    }
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card lgn">
    <div class="logo">
      <span>ai-proxy</span>
    </div>

    <div v-if="shownError" class="al red" role="alert">{{ shownError }}</div>

    <a v-if="showSso" class="pill w lsso" href="/api/auth/oidc/start">
      <svg class="i" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 3l8 4v5c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V7z" />
      </svg>
      Sign in with {{ ssoLabel }}
    </a>

    <div v-if="showDivider" class="or">
      <span>or password</span>
    </div>

    <form v-if="showPasswordForm" @submit.prevent="submit">
      <label class="fl2">
        <span>Password</span>
        <input
          v-model="password"
          class="in"
          type="password"
          required
          autofocus
          autocomplete="current-password"
          :disabled="busy"
          @input="error = ''"
        >
      </label>
      <div class="mf">
        <UButton
          type="submit"
          class="pill w lgo"
          :loading="busy"
          :disabled="password.length === 0"
        >
          Sign in
        </UButton>
      </div>
    </form>
  </section>
</template>
