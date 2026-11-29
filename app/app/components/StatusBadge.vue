<script setup lang="ts">
import type { AccountStatus } from '~/utils/schemas'

const props = defineProps<{ status: AccountStatus }>()

const kinds = {
  Connected: 'ok',
  'Needs sign-in': 'warn',
  Error: 'badt'
} as const
</script>

<template>
  <span class="tag" :class="kinds[props.status]"><i class="dot" aria-hidden="true" />{{ props.status }}</span>
</template>
