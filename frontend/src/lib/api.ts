// Thin REST client. Auth tokens live in httpOnly cookies, so JS never sees them.
// On a 401 the client tries one silent refresh, then gives up.

export class ApiError extends Error {
  status: number
  code: string
  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

async function raw(method: string, path: string, body?: unknown): Promise<Response> {
  const init: RequestInit = { method, credentials: 'include' }
  if (body instanceof FormData) {
    init.body = body
  } else if (body !== undefined) {
    init.headers = { 'Content-Type': 'application/json' }
    init.body = JSON.stringify(body)
  }
  try {
    return await fetch(`/api${path}`, init)
  } catch {
    throw new ApiError(0, 'network', "Can't reach Probe right now. Check your connection and try again.")
  }
}

export async function api<T>(method: string, path: string, body?: unknown): Promise<T> {
  let res = await raw(method, path, body)
  if (res.status === 401 && !path.startsWith('/auth/')) {
    const refreshed = await raw('POST', '/auth/refresh')
    if (refreshed.ok) res = await raw(method, path, body)
  }
  if (res.status === 204) return undefined as T
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const err = data?.error ?? {}
    const fallback = res.status >= 500
      ? 'Something went wrong on our side. Please try again in a moment.'
      : res.statusText || 'Request failed'
    throw new ApiError(res.status, err.code ?? 'error', err.message ?? fallback)
  }
  return data as T
}
