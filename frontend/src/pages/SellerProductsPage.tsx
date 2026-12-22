import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Archive, ExternalLink, Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'

import { Pagination } from '../components/Pagination'
import { catalogueKeys, useSellerProducts } from '../hooks/useCatalogue'
import { archiveProduct } from '../services/catalogue'
import type { ManageListItem, ProductStatus } from '../types/catalogue'
import { errorMessage, formatDate, formatMoney } from '../utils/format'

const STATUSES: ProductStatus[] = ['DRAFT', 'ACTIVE', 'ARCHIVED']

function priceOf(product: ManageListItem): string {
  return product.listing_type === 'AUCTION'
    ? `${formatMoney(product.starting_price, product.currency)} start`
    : formatMoney(product.price, product.currency)
}

export function SellerProductsPage() {
  const queryClient = useQueryClient()
  const [status, setStatus] = useState<ProductStatus | ''>('')
  const [page, setPage] = useState(1)
  const { data, isPending, isError, error } = useSellerProducts({
    status: status || undefined,
    page,
    page_size: 10,
  })
  const archive = useMutation({
    mutationFn: archiveProduct,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: catalogueKeys.seller })
      void queryClient.invalidateQueries({ queryKey: catalogueKeys.products })
    },
  })

  function confirmArchive(product: ManageListItem) {
    if (window.confirm(`Archive "${product.title}"? It will leave the public catalogue.`)) {
      archive.mutate(product.id)
    }
  }

  return (
    <section className="page">
      <div className="page-header">
        <h1>My products</h1>
        <Link to="/seller/products/new" className="btn btn-primary">
          <Plus size={16} aria-hidden /> New product
        </Link>
      </div>
      <label className="field field-narrow">
        <span>Status</span>
        <select
          value={status}
          onChange={(event) => {
            setStatus(event.target.value as ProductStatus | '')
            setPage(1)
          }}
        >
          <option value="">All</option>
          {STATUSES.map((value) => (
            <option key={value} value={value}>
              {value.charAt(0) + value.slice(1).toLowerCase()}
            </option>
          ))}
        </select>
      </label>

      {archive.isError && (
        <p className="field-error" role="alert">
          {errorMessage(archive.error)}
        </p>
      )}
      {isPending && <p role="status">Loading your products…</p>}
      {isError && (
        <p className="field-error" role="alert">
          {errorMessage(error)}
        </p>
      )}
      {data && data.items.length === 0 && (
        <p className="notice" role="status">
          No products yet. Create your first listing.
        </p>
      )}
      {data && data.items.length > 0 && (
        <>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Status</th>
                  <th>Type</th>
                  <th>Price</th>
                  <th>Created</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((product) => (
                  <tr key={product.id}>
                    <td>{product.title}</td>
                    <td>
                      <span className={`badge status-${product.status.toLowerCase()}`}>
                        {product.status}
                      </span>
                    </td>
                    <td>{product.listing_type === 'AUCTION' ? 'Auction' : 'Fixed price'}</td>
                    <td>{priceOf(product)}</td>
                    <td>{formatDate(product.created_at)}</td>
                    <td className="actions">
                      <Link
                        to={`/seller/products/${product.id}/edit`}
                        className="btn"
                        aria-label={`Edit ${product.title}`}
                      >
                        <Pencil size={14} aria-hidden /> Edit
                      </Link>
                      {product.status === 'ACTIVE' && (
                        <Link
                          to={`/products/${product.id}`}
                          className="btn"
                          aria-label={`View ${product.title} publicly`}
                        >
                          <ExternalLink size={14} aria-hidden /> View
                        </Link>
                      )}
                      {product.status !== 'ARCHIVED' && (
                        <button
                          type="button"
                          className="btn btn-danger"
                          disabled={archive.isPending}
                          onClick={() => confirmArchive(product)}
                          aria-label={`Archive ${product.title}`}
                        >
                          <Archive size={14} aria-hidden /> Archive
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination page={data.page} totalPages={data.total_pages} onChange={setPage} />
        </>
      )}
    </section>
  )
}
