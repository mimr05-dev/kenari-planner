<script setup lang="ts">
const { view } = usePlanner()
const COLORS = ['#5cb8ff', '#2ecc8f', '#ffb547', '#ff7ac6', '#b39dff', '#ff5c7a', '#4de0d0', '#ff9a4d', '#8c9bff', '#b5e85c']

function colour(product: string) {
  let h = 0
  for (const c of product) h = (h * 31 + c.charCodeAt(0)) % 997
  return COLORS[h % COLORS.length]
}
function statusClass(status: string) {
  return ({ UP: 'ok', DEGRADED: 'warn', DOWN: 'bad' } as Record<string, string>)[status] || 'gray'
}
</script>

<template>
  <section class="card">
    <h2>Machine running status <small>capacity for the next 7 days (red = lost) · today's load and run order</small></h2>
    <div class="stations">
      <div v-for="s in view.stations || []" :key="s.station" class="card station">
        <h3>{{ s.station }} <span class="chip" :class="statusClass(s.status)">{{ s.status }}</span></h3>
        <div class="small muted">{{ view.stations_names?.[s.station] }}</div>
        <div>Today {{ s.cap_today }}/{{ s.nominal }} min <span v-if="s.ot" class="chip warn">+{{ s.ot }} OT</span></div>
        <div class="small">{{ s.back_day ? 'Back about day ' + s.back_day : (s.status === 'UP' ? 'Running' : '') }}</div>
        <div class="bars">
          <div v-for="d in s.days" :key="d.day" class="day" :title="`day ${d.day}: ${d.cap} min (${d.lost} lost)`">
            <i class="lost" :style="{ height: Math.round(100 * Math.min(d.lost, s.nominal) / s.nominal) + '%' }" />
            <i :style="{ height: Math.round(100 * Math.min(d.cap, s.nominal) / s.nominal) + '%' }" />
          </div>
        </div>
        <div class="meter"><i :style="{ width: Math.min(100, s.load_pct) + '%' }" /></div>
        <div class="small muted">load {{ s.load_pct }}% · last product {{ s.last_product || '–' }}</div>
        <div class="gantt">
          <span v-for="(r, i) in s.runs" :key="i" :style="{ width: (100 * r.minutes / Math.max(1, s.cap_today + s.ot)) + '%', background: colour(r.product) }"
                :title="`${r.order} ${r.product} ${r.qty} pcs, ${r.minutes} min${r.setup ? ' incl. setup ' + r.setup : ''}`" />
        </div>
        <div class="small">{{ s.runs.map((r: any) => `${r.order} ${r.qty}`).join(', ') || 'idle' }}</div>
        <div v-for="m in s.messages" :key="m.msg" class="small" style="color: var(--bad)">{{ m.text }}</div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.stations { display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.8rem; }
.station { box-shadow: none; padding: 0.8rem; }
.station h3 { display: flex; justify-content: space-between; font-size: 1rem; }
@media (max-width: 900px) { .stations { grid-template-columns: 1fr; } }
</style>
