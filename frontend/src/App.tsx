/**
 * src/App.tsx
 * ===========
 * Root application component.
 * - Wrapped in AuthProvider for Supabase session management
 * - /login and /signup routes render without the dashboard shell
 * - All dashboard routes are wrapped in ProtectedRoute (redirects to /login if no session)
 * - Calls GET /health on mount to check backend connectivity
 */

import { useEffect, useCallback, useState } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { AuthProvider } from './context/AuthContext';
import ProtectedRoute from './components/ProtectedRoute';
import NavBar from './components/NavBar';
import Sidebar from './components/Sidebar';
import LoginPage from './pages/LoginPage';
import SignupPage from './pages/SignupPage';
import DigitalTwin3D from './pages/DigitalTwin3D';
import DigitalTwinPage from './pages/DigitalTwinPage';
import AreaAnalysis from './pages/AreaAnalysis';
import CompareAreas from './pages/CompareAreas';
import WhatIfSimulation from './pages/WhatIfSimulation';
import BudgetAllocator from './pages/BudgetAllocator';
import AskUrbanLensAI from './pages/AskUrbanLensAI';
import { getHealth } from './api/api';
import { useApi } from './hooks/useApi';

/** Inner component has access to router context for hooks */
function AppShell() {
  const location = useLocation();
  const isDarkTwinRoute =
    location.pathname === '/' ||
    location.pathname === '/3d-digital-twin' ||
    location.pathname === '/area-analysis' ||
    location.pathname === '/compare-areas' ||
    location.pathname === '/what-if' ||
    location.pathname === '/budget-allocator' ||
    location.pathname === '/ask-urbanlensai';
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const {
    data: healthData,
    loading: healthLoading,
    error: healthError,
    execute: checkHealth,
  } = useApi(useCallback(getHealth, []));

  // Check backend connectivity on mount
  useEffect(() => {
    checkHealth();
  }, [checkHealth]);

  const backendStatus =
    healthLoading
      ? 'checking'
      : healthError
      ? 'error'
      : healthData
      ? 'connected'
      : 'checking';

  return (
    <Routes>
      {/* ── Public auth routes (no Sidebar/NavBar) ── */}
      <Route path="/login" element={<LoginPage />} />
      <Route path="/signup" element={<SignupPage />} />

      {/* ── Protected dashboard routes ── */}
      <Route element={<ProtectedRoute />}>
        <Route
          path="/*"
          element={
            <div style={{
              display: 'flex',
              height: '100vh',
              overflow: 'hidden',
              maxWidth: '100vw',
              background: isDarkTwinRoute ? '#080F1E' : 'var(--color-bg, #f5f0e8)',
              position: 'relative',
            }}>
              <Sidebar
                mobileOpen={mobileNavOpen}
                onCloseMobile={() => setMobileNavOpen(false)}
              />
              <div style={{
                flex: 1,
                display: 'flex',
                flexDirection: 'column',
                height: '100%',
                minWidth: 0,          /* prevent flex child from overflowing */
                overflow: 'hidden',
                background: isDarkTwinRoute ? '#080F1E' : undefined,
              }}>
                <NavBar
                  backendStatus={backendStatus}
                  onToggleMobileNav={() => setMobileNavOpen(prev => !prev)}
                />
                <div style={{
                  flex: 1,
                  overflowY: 'auto',
                  overflowX: 'hidden',
                  minWidth: 0,
                }}>
                  <Routes>
                    <Route path="/" element={<DigitalTwin3D />} />
                    <Route path="/3d-digital-twin" element={<DigitalTwinPage />} />
                    <Route path="/area-analysis" element={<AreaAnalysis />} />
                    <Route path="/compare-areas" element={<CompareAreas />} />
                    <Route path="/what-if" element={<WhatIfSimulation />} />
                    <Route path="/budget-allocator" element={<BudgetAllocator />} />
                    <Route path="/ask-urbanlensai" element={<AskUrbanLensAI />} />
                    <Route path="*" element={<Navigate to="/" replace />} />
                  </Routes>
                </div>
              </div>
            </div>
          }
        />
      </Route>
    </Routes>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppShell />
      </AuthProvider>
    </BrowserRouter>
  );
}
