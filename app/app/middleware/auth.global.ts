export default defineNuxtRouteMiddleware(async (to) => {
  const session = useSession()
  const authenticated = await ensureSessionLoaded()
  session.value = authenticated

  if (!authenticated) {
    if (to.path !== '/panel/login') return navigateTo('/panel/login')
    return
  }
  if (to.path === '/panel/login' || to.path === '/login') return navigateTo('/panel/vpn')
  if (to.path === '/') return navigateTo('/panel/vpn')
})
