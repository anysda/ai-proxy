<script setup lang="ts">
import { renderQrSvg } from '~/utils/qr'

const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{
  title: string
  label: string
  endpoint: string
  config: string
}>()

const qr = ref<HTMLElement | null>(null)

// The markup comes from the local uqr renderer, so it is set without v-html.
watchEffect(() => {
  if (!qr.value) return
  qr.value.innerHTML = props.config ? renderQrSvg(props.config) : ''
})
</script>

<template>
  <UModal
    v-model:open="open"
    :title="props.title"
    :close="false"
    :ui="{ content: 'sm:max-w-md' }"
  >
    <template #body>
      <div class="vpn-qr-body">
        <p class="vpn-qr-name">{{ props.label }}</p>
        <p class="vpn-qr-endpoint">{{ props.endpoint }}</p>
        <div
          v-if="props.config"
          ref="qr"
          class="vpn-qr"
          role="img"
          :aria-label="`QR code for ${props.label}`"
        />
        <p class="vpn-qr-note">Scan this code with an Xray-compatible app (VLESS Reality).</p>
      </div>
    </template>
  </UModal>
</template>
