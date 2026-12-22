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
`seed` → categories (idempotent insert by name) + a disabled Demo Seller + 33 products and 6 demo auctions (with three disabled demo bidder accounts and their bid history), all with deterministic IDs. `reset` → delete products of that seller only (auctions and bids cascade).

## 8. Auction lifecycle

```mermaid
stateDiagram-v2
  [*] --> SCHEDULED: auction row created with the product
  SCHEDULED --> LIVE: start time reached
  LIVE --> LIVE: valid bid (may extend the end time)
  LIVE --> ENDED: latest end time reached
  SCHEDULED --> ENDED: start and end already passed
  ENDED --> SETTLED: settlement (once)
  SETTLED --> [*]
```
The stored status is advanced by the worker (or by the first bid); the status returned to clients is always derived from the current time unless the auction is `SETTLED`.

## 9. Buyer places a bid

```mermaid
sequenceDiagram
  participant U as Buyer (browser)
  participant API as FastAPI
  participant DB as PostgreSQL
  participant SSE as Other viewers (EventSource)
  U->>API: POST /api/products/{id}/bids {"amount"} + cookie + X-CSRF-Token
  API->>API: authenticate, BUYER role, CSRF, validate amount
  API->>DB: lock product, lock auction (FOR UPDATE)
  API->>API: live? not own listing? amount ≥ current + increment?
  API->>DB: insert bid, update auction, extend end time if in window; COMMIT
  API-->>U: 201 BidAccepted
  API-)SSE: bid_placed (+ auction_extended) after commit
  SSE->>API: refetch /auction and /bids
```
A rejected bid returns 409/422 and changes nothing. If two bids race, the second waits for the lock and is then judged against the first one's committed price.

## 10. Settlement

```mermaid
sequenceDiagram
  participant W as Worker (every 5 s)
  participant DB as PostgreSQL
  participant SSE as Viewers
  W->>DB: candidates: unsettled auctions whose end/start time has passed (≤ 50)
  loop each candidate
    W->>DB: lock product and auction; re-check against the latest end time
    alt already settled, or extended into the future
      W->>DB: roll back, do nothing
    else due
      W->>DB: highest bid vs reserve → winner or none; status SETTLED; COMMIT
      W-)SSE: auction_ended, auction_settled
    end
  end
```
Reserve not met, or no bids, still settles the auction, with no winner. The product page then shows the outcome ("Sold to … for …", "reserve price was not met", "no bids").

## 11. Live updates in the browser
The panel opens one `EventSource` to `/api/products/{id}/auction/events` (the initial queries run at mount). The server registers the subscriber immediately after it sends the response headers, and the browser's `onopen` (which fires after those headers) triggers a refetch, so anything committed before the subscription is in the refetched state and anything committed after it arrives as an event. This ordering also covers every reconnect, so no event replay is needed. On open (first connect or reconnect) and on every event the panel refetches `/auction` and `/bids`. If the connection drops, the browser retries automatically and the indicator shows "Live updates paused" meanwhile; the Refresh button works at any time.

## 12. Cart and checkout

```mermaid
sequenceDiagram
    participant B as Buyer
    participant API
    participant DB as PostgreSQL
    B->>API: POST /api/cart/items (product, quantity)
    API->>DB: validate product, upsert cart line
    B->>API: POST /api/checkout (Idempotency-Key)
    API->>DB: lock cart, lock products by id
    API->>API: re-validate every line at current price and stock
    API->>DB: deduct stock, insert order (PENDING_PAYMENT) and lines, clear cart
    API-->>B: 201 order
```

A failing line (archived, sold out, fewer units, price now different) rejects the whole checkout; nothing is deducted and the cart is kept. The order uses the price read under the lock, not the price when the item was added.

## 13. Buy Now

The same transaction as checkout for one product and quantity, without reading or changing the cart. Auction listings and the buyer's own products are refused.

## 14. Payment and order states

```mermaid
stateDiagram-v2
    [*] --> PENDING_PAYMENT: order created, stock reserved
    PENDING_PAYMENT --> CONFIRMED: pay (simulate SUCCESS)
    PENDING_PAYMENT --> CANCELLED: pay (simulate FAILURE), stock released
    PENDING_PAYMENT --> CANCELLED: cancel, stock released
    CONFIRMED --> [*]
    CANCELLED --> [*]
```

* `payment_status` follows: `PENDING` → `SUCCEEDED` (with `paid_at`) or `FAILED`. A cancelled-by-buyer order keeps `PENDING`.
* `CONFIRMED` and `CANCELLED` are final. Paying or cancelling again returns 409 (cancelling an already cancelled order is accepted and changes nothing). Stock is never restored twice.
* The payment request must echo the order's amount and currency; the outcome is chosen by the `simulate` field because there is no real gateway.

## 15. Winning an auction

After settlement the winner opens the product page, where the panel shows *You won this auction* with the winning amount and *Complete purchase*. That creates an order with one line (quantity 1) at the winning bid and the product's stock moves from 1 to 0. If payment fails or the order is cancelled, the stock returns and the winner can order again; an auction never has more than one live order. Reserve-not-met and no-bid auctions have no winner and cannot be ordered.
