import { Clock, Gavel, ImageOff, Tag } from 'lucide-react'
import { Link } from 'react-router-dom'

import type { ProductListItem } from '../types/catalogue'
import { assetUrl, formatMoney, timeLeft } from '../utils/format'

export function ProductCard({ product }: { product: ProductListItem }) {
  const image = assetUrl(product.primary_image_url)
  const auction = product.listing_type === 'AUCTION'

  return (
    <Link to={`/products/${product.id}`} className="card">
      <div className="card-image">
        {image ? (
          <img src={image} alt={product.title} loading="lazy" />
        ) : (
          <ImageOff size={32} aria-label="No image available" />
        )}
      </div>
      <div className="card-body">
        <span className="muted">{product.category.name}</span>
        <h2 className="card-title">{product.title}</h2>
        <div className="card-meta">
          <span className={auction ? 'badge badge-auction' : 'badge'}>
            {auction ? <Gavel size={14} aria-hidden /> : <Tag size={14} aria-hidden />}
            {auction ? 'Auction' : 'Fixed price'}
          </span>
          {auction && product.auction_end_at && (
            <span className="muted inline">
              <Clock size={14} aria-hidden /> {timeLeft(product.auction_end_at)}
            </span>
          )}
        </div>
        <p className="price">
          {auction ? (
            <>
              <small>Starting at </small>
              {formatMoney(product.starting_price, product.currency)}
            </>
          ) : (
            formatMoney(product.price, product.currency)
          )}
        </p>
      </div>
    </Link>
  )
}
