<script setup lang="ts">
const { state, act } = usePlanner()
const { can } = useAuth()
const editing = ref<Record<string, string>>({})
const HIDDEN = ['kind', 'msg_id', 'announce_day', 'source', 'note', 'confidence', 'vague']

function fields(fact: any) {
  return Object.entries(fact).filter(([k, v]) => !HIDDEN.includes(k) && v !== null && v !== false).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(' ')
}
function kindClass(kind: string) {
  return kind === 'suspicious' ? 'bad' : kind === 'info' ? 'gray' : 'info'
}
function startEdit(m: any) {
  editing.value[m.id] = JSON.stringify(m.facts, null, 1)
}
async function save(id: string) {
  let facts
  try {
    facts = JSON.parse(editing.value[id] || '[]')
  } catch {
    usePlanner().error.value = 'That is not valid JSON.'
    return
  }
  if (await act(`/api/messages/${id}/facts`, { facts }, 'Saved; re-planning')) delete editing.value[id]
}
</script>

<template>
  <section class="card">
    <h2>Inbox as read by the system <small>each message becomes structured facts; a planner can correct a reading</small></h2>
    <table class="table">
      <thead><tr><th>Msg</th><th>Day</th><th>From</th><th>Text</th><th>Reading</th></tr></thead>
      <tbody>
        <tr v-for="m in state?.inbox || []" :key="m.id">
          <td>{{ m.id }}</td>
          <td>{{ m.day ?? '' }}</td>
          <td class="small">{{ m.from_ }}<div class="muted">{{ m.channel }}</div></td>
          <td style="max-width: 420px">{{ m.text }}</td>
          <td>
            <div v-for="(f, i) in m.facts" :key="i">
              <span class="chip" :class="kindClass(f.kind)">{{ f.kind }}</span> <span class="small">{{ fields(f) }}</span>
              <span class="small muted"> conf {{ f.confidence }}</span>
            </div>
            <div class="small muted">{{ m.parser }}{{ m.overridden ? ' · corrected by a planner' : '' }}</div>
            <span v-if="m.injection" class="chip bad">possible injection – ignored</span>
            <span v-if="m.needs_human" class="chip warn">check</span> <span class="small">{{ m.reason }}</span>
            <div v-if="can('planner')" style="margin-top: 0.3rem">
              <button v-if="editing[m.id] === undefined" class="btn small btn-ghost" @click="startEdit(m)">Correct</button>
              <template v-else>
                <textarea v-model="editing[m.id]" rows="5" />
                <button class="btn small btn-primary" @click="save(m.id)">Save and re-plan</button>
                <button class="btn small btn-ghost" @click="delete editing[m.id]">Cancel</button>
              </template>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-if="!(state?.inbox || []).length" class="muted center">No messages yet.</p>
  </section>
</template>
