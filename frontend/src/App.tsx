import type { ReactNode } from 'react'
import { Route, Routes } from 'react-router-dom'

import { RequireRole } from './components/RequireRole'
import { MainLayout } from './layouts/MainLayout'
import { AuthPage } from './pages/AuthPage'
import { CartPage } from './pages/CartPage'
import { CheckoutPage } from './pages/CheckoutPage'
import { LandingPage } from './pages/LandingPage'
import { ListingAssistantPage } from './pages/ListingAssistantPage'
import { OrderDetailPage } from './pages/OrderDetailPage'
import { OrdersPage } from './pages/OrdersPage'
import { ProductDetailPage } from './pages/ProductDetailPage'
import { ProductFormPage } from './pages/ProductFormPage'
import { ProductsPage } from './pages/ProductsPage'
import { SearchAssistantPage } from './pages/SearchAssistantPage'
import { SellerProductsPage } from './pages/SellerProductsPage'

function buyerOnly(element: ReactNode) {
  return <RequireRole roles={['BUYER']}>{element}</RequireRole>
}

function sellerOnly(element: ReactNode) {
  return <RequireRole roles={['SELLER', 'ADMIN']}>{element}</RequireRole>
}

export default function App() {
  return (
    <MainLayout>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/products" element={<ProductsPage />} />
        <Route path="/products/:productId" element={<ProductDetailPage />} />
        <Route path="/login" element={<AuthPage mode="login" />} />
        <Route path="/register" element={<AuthPage mode="register" />} />
        <Route path="/seller/products" element={sellerOnly(<SellerProductsPage />)} />
        <Route
          path="/seller/products/new"
          element={sellerOnly(<ProductFormPage />)}
        />
        <Route
          path="/seller/products/:productId/edit"
          element={sellerOnly(<ProductFormPage />)}
        />
        <Route path="/seller/assistant" element={<RequireRole roles={['SELLER']}><ListingAssistantPage /></RequireRole>} />
        <Route path="/assistant" element={buyerOnly(<SearchAssistantPage />)} />
        <Route path="/cart" element={buyerOnly(<CartPage />)} />
        <Route path="/checkout" element={buyerOnly(<CheckoutPage />)} />
        <Route path="/orders" element={buyerOnly(<OrdersPage />)} />
        <Route path="/orders/:orderId" element={buyerOnly(<OrderDetailPage />)} />
        <Route path="*" element={<p>Page not found.</p>} />
      </Routes>
    </MainLayout>
  )
}
