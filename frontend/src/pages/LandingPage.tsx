import { Hammer } from 'lucide-react'

import { ApiStatusBadge } from '../components/ApiStatusBadge'

export function LandingPage() {
  return (
    <section className="hero">
      <Hammer size={40} aria-hidden />
      <h1>Catalogue Bidding Marketplace</h1>
      <p>
        Browse a curated product catalogue, bid on live auctions and discover
        listings with AI-powered search.
      </p>
      <div className="status-row">
        <span className="badge badge-dev">In development · Phase 1</span>
        <ApiStatusBadge />
      </div>
    </section>
  )
}