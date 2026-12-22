import type { CsrfResponse, User } from '../types/auth'
import { api } from './api'

export async function fetchCurrentUser(): Promise<User> {
  const { data } = await api.get<User>('/auth/me')
  return data
}

/**
 * Returns the CSRF token. Send it as the `X-CSRF-Token` header on every
 * state-changing authenticated request (see docs/architecture.md).
 */
export async function fetchCsrfToken(): Promise<string> {
  const { data } = await api.get<CsrfResponse>('/auth/csrf')
  return data.csrf_token
}
