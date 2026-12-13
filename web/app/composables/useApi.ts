type Options = {
  method?: 'GET' | 'POST'
  body?: Record<string, unknown>
  query?: Record<string, string>
}

export function api<T>(url: string, options: Options = {}): Promise<T> {
  return $fetch<T>(url, { credentials: 'include', ...options })
}

export function statusOf(error: unknown): number | undefined {
  const failure = error as { statusCode?: number; status?: number }
  return failure?.statusCode ?? failure?.status
}

export function apiError(error: unknown): string {
  const failure = error as { data?: { detail?: unknown }; statusCode?: number; status?: number }
  const detail = failure?.data?.detail
  if (typeof detail === 'string') return detail
  const status = failure?.statusCode ?? failure?.status
  if (!status || status >= 502) return 'Cannot reach the planner backend. Is it still running?'
  return 'Something went wrong. Please try again.'
}
