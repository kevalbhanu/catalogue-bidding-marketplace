import { keepPreviousData, useQuery } from '@tanstack/react-query'

import {
  fetchCategories,
  fetchManagedProduct,
  fetchProduct,
  fetchProducts,
  fetchSellerProducts,
} from '../services/catalogue'
import type { CatalogueQuery, SellerQuery } from '../types/catalogue'

export const catalogueKeys = {
  categories: ['categories'] as const,
  products: ['products'] as const,
  product: (id: string) => ['product', id] as const,
  seller: ['seller-products'] as const,
  managed: (id: string) => ['managed-product', id] as const,
  auction: (id: string) => ['auction', id] as const,
  bids: (id: string) => ['bids', id] as const,
}

export function useCategories() {
  return useQuery({
    queryKey: catalogueKeys.categories,
    queryFn: fetchCategories,
    staleTime: 5 * 60_000,
  })
}

export function useProducts(query: CatalogueQuery) {
  return useQuery({
    queryKey: [...catalogueKeys.products, query],
    queryFn: () => fetchProducts(query),
    placeholderData: keepPreviousData,
  })
}

export function useProduct(id: string | undefined) {
  return useQuery({
    queryKey: catalogueKeys.product(id ?? ''),
    queryFn: () => fetchProduct(id as string),
    enabled: Boolean(id),
    retry: false,
  })
}

export function useSellerProducts(query: SellerQuery) {
  return useQuery({
    queryKey: [...catalogueKeys.seller, query],
    queryFn: () => fetchSellerProducts(query),
    placeholderData: keepPreviousData,
  })
}

export function useManagedProduct(id: string | undefined) {
  return useQuery({
    queryKey: catalogueKeys.managed(id ?? ''),
    queryFn: () => fetchManagedProduct(id as string),
    enabled: Boolean(id),
    retry: false,
  })
}
