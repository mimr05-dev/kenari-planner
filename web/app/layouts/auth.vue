<template>
  <div class="auth-page">
    <div class="card auth-card">
      <div class="brand big"><span class="logo">K</span><span>Kenari Planner</span></div>
      <p class="muted small">Production and material planning for Kenari Electronics</p>
      <slot />
    </div>
  </div>
</template>

<style scoped>
.auth-page { min-height: 100vh; display: grid; place-items: center; padding: 1rem; }
.auth-card { width: 100%; max-width: 380px; }
.big { font-size: 1.2rem; margin-bottom: 0.4rem; }
</style>
