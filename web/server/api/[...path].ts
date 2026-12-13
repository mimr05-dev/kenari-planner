const ALLOWED: Array<[string, RegExp]> = [
  ['GET', /^(health|state|stream|report)$/],
  ['GET', /^auth\/me$/],
  ['POST', /^auth\/(login|logout)$/],
  ['POST', /^plan\/(replan|approve|approve-all|submit)$/],
  ['POST', /^messages\/[A-Za-z0-9_-]{1,40}\/facts$/],
  ['POST', /^practice\/(inject|clock|skip|reset)$/],
]

export default defineEventHandler(async (event) => {
  const path = getRouterParam(event, 'path') || ''
  const method = event.method === 'HEAD' ? 'GET' : event.method
  const allowed = ALLOWED.some(([verb, pattern]) => verb === method && pattern.test(path))
  if (!allowed) {
    setResponseStatus(event, 404)
    return { detail: 'This address is not part of the planner.' }
  }
  const { backendUrl } = useRuntimeConfig(event)
  const search = getRequestURL(event).search
  return proxyRequest(event, `${backendUrl}/api/${path}${search}`)
})
