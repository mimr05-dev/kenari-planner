<script setup lang="ts">
const { view } = usePlanner()

function sparkHeight(m: any, n: number) {
  return Math.round(22 * n / Math.max(1, ...m.need)) + 'px'
}
function projColour(m: any, p: number, i: number | string) {
  if (p < 0) return '#ff5c7a'
  if (p < (m.need[Number(i)] || 0)) return '#ffb547'
  return '#2ecc8f'
}
function supplierShort(name: string) {
  return name === 'KLTRADE' ? 'KLT' : 'PA'
}
</script>

<template>
  <section class="card">
    <h2>Material needs <small>need of known orders per day (next 10 days) · projected stock (red = short) · purchase orders with their real expected arrival</small></h2>
    <table class="table">
      <thead>
        <tr><th>Material</th><th>Used by</th><th class="num">Stock</th><th>Need of known orders</th><th>Projected stock</th><th>Short from</th><th class="num">Expected new orders</th><th>Open purchase orders (promised → expected)</th><th>Bought today</th></tr>
      </thead>
      <tbody>
        <tr v-for="m in view.materials || []" :key="m.material">
          <td><b>{{ m.material }}</b><div class="small muted">{{ m.name }}</div></td>
          <td class="small">{{ m.used_by.join(', ') }}</td>
          <td class="num">{{ m.stock }}<div v-if="m.hold_today" class="small" style="color: var(--bad)">−{{ m.hold_today }} QA hold</div></td>
          <td>
            <span class="spark"><i v-for="(n, i) in m.need" :key="i" :style="{ height: sparkHeight(m, n) }" :title="`day ${view.horizon[i]}: ${n}`" /></span>
            <span class="small muted"> {{ m.need_total }}</span>
          </td>
          <td><span class="proj"><i v-for="(p, i) in m.proj" :key="i" :style="{ background: projColour(m, p, i) }" :title="`day ${view.horizon[i]}: ${p}`" /></span></td>
          <td>
            <span v-if="m.short_day" class="chip bad">day {{ m.short_day }}</span>
            <span v-else-if="m.blocked_day" class="chip warn" :title="`production is held back by this material on day ${m.blocked_day}`">tight d{{ m.blocked_day }}</span>
            <span v-else class="chip ok">ok</span>
          </td>
          <td class="num small">{{ m.forecast || '' }}</td>
          <td class="small">
            <div v-for="p in m.pos" :key="p.po">{{ p.po }} {{ p.qty }} {{ supplierShort(p.supplier) }} d{{ p.promised }}<b v-if="p.delayed" style="color: var(--bad)"> → d{{ p.expected }}</b></div>
            <span v-if="!m.pos.length" class="muted">–</span>
          </td>
          <td class="small" :title="m.buys.map((b: any) => b.why).join(' | ')">
            <div v-for="(b, i) in m.buys" :key="i">{{ b.qty }} {{ supplierShort(b.supplier) }} → d{{ b.arrival }} <span v-if="b.expedite" class="chip bad">EXPEDITE</span></div>
            <span v-if="!m.buys.length" class="muted">–</span>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
</template>
