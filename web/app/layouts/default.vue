<script setup lang="ts">
const { user, logout, can } = useAuth()
const { state, view, error, notice, flash, busy, load, live, act } = usePlanner()
const route = useRoute()
const links = [
  { to: '/', label: 'What changed' },
  { to: '/queue', label: 'Job queue' },
  { to: '/machines', label: 'Machines' },
  { to: '/materials', label: 'Materials' },
  { to: '/inbox', label: 'Inbox' },
  { to: '/system', label: 'System' },
]
const clock = computed(() => {
  const c = state.value?.clock || {}
  return c.mode === 'auto' ? `auto · ${c.seconds_left_in_day ?? '–'} s left` : (c.mode || 'manual')
})

onMounted(() => { load(); live() })
watch(notice, (text) => { if (text) setTimeout(() => { notice.value = '' }, 3000) })
</script>

<template>
  <div class="shell">
    <header class="nav">
      <NuxtLink to="/" class="brand"><span class="logo">K</span><span>Kenari Planner</span></NuxtLink>
      <div class="kpis">
        <div><span class="k">Day</span><span class="v">{{ state?.day ?? '–' }} <small class="muted">{{ view.date }}</small></span></div>
        <div><span class="k">Clock</span><span class="v">{{ clock }}</span></div>
        <div><span class="k">Cost so far</span><span class="v">{{ rm(state?.cost_so_far) }}</span></div>
        <div><span class="k">Predicted to end</span><span class="v">{{ rm(view.predicted_cost) }}</span></div>
        <div><span class="k">Plan</span><span class="v">v{{ state?.version ?? 0 }}
          <span v-if="state?.submitted" class="chip ok">sent</span><span v-else class="chip warn">draft</span>
          <span v-if="state?.fallback" class="chip bad">baseline fallback</span></span></div>
        <div><span class="k">Re-plan time</span><span class="v">{{ state?.replan_ms != null ? (state.replan_ms / 1000).toFixed(1) + ' s' : '–' }}</span></div>
      </div>
      <div class="who">
        <template v-if="can('planner')">
          <button class="btn small" :disabled="busy" @click="act('/api/plan/replan', {}, 'Re-plan queued')">Re-plan now</button>
          <button class="btn btn-primary small" :disabled="busy || state?.submitted || (state?.pending ?? 0) > 0"
                  @click="act('/api/plan/submit', {}, 'Plan sent to the factory')">Submit plan</button>
        </template>
        <span class="name">{{ user?.username }} <span class="tag">{{ user?.role }}</span></span>
        <button class="btn btn-ghost small" @click="logout">Log out</button>
      </div>
    </header>
    <nav class="links">
      <NuxtLink v-for="link in links" :key="link.to" :to="link.to" :class="{ active: route.path === link.to }">
        {{ link.label }}<span v-if="link.to === '/' && state?.pending" class="chip warn count">{{ state.pending }}</span>
      </NuxtLink>
    </nav>
    <main class="page" :class="{ flash }">
      <p v-if="error" class="alert alert-error" role="alert">{{ error }} <button class="link" @click="error = ''">dismiss</button></p>
      <p v-if="notice" class="alert alert-ok" role="status">{{ notice }}</p>
      <slot />
    </main>
  </div>
</template>

<style scoped>
.shell { min-height: 100vh; display: flex; flex-direction: column; }
.nav {
  position: sticky; top: 0; z-index: 10;
  display: flex; align-items: center; gap: 1.2rem; flex-wrap: wrap;
  padding: 0.6rem 1.25rem;
  background: rgba(15, 16, 32, 0.92); backdrop-filter: blur(10px);
  border-bottom: 1px solid var(--line);
}
.brand { display: flex; align-items: center; gap: 0.6rem; font-weight: 800; color: var(--text); }
.brand:hover { text-decoration: none; }
.kpis { display: flex; gap: 1.2rem; flex-wrap: wrap; }
.kpis .k { display: block; font-size: 0.7rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
.kpis .v { font-weight: 700; font-size: 0.95rem; }
.who { margin-left: auto; display: flex; align-items: center; gap: 0.5rem; }
.name { font-weight: 600; font-size: 0.9rem; }
.links { display: flex; gap: 0.25rem; padding: 0.4rem 1.25rem; border-bottom: 1px solid var(--line); background: var(--bg-2); position: sticky; top: 58px; z-index: 9; flex-wrap: wrap; }
.links a { padding: 0.4rem 0.8rem; border-radius: 10px; color: var(--muted); font-weight: 600; font-size: 0.92rem; }
.links a:hover { color: var(--text); text-decoration: none; background: var(--panel); }
.links a.active { color: var(--text); background: var(--panel-2); }
.count { margin-left: 0.35rem; }
.page { width: 100%; max-width: 1400px; margin: 0 auto; padding: 1.25rem 1.25rem 4rem; flex: 1; }
.page.flash { animation: flash 1.2s; }
@keyframes flash { from { background: rgba(255, 181, 71, 0.08); } to { background: transparent; } }
.link { border: 0; background: none; color: var(--accent-2); cursor: pointer; padding: 0; font: inherit; }
</style>
