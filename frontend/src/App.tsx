/**
 * src/App.tsx
 * ===========
 * Root application component.
 * - Wrapped in AuthProvider for Supabase session management
 * - /login and /signup routes render without the dashboard shell
 * - All dashboard routes are wrapped in ProtectedRoute (redirects to /login if no session)
 * - Calls GET /health on mount to check backend connectivity
 */

import { useEffect, useCallback } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider } from './context/AuthContext';
import ProtectedRoute from './components/ProtectedRoute';
import NavBar from './components/NavBar';
import Sidebar from './components/Sidebar';
import LoginPage from './pages/LoginPage';
import SignupPage from './pages/SignupPage';
import DigitalTwin3D from './pages/DigitalTwin3D';
import DigitalTwinPage from './pages/DigitalTwinPage';
import AreaAnalysis from './pages/AreaAnalysis';
import HeatHotspots from './pages/HeatHotspots';
import CompareAreas from './pages/CompareAreas';
import WhatIfSimulation from './pages/WhatIfSimulation';
import BudgetAllocator from './pages/BudgetAllocator';
import ModelReliability from './pages/ModelReliability';
import AskUrbanLensAI from './pages/AskUrbanLensAI';
import { getHealth } from './api/api';
import { useApi } from './hooks/useApi';

/** Inner component has access to router context for hooks */
function AppShell() {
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
              background: 'var(--color-bg, #f5f0e8)',
            }}>
              <Sidebar />
              <div style={{
                flex: 1,
                display: 'flex',
                flexDirection: 'column',
                height: '100%',
                minWidth: 0,          /* prevent flex child from overflowing */
                overflow: 'hidden',
              }}>
                <NavBar backendStatus={backendStatus} />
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
                    <Route path="/heat-hotspots" element={<HeatHotspots />} />
                    <Route path="/compare-areas" element={<CompareAreas />} />
                    <Route path="/what-if" element={<WhatIfSimulation />} />
                    <Route path="/budget-allocator" element={<BudgetAllocator />} />
                    <Route path="/model-reliability" element={<ModelReliability />} />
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
