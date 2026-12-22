import { Navigate, useLocation } from 'react-router-dom'
import type { ReactNode } from 'react'

import { useAuth } from '../hooks/useAuth'
import type { RoleName } from '../types/auth'

/**
 * UX guard only: the backend re-checks every request (401 anonymous, 403 wrong role).
 */
export function RequireRole({
  roles,
  children,
}: {
  roles: RoleName[]
  children: ReactNode
}) {
  const { user, isLoading } = useAuth()
  const location = useLocation()

  if (isLoading) return <p role="status">Loading…</p>
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  if (!user.roles.some((role) => roles.includes(role))) {
    return (
      <section className="notice notice-error" role="alert">
        <h1>No access</h1>
        <p>Your account does not have permission to view this page.</p>
      </section>
    )
  }
  return children
}
