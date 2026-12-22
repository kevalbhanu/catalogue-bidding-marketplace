import { Route, Routes } from 'react-router-dom'

import { MainLayout } from './layouts/MainLayout'
import { LandingPage } from './pages/LandingPage'

export default function App() {
  return (
    <MainLayout>
      <Routes>
        <Route path="/" element={<LandingPage />} />
      </Routes>
    </MainLayout>
  )
}