# Frontend architecture

React 19 + TypeScript + Vite; Axios, TanStack Query v5, React Router v7, lucide-react icons; plain CSS (`index.css` tokens + `catalogue.css`). Lint: oxlint. Source: `frontend/src`.

## Folder structure

| Folder | Purpose |
|---|---|
| `pages/` | One component per route; compose hooks and components, hold page-level state |
| `components/` | Reusable UI: `ProductCard`, `ProductFilters`, `Pagination`, `ImageGallery`, `ImageManager`, `ProductForm`, `RequireRole`, `AuctionPanel`, `PurchasePanel`, `WinnerCheckout`, `OrderStatusBadge`, `ApiStatusBadge` |
| `hooks/` | `useCatalogue.ts` (catalogue TanStack Query hooks + cache keys), `useAuction.ts` (auction and bid queries, the `EventSource` hook, a ticking clock), `useOrders.ts` (cart, checkout, orders and payment queries/mutations and their cache keys), `useAuth.ts`, `useApiStatus.ts` |
| `context/` | `AuthProvider` (state) and `auth-context.ts` (the context object — in its own file so React fast-refresh/lint rules hold) |
| `services/` | The **only** place that calls the API: `api.ts` (Axios instance + CSRF interceptor), `auth.ts`, `catalogue.ts`, `auction.ts`, `orders.ts`, `health.ts` |
| `types/` | TypeScript interfaces mirroring API payloads |
| `utils/` | Pure helpers: `format.ts` (money/dates/errors/asset URLs), `productForm.ts` (form state, validation, payload builder) |
| `layouts/` | `MainLayout` (header nav, footer) |

## Routes

| Path | Component | Access |
|---|---|---|
| `/` | `LandingPage` | public |
| `/products` | `ProductsPage` | public |
| `/products/:productId` | `ProductDetailPage` | public |
| `/login`, `/register` | `AuthPage` (`mode` prop) | public |
| `/seller/products` | `SellerProductsPage` | `RequireRole(SELLER, ADMIN)` |
| `/seller/products/new` | `ProductFormPage` | same |
| `/seller/products/:productId/edit` | `ProductFormPage` | same |
| `/cart` | `CartPage` | `RequireRole(BUYER)` |
| `/checkout` | `CheckoutPage` | same |
| `/orders` | `OrdersPage` | same |
| `/orders/:orderId` | `OrderDetailPage` | same |

## Data flow

```mermaid
flowchart LR
  Page["Page / component"] -->|"useQuery / useMutation"| Hook["hooks/useCatalogue.ts"]
  Hook --> Svc["services/catalogue.ts"]
  Svc --> Axios["services/api.ts<br/>(baseURL, cookies, CSRF header)"]
  Axios --> API["FastAPI"]
  Hook -. "cache keys: categories, products, product, seller-products, managed-product" .-> Cache[("TanStack Query cache")]
```

* **Server state lives in TanStack Query**, never in `useState`. Mutations invalidate the relevant keys (`catalogueKeys.seller`, `.products`, `.managed(id)`), so lists refresh after saves.
* **Local UI state** (form values, selected thumbnail, filter text before "Apply") lives in components.
* **Filters live in the URL** (`useSearchParams`): `ProductsPage` derives the API query from the URL; changing a filter rewrites the URL. This gives shareable links and a working Back button. `ProductFilters` is remounted with `key={params.toString()}` so its text inputs re-sync when the URL changes externally.
* `placeholderData: keepPreviousData` keeps the previous page on screen while the next loads (no flicker when paginating).

## Authentication on the client

`AuthProvider` runs one query, `['me']`, calling `GET /api/auth/me`. A `401` is *expected* for visitors, so `fetchMe` converts it to `null` ("signed out") instead of an error. `signIn`/`signUp` call the API then put the user into the cache; `signOut` posts logout and clears seller/managed caches. `useAuth()` exposes `{user, isLoading, signIn, signUp, signOut}`.

`RequireRole` shows a loading line, redirects anonymous users to `/login` (remembering the path they were going to, without its query string), and shows "No access" for the wrong role. The "My products" navigation link is shown only to users with the `SELLER` role; an admin without that role can still open the seller routes by URL. **This is convenience only** — every API call is independently authorised by the backend.

### CSRF header
`services/api.ts` registers a request interceptor: for any method other than GET/HEAD/OPTIONS it reads the `csrf_token` cookie from `document.cookie` and sets `X-CSRF-Token`. This works across ports because browsers scope cookies by host, not port (`localhost:8000` cookies are visible on `localhost:5173`). If the frontend and API were on different registrable domains this would need to change (see limitations).

### Error handling
`utils/format.ts → errorMessage(error)` converts any failure to a user message: network down, 401 ("session expired"), 403 (CSRF vs permission), string `detail`, or a Pydantic `detail` list rendered as `field: message`. Pages show it in `role="alert"` regions.

## The product form (`ProductForm` + `utils/productForm.ts`)

