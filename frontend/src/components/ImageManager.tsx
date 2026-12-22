import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, Star, Trash2, Upload } from 'lucide-react'
import { useRef } from 'react'

import { catalogueKeys } from '../hooks/useCatalogue'
import {
  deleteImage,
  reorderImages,
  setPrimaryImage,
  uploadImage,
} from '../services/catalogue'
import type { ProductImage } from '../types/catalogue'
import { assetUrl, errorMessage } from '../utils/format'

export const ACCEPTED_IMAGES = 'image/jpeg,image/png,image/webp'
export const MAX_IMAGE_BYTES = 5 * 1024 * 1024

/** Images of an existing product; every action calls the API and refreshes the cache. */
export function ImageManager({
  productId,
  images,
}: {
  productId: string
  images: ProductImage[]
}) {
  const queryClient = useQueryClient()
  const input = useRef<HTMLInputElement>(null)
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: catalogueKeys.managed(productId) })

  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      for (const file of files) await uploadImage(productId, file)
    },
    onSettled: refresh,
  })
  const primary = useMutation({
    mutationFn: (imageId: string) => setPrimaryImage(productId, imageId),
    onSuccess: refresh,
  })
  const reorder = useMutation({
    mutationFn: (ids: string[]) => reorderImages(productId, ids),
    onSuccess: refresh,
  })
  const remove = useMutation({
    mutationFn: (imageId: string) => deleteImage(productId, imageId),
    onSuccess: refresh,
  })
  const busy = upload.isPending || primary.isPending || reorder.isPending || remove.isPending
  const error = upload.error ?? primary.error ?? reorder.error ?? remove.error

  function move(index: number, delta: number) {
    const ids = images.map((image) => image.id)
    const target = index + delta
    ;[ids[index], ids[target]] = [ids[target], ids[index]]
    reorder.mutate(ids)
  }

  function pick(files: FileList | null) {
    const chosen = Array.from(files ?? [])
    if (input.current) input.current.value = ''
    const tooBig = chosen.find((file) => file.size > MAX_IMAGE_BYTES)
    if (tooBig) {
      upload.reset()
      window.alert(`${tooBig.name} is larger than 5 MB.`)
      return
    }
    if (chosen.length) upload.mutate(chosen)
  }

  return (
    <fieldset className="images" disabled={busy}>
      <legend>Images</legend>
      {images.length === 0 && <p className="muted">No images yet.</p>}
      <ul className="image-list">
        {images.map((image, index) => (
          <li key={image.id} className="image-item">
            <img src={assetUrl(image.image_url) ?? ''} alt={`Product image ${index + 1}`} />
            <div className="image-actions">
              {image.is_primary ? (
                <span className="badge badge-ok">Primary</span>
              ) : (
                <button
                  type="button"
                  className="btn"
                  onClick={() => primary.mutate(image.id)}
                  aria-label={`Make image ${index + 1} primary`}
                >
                  <Star size={14} aria-hidden /> Primary
                </button>
              )}
              <button
                type="button"
                className="btn"
                disabled={index === 0}
                onClick={() => move(index, -1)}
                aria-label={`Move image ${index + 1} up`}
              >
                <ArrowUp size={14} aria-hidden />
              </button>
              <button
                type="button"
                className="btn"
                disabled={index === images.length - 1}
                onClick={() => move(index, 1)}
                aria-label={`Move image ${index + 1} down`}
              >
                <ArrowDown size={14} aria-hidden />
              </button>
              <button
                type="button"
                className="btn btn-danger"
                onClick={() => remove.mutate(image.id)}
                aria-label={`Delete image ${index + 1}`}
              >
                <Trash2 size={14} aria-hidden />
              </button>
            </div>
          </li>
        ))}
      </ul>
      <label className="btn">
        <Upload size={14} aria-hidden /> {upload.isPending ? 'Uploading…' : 'Add images'}
        <input
          ref={input}
          type="file"
          accept={ACCEPTED_IMAGES}
          multiple
          className="sr-only"
          onChange={(event) => pick(event.target.files)}
        />
      </label>
      <p className="muted">JPEG, PNG or WebP, up to 5 MB each.</p>
      {error && (
        <p className="field-error" role="alert">
          {errorMessage(error)}
        </p>
      )}
    </fieldset>
  )
}
