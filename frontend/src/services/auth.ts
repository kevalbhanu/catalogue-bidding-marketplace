import type { CsrfResponse, User } from '../types/auth'
import { api } from './api'

export async function fetchCurrentUser(): Promise<User> {
  const { data } = await api.get<User>('/auth/me')
  return data
}

/**
 * Re-issues the signed CSRF token for the current session. The interceptor in
 * `api.ts` already sends it automatically on state-changing requests.
 */
export async function fetchCsrfToken(): Promise<string> {
  const { data } = await api.get<CsrfResponse>('/auth/csrf')
  return data.csrf_token
}

export async function login(email: string, password: string): Promise<User> {
  const { data } = await api.post<{ user: User }>('/auth/login', {
    email,
    password,
  })
  return data.user
}

export async function register(
  fullName: string,
  email: string,
  password: string,
): Promise<void> {
  await api.post('/auth/register', {
    full_name: fullName,
    email,
    password,
  })
}

export async function logout(): Promise<void> {
  await api.post('/auth/logout')
}
