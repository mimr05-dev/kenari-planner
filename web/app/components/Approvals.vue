<script setup lang="ts">
const props = defineProps<{ items: any[] }>()
const { can } = useAuth()
const { act, busy } = usePlanner()
const sorted = computed(() => [...props.items].sort((a, b) => Number(b.blocking) - Number(a.blocking) || Number(!!a.decision) - Number(!!b.decision)))

function decide(key: string, decision: string) {
  act('/api/plan/approve', { key, decision }, decision === 'approve' ? 'Approved' : 'Rejected')
}
</script>

<template>
  <div>
    <button v-if="can('planner') && items.some(a => !a.decision)" class="btn small" :disabled="busy" @click="act('/api/plan/approve-all', {}, 'All approved')">Approve all</button>
    <div class="list">
      <div v-for="a in sorted" :key="a.key" class="change">
        <div class="t">
          <span class="chip" :class="a.blocking ? 'warn' : 'info'">{{ a.kind }}{{ a.blocking ? '' : ' · info' }}</span>
          {{ a.item }} <span v-if="a.cost" class="muted">· {{ rm(a.cost) }}</span>
        </div>
        <div class="e">{{ a.why }}</div>
        <div style="margin-top: 0.4rem">
          <span v-if="a.decision" class="chip" :class="a.decision === 'approve' ? 'ok' : 'bad'">{{ a.blocking ? a.decision + 'd' : 'acknowledged' }} by {{ a.by }}</span>
          <template v-else-if="can('planner')">
            <button class="btn btn-success small" :disabled="busy" @click="decide(a.key, 'approve')">{{ a.blocking ? 'Approve' : 'Acknowledge' }}</button>
            <button v-if="a.blocking" class="btn btn-danger small" :disabled="busy" @click="decide(a.key, 'reject')">Reject</button>
          </template>
        </div>
      </div>
      <p v-if="!items.length" class="muted">Nothing needs approval.</p>
    </div>
  </div>
</template>

<style scoped>
.list { margin-top: 0.6rem; max-height: 560px; overflow: auto; }
</style>
