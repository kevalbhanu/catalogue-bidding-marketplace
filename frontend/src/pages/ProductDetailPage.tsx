import { ArrowLeft, Clock, Gavel, PackageX } from 'lucide-react'
import { isAxiosError } from 'axios'
import { Link, useParams } from 'react-router-dom'

import { ImageGallery } from '../components/ImageGallery'
import { useProduct } from '../hooks/useCatalogue'
import { errorMessage, formatDateTime, formatMoney, timeLeft } from '../utils/format'

export function ProductDetailPage() {
  const { productId } = useParams()
  const { data: product, isPending, isError, error } = useProduct(productId)

  if (isPending) return <p role="status">Loading product…</p>
  if (isError) {
    const unavailable =
      isAxiosError(error) &&
      (error.response?.status === 404 || error.response?.status === 422)
    return (
      <section className="notice notice-error" role="alert">
        <PackageX size={40} aria-hidden />
        <h1>{unavailable ? 'Product unavailable' : 'Something went wrong'}</h1>
        <p>
          {unavailable
            ? 'This product does not exist or is no longer for sale.'
            : errorMessage(error)}
        </p>
        <Link to="/products" className="btn">
          Back to catalogue
        </Link>
      </section>
    )
  }

  const auction = product.listing_type === 'AUCTION'
  const specs = Object.entries(product.specifications ?? {})

  return (
    <section className="page">
      <Link to="/products" className="back-link">
        <ArrowLeft size={16} aria-hidden /> Back to catalogue
      </Link>
      <div className="detail">
        <ImageGallery images={product.images} title={product.title} />
        <div className="detail-info">
          <Link to={`/products?category=${product.category.slug}`} className="muted">
            {product.category.name}
          </Link>
          <h1>{product.title}</h1>
          <p>
            <span className={auction ? 'badge badge-auction' : 'badge'}>
              {auction && <Gavel size={14} aria-hidden />}
              {auction ? 'Auction' : 'Fixed price'}
            </span>{' '}
            <span className="badge badge-ok">Available</span>
          </p>
          <p className="price price-large">
            {auction ? (
              <>
                <small>Starting price </small>
                {formatMoney(product.starting_price)}
              </>
            ) : (
              formatMoney(product.price)
            )}
          </p>
          {auction && product.buy_now_price && (
            <p className="muted">Buy now price: {formatMoney(product.buy_now_price)}</p>
          )}
          {auction && (
            <dl className="facts">
              <dt>
                <Clock size={14} aria-hidden /> Auction ends
              </dt>
              <dd>
                {formatDateTime(product.auction_end_at)}
                {product.auction_end_at && ` (${timeLeft(product.auction_end_at)})`}
              </dd>
              <dt>Auction starts</dt>
              <dd>{formatDateTime(product.auction_start_at)}</dd>
            </dl>
          )}
          <dl className="facts">
            <dt>In stock</dt>
            <dd>{product.stock}</dd>
            <dt>Seller</dt>
            <dd>{product.seller_name}</dd>
          </dl>
          <h2>Description</h2>
          <p className="description">{product.description}</p>
          {specs.length > 0 && (
            <>
              <h2>Specifications</h2>
              <table className="specs">
                <tbody>
                  {specs.map(([key, value]) => (
                    <tr key={key}>
                      <th scope="row">{key}</th>
                      <td>{String(value)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </div>
      </div>
    </section>
  )
}
