import { ImageOff } from 'lucide-react'
import { useState } from 'react'

import type { ProductImage } from '../types/catalogue'
import { assetUrl } from '../utils/format'

export function ImageGallery({
  images,
  title,
}: {
  images: ProductImage[]
  title: string
}) {
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const primary = images.find((image) => image.is_primary) ?? images[0]
  const selected = images.find((image) => image.id === selectedId) ?? primary

  if (!selected) {
    return (
      <div className="gallery-main gallery-empty">
        <ImageOff size={48} aria-label="No images available" />
      </div>
    )
  }
  return (
    <div className="gallery">
      <div className="gallery-main">
        <img src={assetUrl(selected.image_url) ?? ''} alt={title} />
      </div>
      {images.length > 1 && (
        <ul className="gallery-thumbs" aria-label="Product images">
          {images.map((image, index) => (
            <li key={image.id}>
              <button
                type="button"
                className={image.id === selected.id ? 'thumb active' : 'thumb'}
                onClick={() => setSelectedId(image.id)}
                aria-label={`Show image ${index + 1}`}
                aria-pressed={image.id === selected.id}
              >
                <img src={assetUrl(image.image_url) ?? ''} alt="" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
