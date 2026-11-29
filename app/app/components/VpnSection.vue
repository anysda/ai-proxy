<script setup lang="ts">
import type { VpnKey, VpnKeyConfig } from '~/utils/schemas'
import { ApiError, errorMessage } from '~/utils/api'
import { formatDate } from '~/utils/format'
import { okSchema, vpnAtLimit, vpnKeyConfigSchema } from '~/utils/schemas'

const api = useApi()
const vpnData = useVpnData()

const loaded = computed(() => vpnData.data.value !== null)
const loadError = ref('')
const endpoint = computed(() => vpnData.data.value?.endpoint ?? '')
const keys = computed(() => vpnData.data.value?.keys ?? [])
const actionError = ref('')

const atLimit = computed(() => vpnAtLimit(keys.value.length))

async function load(fetchData: () => Promise<unknown> = vpnData.load) {
  loadError.value = ''
  try {
    await fetchData()
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return
    loadError.value = errorMessage(error)
  }
}

onMounted(load)

const createOpen = ref(false)
const createBusy = ref(false)
const createError = ref('')

function openCreate() {
  if (atLimit.value) return
  createError.value = ''
  createOpen.value = true
}

const qrOpen = ref(false)
const qrTitle = ref('')
const qrKey = ref<VpnKey | null>(null)
const qrConfig = ref('')

function showQr(title: string, value: VpnKeyConfig) {
  qrTitle.value = title
  qrKey.value = value.key
  qrConfig.value = value.config
  qrOpen.value = true
}

async function openQr(key: VpnKey) {
  actionError.value = ''
  try {
    showQr('Key configuration', await api.get(`/api/vpn/keys/${key.id}`, vpnKeyConfigSchema))
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return
    actionError.value = errorMessage(error)
  }
}

async function submitCreate(label: string) {
  if (createBusy.value || atLimit.value) return
  createError.value = ''
  createBusy.value = true
  try {
    const value = await api.post('/api/vpn/keys', { label }, vpnKeyConfigSchema)
    createOpen.value = false
    showQr('Key created', value)
    await load(vpnData.refresh)
  } catch (error) {
    createError.value = errorMessage(error)
  } finally {
    createBusy.value = false
  }
}

const deleteKey = ref<VpnKey | null>(null)
const deleteBusy = ref(false)
const deleteError = ref('')
const deleteOpen = computed({
  get: () => deleteKey.value !== null,
  set: (value: boolean) => {
    if (!value) deleteKey.value = null
  }
})

function openDelete(key: VpnKey) {
  deleteError.value = ''
  deleteKey.value = key
}

async function confirmDelete() {
  const key = deleteKey.value
  if (!key || deleteBusy.value) return
  deleteError.value = ''
  deleteBusy.value = true
  try {
    await api.del(`/api/vpn/keys/${key.id}`, okSchema)
    deleteKey.value = null
    await load(vpnData.refresh)
  } catch (error) {
    deleteError.value = errorMessage(error)
  } finally {
    deleteBusy.value = false
  }
}

const deleteMessage = computed(
  () => `Delete the key "${deleteKey.value?.label ?? ''}"? The QR code stops working.`
)
</script>

<template>
  <div class="provider-page">
    <div class="head">
      <div>
        <h1>VPN</h1>
      </div>
    </div>
    <p v-if="loadError" role="alert" class="al red">{{ loadError }}</p>
    <template v-if="loaded">
      <section class="card endpoint-card">
        <div class="fhead">
          <h2>Endpoint</h2>
          <span class="tag">VLESS Reality</span>
        </div>
        <div class="endpoint-value">
          <code :title="endpoint">{{ endpoint }}</code>
        </div>
      </section>

      <p v-if="actionError" role="alert" class="al red">{{ actionError }}</p>

      <section class="card tokens-card">
        <div class="fhead">
          <h2>Keys</h2>
          <UButton v-if="!atLimit" class="pill w" icon="i-lucide-plus" label="Create key" @click="openCreate" />
        </div>
        <p v-if="atLimit" class="vpn-hint">All 10 keys are in use. Delete a key to create another one.</p>
        <div class="tokens-scroll">
          <table class="tokens-table vpn-keys-table">
            <thead>
              <tr>
                <th>Label</th>
                <th>Created</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="key in keys" :key="key.id">
                <td>{{ key.label }}</td>
                <td data-label="Created">{{ formatDate(key.created_at) }}</td>
                <td>
                  <div class="table-actions">
                    <UButton class="pill table-action" label="Show QR" @click="openQr(key)" />
                    <UButton class="pill red table-action" label="Delete" @click="openDelete(key)" />
                  </div>
                </td>
              </tr>
              <tr v-if="keys.length === 0">
                <td colspan="3" class="token-empty">No keys</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <VpnKeyFormModal
      v-model:open="createOpen"
      :busy="createBusy"
      :error="createError"
      @submit="submitCreate"
      @clear-error="createError = ''"
    />
    <VpnQrModal
      v-model:open="qrOpen"
      :title="qrTitle"
      :label="qrKey?.label ?? ''"
      :endpoint="endpoint"
      :config="qrConfig"
    />
    <ConfirmDialog
      v-model:open="deleteOpen"
      title="Delete key"
      :message="deleteMessage"
      confirm-label="Delete"
      :busy="deleteBusy"
      :error="deleteError"
      @confirm="confirmDelete"
    />
  </div>
</template>
