import { useMutation, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'

import { ProductForm, type SubmitIntent } from '../components/ProductForm'
import {
  catalogueKeys,
  useCategories,
  useManagedProduct,
} from '../hooks/useCatalogue'
import { createProduct, updateProduct, uploadImage } from '../services/catalogue'
import type { ProductInput } from '../types/catalogue'
import { errorMessage } from '../utils/format'

interface SaveArgs {
  input: ProductInput
  intent: SubmitIntent
  files: File[]
}

export function ProductFormPage() {
  const { productId } = useParams()
  const editing = Boolean(productId)
  const navigate = useNavigate()
  const location = useLocation()
  const queryClient = useQueryClient()
  const categories = useCategories()
  const product = useManagedProduct(productId)
  const [notice, setNotice] = useState(
    (location.state as { notice?: string } | null)?.notice ?? '',
  )

  const save = useMutation({
    mutationFn: async ({ input, intent, files }: SaveArgs) => {
      const statusChange =
        intent === 'publish'
          ? { status: 'ACTIVE' as const }
          : intent === 'restore'
            ? { status: 'DRAFT' as const }
            : {}
      if (productId) {
        const saved = await updateProduct(productId, { ...input, ...statusChange })
        return { saved, failure: '' }
      }
      // New product: create the draft first, then upload images, then publish.
      const created = await createProduct(input)
      try {
        for (const file of files) await uploadImage(created.id, file)
        if (intent === 'publish') await updateProduct(created.id, statusChange)
      } catch (error) {
        return { saved: created, failure: errorMessage(error) }
      }
      return { saved: created, failure: '' }
    },
    onSuccess: ({ saved, failure }) => {
      void queryClient.invalidateQueries({ queryKey: catalogueKeys.seller })
      void queryClient.invalidateQueries({ queryKey: catalogueKeys.products })
      void queryClient.invalidateQueries({
        queryKey: catalogueKeys.managed(saved.id),
      })
      if (failure) {
        // The draft exists, so continue on its edit page instead of creating a duplicate.
        navigate(`/seller/products/${saved.id}/edit`, {
          replace: true,
          state: {
            notice: `Saved as a draft, but a later step failed: ${failure}`,
          },
        })
      } else if (editing) {
        setNotice('Changes saved.')
      } else {
        navigate('/seller/products')
      }
    },
  })

  if (categories.isPending || (editing && product.isPending)) {
    return <p role="status">Loading…</p>
  }
  if (categories.isError) {
    return (
      <p className="field-error" role="alert">
        {errorMessage(categories.error)}
      </p>
    )
  }
  if (editing && product.isError) {
    const missing =
      isAxiosError(product.error) && product.error.response?.status === 404
    return (
      <section className="notice notice-error" role="alert">
        <h1>{missing ? 'Product not found' : 'Cannot open this product'}</h1>
        <p>
          {missing
            ? 'It does not exist or you do not own it.'
            : errorMessage(product.error)}
        </p>
        <Link to="/seller/products" className="btn">
          Back to my products
        </Link>
      </section>
    )
  }

  return (
    <section className="page narrow">
      <Link to="/seller/products" className="back-link">
        Back to my products
      </Link>
      <h1>{editing ? 'Edit product' : 'New product'}</h1>
      {notice && (
        <p className="notice notice-ok" role="status">
          {notice}
        </p>
      )}
      {save.isError && (
        <p className="field-error" role="alert">
          {errorMessage(save.error)}
        </p>
      )}
      <ProductForm
        // Remount with fresh values after a save so server-normalised data shows.
        key={product.data ? `${product.data.id}-${product.data.updated_at}` : 'new'}
        product={product.data}
        categories={categories.data ?? []}
        pending={save.isPending}
        onSubmit={(input, intent, files) => {
          setNotice('')
          save.mutate({ input, intent, files })
        }}
      />
    </section>
  )
}
