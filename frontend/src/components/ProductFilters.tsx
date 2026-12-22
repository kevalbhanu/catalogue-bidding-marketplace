import { Search } from 'lucide-react'
import { useState, type FormEvent } from 'react'

import { useCategories } from '../hooks/useCatalogue'
import type { CatalogueQuery, ListingType, SortBy } from '../types/catalogue'

const SORT_LABELS: Record<SortBy, string> = {
  newest: 'Newest',
  oldest: 'Oldest',
  price_low_to_high: 'Price: low to high',
  price_high_to_low: 'Price: high to low',
  ending_soon: 'Ending soon (auctions)',
}

interface Props {
  query: CatalogueQuery
  onChange: (next: CatalogueQuery) => void
}

export function ProductFilters({ query, onChange }: Props) {
  const { data: categories = [] } = useCategories()
  const [search, setSearch] = useState(query.search ?? '')
  const [minPrice, setMinPrice] = useState(query.min_price ?? '')
  const [maxPrice, setMaxPrice] = useState(query.max_price ?? '')
  const priceError =
    minPrice && maxPrice && Number(minPrice) > Number(maxPrice)
      ? 'Minimum price must not exceed maximum price'
      : ''

  function submit(event: FormEvent) {
    event.preventDefault()
    if (priceError) return
    onChange({
      ...query,
      search: search.trim() || undefined,
      min_price: minPrice || undefined,
      max_price: maxPrice || undefined,
    })
  }

  return (
    <form className="filters" onSubmit={submit} role="search">
      <label className="field field-wide">
        <span>Search</span>
        <input
          type="search"
          value={search}
          maxLength={100}
          placeholder="Search title or description"
          onChange={(event) => setSearch(event.target.value)}
        />
      </label>
      <label className="field">
        <span>Category</span>
        <select
          value={query.category ?? ''}
          onChange={(event) =>
            onChange({ ...query, category: event.target.value || undefined })
          }
        >
          <option value="">All categories</option>
          {categories.map((category) => (
            <option key={category.id} value={category.slug}>
              {category.name}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>Listing type</span>
        <select
          value={query.listing_type ?? ''}
          onChange={(event) =>
            onChange({
              ...query,
              listing_type: (event.target.value as ListingType) || undefined,
            })
          }
        >
          <option value="">All types</option>
          <option value="FIXED_PRICE">Fixed price</option>
          <option value="AUCTION">Auction</option>
        </select>
      </label>
      <label className="field field-narrow">
        <span>Min price</span>
        <input
          type="number"
          min="0"
          step="0.01"
          inputMode="decimal"
          value={minPrice}
          onChange={(event) => setMinPrice(event.target.value)}
        />
      </label>
      <label className="field field-narrow">
        <span>Max price</span>
        <input
          type="number"
          min="0"
          step="0.01"
          inputMode="decimal"
          value={maxPrice}
          onChange={(event) => setMaxPrice(event.target.value)}
        />
      </label>
      <label className="field">
        <span>Sort by</span>
        <select
          value={query.sort_by ?? 'newest'}
          onChange={(event) =>
            onChange({ ...query, sort_by: event.target.value as SortBy })
          }
        >
          {Object.entries(SORT_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" className="btn btn-primary" disabled={Boolean(priceError)}>
        <Search size={16} aria-hidden /> Apply
      </button>
      {priceError && (
        <p className="field-error field-wide" role="alert">
          {priceError}
        </p>
      )}
    </form>
  )
}
