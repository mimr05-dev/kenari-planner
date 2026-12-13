<script setup lang="ts">
const { view } = usePlanner()
const filter = ref<'all' | 'risk'>('all')
const orders = computed(() => (view.value.orders || []).filter((o: any) => filter.value === 'all' || o.at_risk))

function pct(o: any, s: string) {
  const p = o.progress[s]
  return Math.min(100, Math.round(100 * p.done / Math.max(1, p.qty)))
}
function runsToday(o: any) {
  return new Set((o.today || []).map((t: any) => t.station))
}
</script>

<template>
  <section class="card">
    <h2>Job order queue <small>open orders by due date · progress through each product's own stations (good units) · today's runs outlined</small></h2>
    <div style="margin-bottom: 0.6rem">
      <button class="btn small" :class="{ 'btn-primary': filter === 'all' }" @click="filter = 'all'">All orders</button>
      <button class="btn small" :class="{ 'btn-primary': filter === 'risk' }" @click="filter = 'risk'">At risk only</button>
    </div>
    <table class="table">
      <thead>
        <tr><th>Order</th><th>Product</th><th class="num">Qty</th><th>Due</th><th class="num">Penalty/day</th><th>Progress through stations</th><th>Today's runs</th><th>Predicted finish</th><th>Status and reason</th></tr>
      </thead>
      <tbody>
        <tr v-for="o in orders" :key="o.id" :class="{ late: o.at_risk }">
          <td><b>{{ o.id }}</b> <span v-if="o.rush" class="chip bad">RUSH</span></td>
          <td>{{ o.product }}</td>
          <td class="num">{{ o.qty }}</td>
          <td>{{ o.due }} <span class="small muted">{{ o.due_date }}</span></td>
          <td class="num">{{ o.penalty }}</td>
          <td>
            <div class="route">
              <div v-for="s in o.route" :key="s" class="st" :class="{ today: runsToday(o).has(s) }" :title="`${s}: ${o.progress[s].done}/${o.progress[s].qty}`">
                <i :style="{ width: pct(o, s) + '%' }" /><span>{{ s }} {{ pct(o, s) }}%</span>
              </div>
            </div>
          </td>
          <td class="small">{{ (o.today || []).map((t: any) => `${t.station}:${t.qty}`).join(' ') || '–' }}</td>
          <td>{{ o.predicted_done ? 'day ' + o.predicted_done : 'after day ' + view.last_day }}</td>
          <td>
            <span v-if="o.status === 'on time'" class="chip ok">on time</span>
            <span v-else class="chip bad">{{ o.late_days }} day(s) late</span>
            <span class="small"> {{ o.reason }}</span>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-if="!orders.length" class="muted center">No orders to show.</p>
  </section>
</template>
