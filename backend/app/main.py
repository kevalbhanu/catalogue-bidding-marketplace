import mimetypes
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.router import api_router
from app.core.config import get_settings
from app.core.errors import DomainError
from app.core.security import CSRF_HEADER_NAME
from app.db.session import SessionLocal, engine
from app.modules.agents.router import router as agents_router
from app.modules.ai.router import router as ai_router
from app.modules.auctions.router import router as auctions_router
from app.modules.auth.router import router as auth_router
from app.modules.cart.router import router as cart_router
from app.modules.categories.router import router as categories_router
from app.modules.orders.router import router as orders_router
from app.modules.products.router import router as products_router
from app.workers.auction_worker import AuctionWorker

settings = get_settings()

# Windows' registry often lacks WebP, which would be served as octet-stream.
mimetypes.add_type("image/webp", ".webp")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    worker = AuctionWorker(SessionLocal, settings.auction_worker_interval_seconds)
    worker.start()
    try:
        yield
    finally:
        await worker.stop()
        await engine.dispose()


app = FastAPI(title=settings.app_name, debug=settings.debug, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        CSRF_HEADER_NAME,
        "Idempotency-Key",
    ],
)

app.include_router(api_router)
app.include_router(auth_router)
app.include_router(categories_router)
app.include_router(products_router)
app.include_router(auctions_router)
app.include_router(cart_router)
app.include_router(orders_router)
app.include_router(ai_router)
app.include_router(agents_router)

# Only the product-upload folder is exposed, never the wider upload directory.
_product_uploads = settings.upload_dir.resolve() / "products"
_product_uploads.mkdir(parents=True, exist_ok=True)
app.mount(
    "/uploads/products", StaticFiles(directory=_product_uploads), name="product-uploads"
)


@app.exception_handler(DomainError)
async def domain_error_handler(_: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(
        {"detail": exc.detail, **exc.extra}, status_code=exc.status_code
    )


@app.get("/", tags=["root"])
async def root() -> dict[str, str]:
    return {"message": "Catalogue Bidding Marketplace API", "status": "running"}
