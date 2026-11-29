<script setup lang="ts">
import type { ProviderUsage } from '~/utils/schemas'

const props = defineProps<{ usage: ProviderUsage }>()
const windows = computed(() => ([['short', '5h'], ['weekly', 'Weekly']] as const)
  .filter(([key]) => props.usage[key].remaining_percent !== null || props.usage[key].resets_at !== null))
const dateTime = new Intl.DateTimeFormat('en-US', {
  month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit',
  timeZone: 'UTC', timeZoneName: 'short', hourCycle: 'h23'
})
</script>

<template>
  <section v-if="windows.length" class="card usage-card" aria-labelledby="usage-title">
    <div class="fhead">
      <h2 id="usage-title">Subscription usage</h2>
      <p class="usage-note">Observed: <time v-if="usage.observed_at" :datetime="usage.observed_at">{{ dateTime.format(new Date(usage.observed_at)) }}</time><span v-else>Unavailable</span></p>
    </div>
    <div class="usage-windows">
      <div v-for="[key, label] in windows" :key="key" class="usage-window">
        <div class="usage-summary">
          <h3>{{ label }}</h3>
          <strong>{{ usage[key].remaining_percent === null ? 'Unavailable' : `${usage[key].remaining_percent}% remaining` }}</strong>
        </div>
        <div v-if="usage[key].remaining_percent !== null" class="usage-meter" aria-hidden="true"><i :style="{ width: `${usage[key].remaining_percent}%` }" /></div>
        <p class="usage-note">Resets: <time v-if="usage[key].resets_at" :datetime="usage[key].resets_at">{{ dateTime.format(new Date(usage[key].resets_at)) }}</time><span v-else>Unavailable</span></p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.usage-card { margin-top: 12px; }
.usage-windows { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(220px, 100%), 1fr)); gap: 12px; margin-top: 12px; }
.usage-window { display: grid; align-content: start; gap: 8px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 14px; background: var(--sunk); }
.usage-summary { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 4px 12px; font-size: 13px; }
.usage-summary strong { font-weight: 600; }
.usage-note { color: var(--t2); font-size: 12px; }
.usage-meter { overflow: hidden; height: 4px; border-radius: 2px; background: var(--chip2); }
.usage-meter i { display: block; height: 100%; border-radius: inherit; background: var(--green); }
@media (max-width: 720px) {
  .usage-windows { grid-template-columns: minmax(0, 1fr); }
}
</style>