* Form state is a `FormValues` object of **strings** (what the inputs hold); `toInput()` converts to the API payload and **always sends every listing field** (`null` for the ones not used by the chosen listing type) so switching type via PATCH clears stale fields.
* `validate(values, publish)` mirrors backend rules for instant feedback; the backend stays authoritative and its errors are displayed too.
* The submit button's `value` (`save` | `publish` | `restore`) tells the page what the seller meant; read from `event.nativeEvent.submitter`.
* Double submission is prevented by `pending` (disables buttons) and an early return.
* New product flow (`ProductFormPage`): create draft → upload selected images → (if Publish) PATCH `status: ACTIVE`. If a later step fails, the user lands on the draft's edit page with an explanatory notice, so retrying never creates a duplicate.
* Edit flow shows `ImageManager`, which performs each image action against the API immediately and refreshes the cached product.
* Accessibility: every control has a `<label>`; errors use `role="alert"`; first invalid field gets focus; icon-only buttons have `aria-label`; thumbnails are buttons with `aria-pressed`.

## Auctions on the product page

`ProductDetailPage` renders `AuctionPanel` for auction listings; fixed-price listings keep the plain price and no auction UI.

* **State:** `useAuction(productId)` (`['auction', id]`) and `useBids(productId, page)` (`['bids', id, page]`) are ordinary TanStack Query queries against `/auction` and `/bids`. The panel shows the status badge (`Scheduled`, `Live`, `Ended`, `Settled`), the current price, starting price, minimum next bid, bid count, whether a reserve applies (never its amount), the buy-now price when present, start and end times, the bid history (paginated with `Pagination`) and, once settled, the result (sold to a masked name, reserve not met, or no bids).
* **Live updates (`useAuctionEvents`):** one native `EventSource` is opened when the panel mounts and closed in the effect cleanup, so a product change or unmount never leaves a second connection. Every auction event, and every successful (re)connection, simply invalidates the `auction` and `bids` queries; the screen always shows what the server returned, not what an event claimed. The badge "Live updates on/paused" reflects `onopen`/`onerror`. `EventSource` reconnects by itself; the refetch on reconnect covers events missed meanwhile. A **Refresh** button refetches manually, so the page remains usable without SSE. There is no polling.
* **Countdown (`useNow`, `countdown`):** a one-second interval, cleared on unmount, drives "Ends in …" / "Starts in …" from `auction_end_at` / `auction_start_at` as returned by the server, so an extension arriving by SSE changes the countdown immediately. When the clock passes the end or start time, the panel refetches the authoritative state once. The countdown never decides whether bidding is allowed; it uses the browser's clock, so a wrong device clock only affects the display.
* **Bid form (`BidForm`):** visible only while the server reports `LIVE`. Anonymous visitors see a *Sign in to place a bid* link (returning to the product afterwards); users without `BUYER` see a notice; sellers and admins are checked against `GET /products/{id}/manage` (404 for non-owners) so the owner sees "This is your own listing" instead of a form (the server rejects own-listing bids regardless). Input is validated for usability (at most two decimals; at least the minimum bid, compared in whole paise, never floats), then `POST /products/{id}/bids` is sent through the shared Axios client, which adds the CSRF header. The button is disabled while the request is pending. A too-low rejection from the server is shown with the minimum bid it reports. Success and failure both refetch the auction and bids.
* **Responsive:** the detail grid collapses to one column under 760 px; the bid form wraps and its button becomes full width under 480 px.

## Styling
No UI framework (none existed). Design tokens (`--accent`, `--border`, …) are in `index.css`; catalogue, form and dashboard styles are in `catalogue.css`. Grid uses `repeat(auto-fill, minmax(15rem, 1fr))` and the detail page collapses to one column under 760px.

## Money and dates in the UI
Prices arrive as strings together with a `currency` field; `formatMoney(value, currency)` formats with `Intl.NumberFormat('en-IN', …)` using the currency the API returned (always INR today, enforced by a database CHECK; rupees with lakh/crore grouping). Price inputs are labelled "(INR)". Auction timestamps arrive as UTC ISO strings; `<input type="datetime-local">` values are converted with `toLocalInput`/`fromLocalInput` so sellers type local time and the API always receives UTC.

## Cart, checkout and orders

* **Navigation:** BUYER users see *Cart (n)* and *Orders* in the header; the count comes from the cart query.
* **Product page:** for fixed-price listings `PurchasePanel` shows the quantity input with *Add to cart* and *Buy now*. Anonymous visitors see *Sign in to buy*; non-buyers, the listing's owner (found through the owner-only endpoint) and out-of-stock items get a message instead of controls. The stock badge reads *Out of stock* when `stock` is 0.
* **Cart page:** quantity steppers, remove and clear; unavailable lines are highlighted with the server's reason, and checkout is disabled until they are fixed.
* **Checkout page:** a read-only review. It generates one idempotency key per page visit, so a double click or a retry replays the same order. On success it navigates to the order.
* **Order page:** shows the snapshot lines and the status. While the order awaits payment it offers the simulated payment (a succeed/fail choice, labelled as simulated) and *Cancel order*.
* **Auctions:** once an auction is `SETTLED`, `WinnerCheckout` asks the server whether the signed-in buyer is the winner. Only then does it show the amount and *Complete purchase*; non-winners see nothing.
* **Server is authoritative:** the UI sends product ids, quantities and the simulated outcome only. After any order mutation the cart, order list, product and auction-purchase queries are invalidated so stock and statuses are refetched.

### Idempotency and stock in the UI

* **Buy Now key:** `PurchasePanel` keeps one key per product-and-quantity attempt. It is reused while the outcome is unknown (double click, network error) and replaced when the quantity changes, after a final server answer (any HTTP error) and after success.
* **Seller form:** stock is sent only when changed, together with `expected_stock` (the value loaded into the form). A 409 means the stock changed meanwhile; the seller reloads the product. A sold-out listing can be saved without touching stock.
