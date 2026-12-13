<script setup lang="ts">
defineProps<{ cards: any[] }>()
</script>

<template>
  <div>
    <div v-for="(card, i) in cards" :key="i" class="change" :class="card.kind">
      <div class="t">
        {{ card.title }}
        <span v-if="card.needs_human" class="chip bad">check</span>
        <span v-if="card.vague" class="chip warn">vague estimate</span>
        <span class="small muted" style="float: right">{{ card.msg }} · {{ card.source }}</span>
      </div>
      <div class="e">{{ card.effect }}</div>
    </div>
    <p v-if="!cards.length" class="muted">No new changes since the last plan.</p>
  </div>
</template>
