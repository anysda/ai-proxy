<script setup lang="ts">
import type { Provider, TokenRecord, TokenSecret } from '~/utils/schemas'
import { ApiError, errorMessage } from '~/utils/api'
import { providerEndpoint, providerTitle } from '~/utils/provider'
import { okSchema, TOKEN_LIMIT, tokenSecretSchema } from '~/utils/schemas'

const props = defineProps<{ provider: Provider }>()
const api = useApi()
const providerData = useProviderData(props.provider)

const { data } = providerData
const loadError = ref('')
const account = computed(() => providerData.data.value?.account ?? null)
const tokens = computed(() => providerData.data.value?.tokens ?? [])
const endpoint = computed(() =>
  providerEndpoint(window.location.origin, props.provider, providerData.data.value?.endpoint)
)

async function load(fetchData: () => Promise<unknown> = providerData.load) {
  loadError.value = ''
  try {
    await fetchData()
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return
    loadError.value = errorMessage(error)
  }
}

onMounted(load)

const connectOpen = ref(false)

function openConnect() {
  connectOpen.value = true
}

const createOpen = ref(false)
const createBusy = ref(false)
const createError = ref('')

function openCreate() {
  if (tokens.value.length >= TOKEN_LIMIT) return
  createError.value = ''
  createOpen.value = true
}

const rotateToken = ref<TokenRecord | null>(null)
const rotateBusy = ref(false)
const rotateError = ref('')
const rotateOpen = computed({
  get: () => rotateToken.value !== null,
  set: (value: boolean) => {
    if (!value) rotateToken.value = null
  }
})

function openRotate(token: TokenRecord) {
  rotateError.value = ''
  rotateToken.value = token
}

const deleteToken = ref<TokenRecord | null>(null)
const deleteBusy = ref(false)
const deleteError = ref('')
const deleteOpen = computed({
  get: () => deleteToken.value !== null,
  set: (value: boolean) => {
    if (!value) deleteToken.value = null
  }
})

function openDelete(token: TokenRecord) {
  deleteError.value = ''
  deleteToken.value = token
}

const secretOpen = ref(false)
const secretTitle = ref('')
const secretLabel = ref('')
const secret = ref<TokenSecret | null>(null)

function showSecret(title: string, label: string, value: TokenSecret) {
  secretTitle.value = title
  secretLabel.value = label
  secret.value = value
  secretOpen.value = true
}

async function submitCreate(label: string) {
  if (createBusy.value || tokens.value.length >= TOKEN_LIMIT) return
  createError.value = ''
  createBusy.value = true
  try {
    const value = await api.post(`/api/providers/${props.provider}/tokens`, { label }, tokenSecretSchema)
    createOpen.value = false
    showSecret('Token created', label, value)
    await load(providerData.refresh)
  } catch (error) {
    createError.value = errorMessage(error)
  } finally {
    createBusy.value = false
  }
}

async function submitRotate(label: string) {
  const token = rotateToken.value
  if (!token || rotateBusy.value) return
  rotateError.value = ''
  rotateBusy.value = true
  try {
    const value = await api.post(
      `/api/providers/${props.provider}/tokens/${token.id}/rotate`,
      { label },
      tokenSecretSchema
    )
    rotateToken.value = null
    showSecret('Token rotated', label, value)
    await load(providerData.refresh)
  } catch (error) {
    rotateError.value = errorMessage(error)
  } finally {
    rotateBusy.value = false
  }
}

async function confirmDelete() {
  const token = deleteToken.value
  if (!token || deleteBusy.value) return
  deleteError.value = ''
  deleteBusy.value = true
  try {
    await api.del(`/api/providers/${props.provider}/tokens/${token.id}`, okSchema)
    deleteToken.value = null
    await load(providerData.refresh)
  } catch (error) {
    deleteError.value = errorMessage(error)
  } finally {
    deleteBusy.value = false
  }
}

const createUsedLabels = computed(() => tokens.value.map((token) => token.label))
const rotateUsedLabels = computed(() =>
  tokens.value.filter((token) => token.id !== rotateToken.value?.id).map((token) => token.label)
)

const deleteMessage = computed(() => `Delete the token "${deleteToken.value?.label ?? ''}"?`)
</script>

<template>
  <div class="provider-page">
    <div class="head">
      <div>
        <h1>{{ providerTitle(props.provider) }}</h1>
      </div>
    </div>
    <p v-if="loadError" role="alert" class="al red">{{ loadError }}</p>
    <template v-if="data">
      <div class="provider-grid">
        <AccountSection :account="account" @connect="openConnect" />
        <EndpointRow :endpoint="endpoint" />
      </div>
      <UsageSection v-if="account?.status === 'Connected'" :usage="data.usage" />
      <TokensSection
        :tokens="tokens"
        @create="openCreate"
        @rotate="openRotate"
        @delete="openDelete"
      />
    </template>

    <ConnectAccountModal
      v-model:open="connectOpen"
      :provider="props.provider"
      @done="load(providerData.refresh)"
    />

    <TokenFormModal
      v-model:open="createOpen"
      mode="create"
      :used-labels="createUsedLabels"
      :busy="createBusy"
      :error="createError"
      @submit="submitCreate"
      @clear-error="createError = ''"
    />

    <TokenFormModal
      v-if="rotateToken"
      v-model:open="rotateOpen"
      mode="rotate"
      :initial-label="rotateToken.label"
      :object-label="rotateToken.label"
      :used-labels="rotateUsedLabels"
      :busy="rotateBusy"
      :error="rotateError"
      @submit="submitRotate"
      @clear-error="rotateError = ''"
    />

    <ConfirmDialog
      v-model:open="deleteOpen"
      title="Delete token"
      :message="deleteMessage"
      confirm-label="Delete"
      :busy="deleteBusy"
      :error="deleteError"
      @confirm="confirmDelete"
    />

    <TokenSecretModal
      v-model:open="secretOpen"
      :title="secretTitle"
      :label="secretLabel"
      :token="secret?.token ?? ''"
      @after:leave="secret = null"
    />
  </div>
</template>
