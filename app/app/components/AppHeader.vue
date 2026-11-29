<script setup lang="ts">
import type { DropdownMenuItem } from '@nuxt/ui'
import { authMethodsSchema, sessionSchema } from '~/utils/schemas'

const route = useRoute()
const session = useSession()
const panelData = [useProviderData('anthropic'), useProviderData('openai'), useVpnData()]
const passwordOpen = ref(false)
// Authentik-only installs have no panel password: hide the action the server rejects.
const passwordLogin = ref(true)

const tabs = [
  { label: 'VPN', to: '/panel/vpn' },
  { label: 'Anthropic', to: '/panel/anthropic' },
  { label: 'OpenAI', to: '/panel/openai' },
  { label: 'Browser', to: '/panel/browser' }
] as const

const nav = useTemplateRef('nav')
const indicator = useTemplateRef('indicator')
// The browser route has its own layout. Carry the visible position across that remount.
const previousPill = useState<{ left: number, width: number } | null>('previous-tab-pill', () => null)
let observer: ResizeObserver | undefined
const router = useRouter()

function positionPill() {
  const pill = indicator.value
  const active = nav.value?.querySelector<HTMLElement>('a.on')
  if (!pill || !active) return
  pill.style.transform = `translateX(${active.offsetLeft}px)`
  pill.style.width = `${active.offsetWidth}px`
}

onMounted(() => {
  const pill = indicator.value!
  const previous = previousPill.value
  if (previous) {
    pill.style.transform = `translateX(${previous.left - pill.getBoundingClientRect().left}px)`
    pill.style.width = `${previous.width}px`
    previousPill.value = null
  } else {
    positionPill()
  }
  // Commit the first position before enabling interpolation to the destination.
  pill.getBoundingClientRect()
  pill.classList.add('ready')
  positionPill()
  observer = new ResizeObserver(positionPill)
  nav.value!.querySelectorAll('a').forEach(link => observer!.observe(link))
})
watch(() => route.path, positionPill, { flush: 'post' })
onBeforeUnmount(() => {
  observer?.disconnect()
  const rect = indicator.value?.getBoundingClientRect()
  previousPill.value = rect?.width && tabs.some(tab => tab.to === router.currentRoute.value.path)
    ? { left: rect.left, width: rect.width } : null
})

const menu = computed<DropdownMenuItem[][]>(() => {
  const items: DropdownMenuItem[][] = [
    [{ label: 'Log out', icon: 'i-lucide-log-out', color: 'error', onSelect: logout }]
  ]
  if (passwordLogin.value) {
    items.unshift([
      { label: 'Change password', icon: 'i-lucide-key-round', onSelect: () => { passwordOpen.value = true } }
    ])
  }
  return items
})

onMounted(async () => {
  for (const tab of tabs) {
    if (tab.to !== '/panel/browser') void preloadRouteComponents(tab.to).catch(() => undefined)
  }
  // Browser has no shared data prefetch; its RFB starts only on the visible page.
  for (const screen of panelData) void screen.load().catch(() => undefined)

  try {
    const methods = await apiFetch('/api/auth/methods', { schema: authMethodsSchema })
    passwordLogin.value = methods.password
  } catch {
    // An older API without the endpoint keeps the password action.
  }
})

async function logout() {
  try {
    await apiFetch('/api/logout', { method: 'POST', schema: sessionSchema })
  } catch {
    // The session may already be gone; signing out locally is enough.
  }
  session.value = false
  await navigateTo('/panel/login')
}
</script>

<template>
  <header>
    <NuxtLink to="/panel/vpn" class="logo">
      <span>ai-proxy</span>
    </NuxtLink>
    <nav ref="nav" class="tabs" aria-label="Sections">
      <span ref="indicator" class="tab-indicator" aria-hidden="true" />
      <NuxtLink
        v-for="tab in tabs"
        :key="tab.to"
        :to="tab.to"
        :class="{ on: route.path === tab.to }"
        :aria-current="route.path === tab.to ? 'page' : undefined"
      >
        {{ tab.label }}
      </NuxtLink>
    </nav>
    <div class="hr">
      <UDropdownMenu :items="menu" :content="{ align: 'end' }">
        <button type="button" class="me" aria-label="Account menu @admin">
          <i aria-hidden="true">A</i>
          <div>@admin</div>
        </button>
      </UDropdownMenu>
    </div>
  </header>
  <PasswordChangeModal v-model:open="passwordOpen" />
</template>
