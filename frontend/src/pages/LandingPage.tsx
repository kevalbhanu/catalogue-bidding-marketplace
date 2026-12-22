import { Hammer } from 'lucide-react'
import { Link } from 'react-router-dom'

import { ApiStatusBadge } from '../components/ApiStatusBadge'

export function LandingPage() {
  return (
    <section className="hero">
      <Hammer size={40} aria-hidden />
      <h1>Catalogue Bidding Marketplace</h1>
      <p>
        Browse a product catalogue of fixed-price and auction listings.
      </p>
      <div className="status-row">
        <span className="badge badge-dev">In development</span>
        <ApiStatusBadge />
      </div>
      <p>
        <Link to="/products" className="btn btn-primary">
          Browse the catalogue
        </Link>
      </p>
    </section>
  )
}