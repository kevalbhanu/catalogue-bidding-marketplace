# Frontend architecture

React 19 + TypeScript + Vite; Axios, TanStack Query v5, React Router v7, lucide-react icons; plain CSS (`index.css` tokens + `catalogue.css`). Lint: oxlint. Source: `frontend/src`.

## Folder structure

| Folder | Purpose |
|---|---|
| `pages/` | One component per route; compose hooks and components, hold page-level state |
| `components/` | Reusable UI: `ProductCard`, `ProductFilters`, `Pagination`, `ImageGallery`, `ImageManager`, `ProductForm`, `RequireRole`, `ApiStatusBadge` |
| `hooks/` | `useCatalogue.ts` (all TanStack Query hooks + cache keys), `useAuth.ts`, `useApiStatus.ts` |
| `context/` | `AuthProvider` (state) and `auth-context.ts` (the context object — in its own file so React fast-refresh/lint rules hold) |
| `services/` | The **only** place that calls the API: `api.ts` (Axios instance + CSRF interceptor), `auth.ts`, `catalogue.ts`, `health.ts` |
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

## Styling
No UI framework (none existed). Design tokens (`--accent`, `--border`, …) are in `index.css`; catalogue, form and dashboard styles are in `catalogue.css`. Grid uses `repeat(auto-fill, minmax(15rem, 1fr))` and the detail page collapses to one column under 760px.

## Money and dates in the UI
Prices arrive as strings and are formatted with `Intl.NumberFormat` in **USD** (single-currency MVP). Auction timestamps arrive as UTC ISO strings; `<input type="datetime-local">` values are converted with `toLocalInput`/`fromLocalInput` so sellers type local time and the API always receives UTC.
