import type {
  Category,
  CatalogueQuery,
  ManagedProduct,
  ManageListItem,
  Page,
  ProductDetail,
  ProductInput,
  ProductListItem,
  ProductPatch,
  SellerQuery,
} from '../types/catalogue'
import { api } from './api'

export async function fetchCategories(): Promise<Category[]> {
  const { data } = await api.get<Category[]>('/categories')
  return data
}

export async function fetchProducts(
  params: CatalogueQuery,
): Promise<Page<ProductListItem>> {
  const { data } = await api.get<Page<ProductListItem>>('/products', { params })
  return data
}

export async function fetchProduct(id: string): Promise<ProductDetail> {
  const { data } = await api.get<ProductDetail>(`/products/${id}`)
  return data
}

export async function fetchSellerProducts(
  params: SellerQuery,
): Promise<Page<ManageListItem>> {
  const { data } = await api.get<Page<ManageListItem>>('/seller/products', {
    params,
  })
  return data
}

export async function fetchManagedProduct(id: string): Promise<ManagedProduct> {
  const { data } = await api.get<ManagedProduct>(`/products/${id}/manage`)
  return data
}

export async function createProduct(
  input: ProductInput,
): Promise<ManagedProduct> {
  const { data } = await api.post<ManagedProduct>('/products', input)
  return data
}

export async function updateProduct(
  id: string,
  patch: ProductPatch,
): Promise<ManagedProduct> {
  const { data } = await api.patch<ManagedProduct>(`/products/${id}`, patch)
  return data
}

export async function archiveProduct(id: string): Promise<ManagedProduct> {
  const { data } = await api.delete<ManagedProduct>(`/products/${id}`)
  return data
}

export async function uploadImage(
  productId: string,
  file: File,
): Promise<ManagedProduct> {
  const body = new FormData()
  body.append('file', file)
  // Let the browser set the multipart boundary instead of the JSON default.
  const { data } = await api.post<ManagedProduct>(
    `/products/${productId}/images`,
    body,
    { headers: { 'Content-Type': undefined } },
  )
  return data
}

export async function setPrimaryImage(
  productId: string,
  imageId: string,
): Promise<ManagedProduct> {
  const { data } = await api.put<ManagedProduct>(
    `/products/${productId}/images/${imageId}/primary`,
  )
  return data
}

export async function reorderImages(
  productId: string,
  imageIds: string[],
): Promise<ManagedProduct> {
  const { data } = await api.put<ManagedProduct>(
    `/products/${productId}/images/order`,
    { image_ids: imageIds },
  )
  return data
}

export async function deleteImage(
  productId: string,
  imageId: string,
): Promise<void> {
  await api.delete(`/products/${productId}/images/${imageId}`)
}
