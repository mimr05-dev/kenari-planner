let source: EventSource | null = null
let timer: ReturnType<typeof setInterval> | null = null

export function usePlanner() {
  const state = useState<any>('planner', () => null)
  const error = useState<string>('planner-error', () => '')
  const notice = useState<string>('planner-notice', () => '')
  const flash = useState<boolean>('planner-flash', () => false)
  const busy = useState<boolean>('planner-busy', () => false)

  async function load() {
    try {
      state.value = await api<any>('/api/state')
      error.value = ''
    } catch (failure) {
      if (statusOf(failure) === 401) {
        stop()
        useAuth().user.value = null
        await navigateTo('/login')
        return
      }
      error.value = apiError(failure)
    }
  }

  function showFlash() {
    flash.value = true
    setTimeout(() => { flash.value = false }, 1300)
  }

  function live() {
    if (!source) {
      source = new EventSource('/api/stream')
      source.addEventListener('state', () => { load(); showFlash() })
      source.addEventListener('sim', () => load())
    }
    if (!timer) timer = setInterval(() => { if (state.value?.clock?.mode === 'auto') load() }, 5000)
  }

  function stop() {
    source?.close()
    source = null
    if (timer) clearInterval(timer)
    timer = null
  }

  async function act(path: string, body?: Record<string, unknown>, done = 'Done') {
    busy.value = true
    notice.value = ''
    try {
      const reply = await api<any>(path, { method: 'POST', body: body || {} })
      notice.value = done
      await load()
      return reply
    } catch (failure) {
      error.value = apiError(failure)
      return null
    } finally {
      busy.value = false
    }
  }

  const view = computed(() => state.value?.view || {})

  return { state, view, error, notice, flash, busy, load, live, stop, act }
}

export function rm(value: number | null | undefined) {
  return value == null ? '–' : 'RM ' + Math.round(value).toLocaleString()
}
