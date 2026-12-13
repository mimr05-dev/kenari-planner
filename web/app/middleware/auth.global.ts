const PUBLIC = ['/login']

export default defineNuxtRouteMiddleware(async (to) => {
  const { user, loaded, refresh } = useAuth()
  if (!loaded.value) await refresh()
  const isPublic = PUBLIC.includes(to.path)
  if (!user.value && !isPublic) {
    return navigateTo({ path: '/login', query: to.path === '/' ? {} : { next: to.fullPath } })
  }
  if (user.value && isPublic) {
    return navigateTo('/')
  }
})
