import type { ReactNode } from 'react'

export function MainLayout({ children }: { children: ReactNode }) {
  return (
    <div className="layout">
      <header className="layout-header">Catalogue Bidding Marketplace</header>
      <main className="layout-main">{children}</main>
      <footer className="layout-footer">Phase 1 · Project foundation</footer>
    </div>
  )
}