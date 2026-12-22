import { useMutation } from '@tanstack/react-query'
import { Hammer } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link, NavLink, useNavigate } from 'react-router-dom'

import { useAuth } from '../hooks/useAuth'

export function MainLayout({ children }: { children: ReactNode }) {
  const { user, signOut } = useAuth()
  const navigate = useNavigate()
  const logout = useMutation({
    mutationFn: signOut,
    onSuccess: () => navigate('/'),
  })
  const isSeller = user?.roles.includes('SELLER') ?? false

  return (
    <div className="layout">
      <header className="layout-header">
        <Link to="/" className="brand">
          <Hammer size={20} aria-hidden /> Catalogue Bidding Marketplace
        </Link>
        <nav className="nav" aria-label="Main">
          <NavLink to="/products">Catalogue</NavLink>
          {isSeller && <NavLink to="/seller/products">My products</NavLink>}
          {user ? (
            <>
              <span className="muted">{user.full_name}</span>
              <button
                type="button"
                className="btn"
                disabled={logout.isPending}
                onClick={() => logout.mutate()}
              >
                Sign out
              </button>
            </>
          ) : (
            <>
              <NavLink to="/login">Sign in</NavLink>
              <NavLink to="/register">Register</NavLink>
            </>
          )}
        </nav>
      </header>
      <main className="layout-main">{children}</main>
      <footer className="layout-footer">Catalogue Bidding Marketplace</footer>
    </div>
  )
}
