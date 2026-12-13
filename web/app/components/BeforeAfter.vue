<script setup lang="ts">
const props = defineProps<{ diff: any }>()
const rows = computed(() => {
  const d = props.diff
  if (!d) return []
  return [
    ...d.runs.map((r: any) => [`${r.order} at ${r.station}`, r.before, r.after]),
    ...d.overtime.map((o: any) => [`Overtime ${o.station} (min)`, o.before, o.after]),
    ...d.purchases.map((p: any) => [`Buy ${p.material} from ${p.supplier}${p.expedite ? ' (expedite)' : ''}`, p.before, p.after]),
  ].slice(0, 25)
})
</script>

<template>
  <div>
    <p v-if="!diff" class="muted">First plan of the day; nothing to compare yet.</p>
    <template v-else>
      <p v-if="diff.predicted_cost">Predicted cost: <b>{{ rm(diff.predicted_cost.before) }}</b> → <b>{{ rm(diff.predicted_cost.after) }}</b></p>
      <table v-if="diff.orders?.length" class="table">
        <thead><tr><th>Order</th><th>Due</th><th>Finish before</th><th>Finish after</th></tr></thead>
        <tbody>
          <tr v-for="o in diff.orders" :key="o.id">
            <td>{{ o.id }}</td><td>{{ o.due }}</td><td>{{ o.before ?? 'not by end' }}</td>
            <td :class="(o.after ?? 99) > (o.before ?? 99) ? 'down' : 'up'">{{ o.after ?? 'not by end' }}</td>
          </tr>
        </tbody>
      </table>
      <table v-if="rows.length" class="table">
        <thead><tr><th>Line</th><th class="num">Before</th><th class="num">After</th></tr></thead>
        <tbody><tr v-for="(r, i) in rows" :key="i"><td>{{ r[0] }}</td><td class="num">{{ r[1] }}</td><td class="num">{{ r[2] }}</td></tr></tbody>
      </table>
      <p v-else class="muted">Tomorrow's runs and purchases did not change.</p>
    </template>
  </div>
</template>
