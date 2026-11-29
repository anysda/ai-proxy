<script setup lang="ts">
import type { Account } from '~/utils/schemas'

const props = defineProps<{ account: Account | null }>()
const emit = defineEmits<{ connect: [] }>()
</script>

<template>
  <section class="card provider-card">
    <div class="fhead">
      <h2>Account</h2>
      <UButton
        v-if="!props.account || props.account.status !== 'Connected'"
        class="pill w"
        label="Sign in"
        @click="emit('connect')"
      />
    </div>
    <div class="account-details">
      <div class="who">
        <span class="av" aria-hidden="true"><UIcon name="i-lucide-user-round" class="size-4" /></span>
        <div class="min-w-0">
          <template v-if="props.account">
            <p class="account-name">{{ props.account.email ?? 'No email' }}</p>
            <p v-if="props.account.plan" class="account-plan">{{ props.account.plan }}</p>
          </template>
          <p v-else class="account-name">No account connected</p>
        </div>
      </div>
      <StatusBadge :status="props.account?.status ?? 'Needs sign-in'" />
    </div>
    <p v-if="props.account?.status_message" class="al red">
      {{ props.account.status_message }}
    </p>
  </section>
</template>
