<script setup lang="ts">
const { state, view } = usePlanner()
const source = computed(() => {
  const meta = state.value?.briefing_meta || {}
  if (meta.source === 'ai') return `Written by ${meta.model}, checked against the plan data`
  if (meta.rejected) return `AI text rejected (not grounded: ${(meta.ungrounded || []).join(', ')}); template shown`
  if (state.value?.llm?.available && !meta.reason) return 'Template text; the AI summary appears here in a few seconds'
  return 'Template text (AI off or unavailable)'
})
</script>

<template>
  <div class="grid-2">
    <section class="card">
      <h2>What changed and why <small>trigger: {{ state?.last_trigger }}</small></h2>
      <div class="card brief-box">
        <pre class="brief">{{ state?.briefing || 'Loading…' }}</pre>
        <div class="small muted">{{ source }}</div>
      </div>
      <ChangeCards :cards="state?.cards || []" />
      <h2 style="margin-top: 1rem">Before → after <small>this re-plan compared with the previous one</small></h2>
      <BeforeAfter :diff="state?.diff" />
    </section>
    <section class="card">
      <h2>Needs your decision <small>approve before the plan is sent</small></h2>
      <Approvals :items="state?.approvals || []" />
      <h2 style="margin-top: 1rem">Plan headline</h2>
      <ul class="headline"><li v-for="(h, i) in view.headline || []" :key="i">{{ h }}</li></ul>
      <p class="small muted">{{ (view.validation || []).length ? 'Plan check: ' + view.validation.join('; ') : `Plan check passed · rule chosen: ${view.variant || ''}` }}</p>
    </section>
  </div>
</template>

<style scoped>
.brief-box { margin-bottom: 0.8rem; box-shadow: none; padding: 0.7rem 0.9rem; }
.headline { margin: 0 0 0.6rem; padding-left: 1.1rem; }
</style>
