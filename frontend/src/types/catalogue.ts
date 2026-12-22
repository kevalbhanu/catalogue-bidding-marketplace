export type ListingType = 'FIXED_PRICE' | 'AUCTION'
export type ProductStatus = 'DRAFT' | 'ACTIVE' | 'ARCHIVED'
export type SortBy =
  | 'newest'
  | 'oldest'
  | 'price_low_to_high'
  | 'price_high_to_low'
  | 'ending_soon'

export interface CategoryRef {
  id: string
  name: string
  slug: string
}

export interface Category extends CategoryRef {
  description: string | null
}

export interface ProductImage {
  id: string
  image_url: string
  display_order: number
  is_primary: boolean
}

// Money values arrive as decimal strings ("99.50") to avoid float rounding.
export interface ProductListItem {
  id: string
  title: string
  slug: string
  category: CategoryRef
  listing_type: ListingType
  price: string | null
  starting_price: string | null
  buy_now_price: string | null
  currency: string
  stock: number
  auction_end_at: string | null
  created_at: string
  primary_image_url: string | null
}

export interface ManageListItem extends ProductListItem {
  status: ProductStatus
}

export interface ProductDetail
  extends Omit<ProductListItem, 'primary_image_url'> {
  description: string
  specifications: Record<string, string | number | boolean> | null
  seller_name: string
  has_reserve_price: boolean
  auction_start_at: string | null
  images: ProductImage[]
  updated_at: string
}

export interface ManagedProduct extends ProductDetail {
  status: ProductStatus
  seller_id: string
  reserve_price: string | null
}

export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

export interface CatalogueQuery {
  search?: string
  category?: string
  listing_type?: ListingType
  min_price?: string
  max_price?: string
  sort_by?: SortBy
  page?: number
  page_size?: number
}

export interface SellerQuery {
  status?: ProductStatus
  page?: number
  page_size?: number
}

/** Body for creating a product and (all fields present) for full edits. */
export interface ProductInput {
  title: string
  description: string
  category_id: string
  specifications: Record<string, string> | null
  listing_type: ListingType
  price: string | null
  starting_price: string | null
  reserve_price: string | null
  buy_now_price: string | null
  stock?: number // omitted on edits when unchanged
  expected_stock?: number // required with `stock` on edits: the stock the seller saw
  auction_start_at: string | null
  auction_end_at: string | null
}

export type ProductPatch = Partial<ProductInput> & { status?: ProductStatus }
