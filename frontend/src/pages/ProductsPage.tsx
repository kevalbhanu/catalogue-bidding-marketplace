import { SearchX } from 'lucide-react'
import { useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'

import { Pagination } from '../components/Pagination'
import { ProductCard } from '../components/ProductCard'
import { ProductFilters } from '../components/ProductFilters'
import { useProducts } from '../hooks/useCatalogue'
import type { CatalogueQuery, ListingType, SortBy } from '../types/catalogue'
import { errorMessage } from '../utils/format'

const PAGE_SIZE = 12
const SORTS: SortBy[] = [
  'newest',
  'oldest',
  'price_low_to_high',
  'price_high_to_low',
  'ending_soon',
]

function readQuery(params: URLSearchParams): CatalogueQuery {
  const sort = params.get('sort_by') as SortBy | null
  const type = params.get('listing_type') as ListingType | null
  const page = Number(params.get('page'))
  return {
    search: params.get('search') ?? undefined,
    category: params.get('category') ?? undefined,
    listing_type: type === 'AUCTION' || type === 'FIXED_PRICE' ? type : undefined,
    min_price: params.get('min_price') ?? undefined,
    max_price: params.get('max_price') ?? undefined,
    sort_by: sort && SORTS.includes(sort) ? sort : undefined,
    page: Number.isInteger(page) && page > 0 ? page : 1,
    page_size: PAGE_SIZE,
  }
}

// Filters live in the URL so results are shareable and Back/Forward work.
export function ProductsPage() {
  const [params, setParams] = useSearchParams()
  const query = useMemo(() => readQuery(params), [params])
  const { data, isPending, isError, error, isFetching, refetch } =
    useProducts(query)

  function update(next: CatalogueQuery) {
    const nextParams = new URLSearchParams()
    for (const [key, value] of Object.entries(next)) {
      if (value === undefined || value === '' || key === 'page_size') continue
      if (key === 'page' && value === 1) continue
      nextParams.set(key, String(value))
    }
    setParams(nextParams)
  }

  return (
    <section className="page">
      <h1>Catalogue</h1>
      {/* key re-initialises the form state when the URL changes (e.g. Back button) */}
      <ProductFilters
        key={params.toString()}
        query={query}
        onChange={(next) => update({ ...next, page: 1 })}
      />

      {isPending && <p role="status">Loading products…</p>}
      {isError && (
        <div className="notice notice-error" role="alert">
          <p>{errorMessage(error)}</p>
          <button type="button" className="btn" onClick={() => refetch()}>
            Try again
          </button>
        </div>
      )}
      {data && data.items.length === 0 && (
        <div className="notice" role="status">
          <SearchX size={32} aria-hidden />
          <p>No products match your filters.</p>
        </div>
      )}
      {data && data.items.length > 0 && (
        <>
          <p className="muted" aria-live="polite">
            {data.total} product{data.total === 1 ? '' : 's'}
            {isFetching ? ' · updating…' : ''}
          </p>
          <div className="grid">
            {data.items.map((product) => (
              <ProductCard key={product.id} product={product} />
            ))}
          </div>
          <Pagination
            page={data.page}
            totalPages={data.total_pages}
            onChange={(page) => update({ ...query, page })}
          />
        </>
      )}
    </section>
  )
}
