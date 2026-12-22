# Application workflows

Business-level flows with diagrams.

## 1. Sign in and CSRF bootstrap

```mermaid
sequenceDiagram
  participant U as User (browser)
  participant SPA as React app
  participant API as FastAPI
  participant DB as PostgreSQL
  U->>SPA: submit email + password
  SPA->>API: POST /api/auth/login
  API->>DB: SELECT user by email
  API->>API: Argon2 verify (dummy hash if unknown)
  API-->>SPA: 200 + Set-Cookie access_token (HttpOnly) + csrf_token
  SPA->>SPA: cache ['me'] = user
  Note over SPA,API: Later writes: Axios interceptor copies csrf_token cookie into X-CSRF-Token
```

## 2. Product lifecycle

```mermaid
stateDiagram-v2
  [*] --> DRAFT: POST /api/products
  DRAFT --> ACTIVE: publish (full validation)
  ACTIVE --> DRAFT: unpublish
  DRAFT --> ARCHIVED: archive / DELETE
  ACTIVE --> ARCHIVED: archive / DELETE
  ARCHIVED --> DRAFT: restore
```
Only `ACTIVE` products in an `is_active` category appear in the public catalogue. Publishing re-validates: listing-type pricing, category active, `stock >= 1`, and (auctions) end time in the future. Edits to an already-`ACTIVE` product are re-validated too, so a published product cannot be edited into an invalid state.

## 3. Seller creates and publishes a product

```mermaid
sequenceDiagram
  participant S as Seller
  participant F as ProductForm / ProductFormPage
  participant API as FastAPI
  participant DB as PostgreSQL
  S->>F: fill form, attach images, click Publish
  F->>F: validate(values, publish=true)
  F->>API: POST /api/products (JSON)
  API->>API: auth → SELLER role → CSRF → schema
  API->>DB: INSERT product (DRAFT) + COMMIT
  API-->>F: 201 product
  loop each selected file
    F->>API: POST /api/products/{id}/images (multipart)
    API->>API: lock product, sniff bytes, write file
    API->>DB: INSERT product_image + COMMIT
  end
  F->>API: PATCH /api/products/{id} {"status":"ACTIVE"}
  API->>DB: re-validate, UPDATE status, COMMIT
  F->>F: invalidate caches, navigate to /seller/products
```
If an image upload or the publish step fails after the draft exists, the user is sent to the draft's edit page with a notice (no duplicate is created on retry).

## 4. Buyer browses the catalogue

```mermaid
sequenceDiagram
  participant B as Buyer
  participant P as ProductsPage
  participant API as FastAPI
  participant DB as PostgreSQL
  B->>P: open /products?search=lamp&sort_by=price_low_to_high
  P->>P: read URL → CatalogueQuery
  P->>API: GET /api/products?search=lamp&sort_by=…&page=1&page_size=12
  API->>API: validate query (extra params → 422)
  API->>DB: SELECT count(*) … WHERE status=ACTIVE AND category.is_active AND …
  API->>DB: SELECT … ORDER BY price, id OFFSET 0 LIMIT 12
  API->>DB: SELECT images WHERE product_id IN (…)
  API-->>P: Page{items,total,page,page_size,total_pages}
  P-->>B: grid of ProductCard
  B->>P: click a card
  P->>API: GET /api/products/{id}
```

## 5. Image management
* **Upload:** lock product row → count check → type/size/content checks → write file → insert row (first image becomes primary) → commit. Any failure after the file is written deletes the file.
* **Set primary:** clear all `is_primary`, flush, set the chosen one (the partial unique index forbids two primaries even transiently).
* **Reorder:** client sends the full ordered ID list; server verifies it is exactly the product's set and renumbers `0..n-1`.
* **Delete:** remove row (flush first), renumber, promote the new first image if the primary was deleted, commit, then delete the file.

## 6. Category administration
Admin creates/renames/deactivates categories. Deactivating hides the category and its products from the public catalogue and blocks new listings in it, but products stay visible to their sellers and admins (the edit page keeps showing the inactive category for that product). Deleting is refused while any product references the category (409).

## 7. Demo data
`seed` → categories (idempotent insert by name) + a disabled Demo Seller + 33 products with deterministic IDs. `reset` → delete products of that seller only.
