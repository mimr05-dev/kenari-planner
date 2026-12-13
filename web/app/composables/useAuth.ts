export interface User {
  id: number
  username: string
  role: 'viewer' | 'planner' | 'admin'
}

const RANK = { viewer: 0, planner: 1, admin: 2 }

export function useAuth() {
  const user = useState<User | null>('user', () => null)
  const loaded = useState<boolean>('auth-loaded', () => false)

  async function refresh() {
    try {
      user.value = await api<User>('/api/auth/me')
    } catch {
      user.value = null
    }
    loaded.value = true
  }

  async function login(username: string, password: string) {
    user.value = await api<User>('/api/auth/login', { method: 'POST', body: { username, password } })
  }

  async function logout() {
    await api('/api/auth/logout', { method: 'POST' }).catch(() => null)
    user.value = null
    await navigateTo('/login')
  }

  function can(role: User['role']) {
    return !!user.value && RANK[user.value.role] >= RANK[role]
  }

  return { user, loaded, refresh, login, logout, can }
}
