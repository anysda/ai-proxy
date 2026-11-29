<script setup lang="ts">
import type { TokenRecord } from '~/utils/schemas'
import { TOKEN_LIMIT } from '~/utils/schemas'
import { formatDate } from '~/utils/format'

const props = defineProps<{ tokens: TokenRecord[] }>()
const emit = defineEmits<{
  create: []
  rotate: [token: TokenRecord]
  delete: [token: TokenRecord]
}>()

const limitReached = computed(() => props.tokens.length >= TOKEN_LIMIT)
</script>

<template>
  <section class="card tokens-card">
    <div class="fhead">
      <h2>Tokens</h2>
      <UButton
        class="pill w"
        icon="i-lucide-plus"
        :disabled="limitReached"
        :label="limitReached ? 'Limit reached (10)' : 'New token'"
        @click="emit('create')"
      />
    </div>
    <div class="tokens-scroll">
      <table class="tokens-table">
        <thead>
          <tr>
            <th>Label</th>
            <th>Prefix</th>
            <th>Created</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="token in props.tokens" :key="token.id">
            <td class="whitespace-pre-wrap">{{ token.label }}</td>
            <td class="token-prefix" data-label="Prefix">{{ token.prefix }}</td>
            <td data-label="Created">{{ formatDate(token.created_at) }}</td>
            <td>
              <div class="table-actions">
                <UButton class="pill table-action" label="Rotate" @click="emit('rotate', token)" />
                <UButton class="pill red table-action" label="Delete" @click="emit('delete', token)" />
              </div>
            </td>
          </tr>
          <tr v-if="props.tokens.length === 0">
            <td colspan="4" class="token-empty">No tokens</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
