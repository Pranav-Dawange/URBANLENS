/**
 * src/App.tsx
 * ===========
 * Root application component.
 * - React Router sets up routes: /, /planner, /digital-twin-3d
 * - Calls GET /health on mount to check connectivity
 * - Passes backendStatus to NavBar for the connectivity indicator
 */

import { useEffect, useCallback } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import NavBar from './components/NavBar';
import CitizenView from './pages/CitizenView';
import PlannerView from './pages/PlannerView';
import DigitalTwin3D from './pages/DigitalTwin3D';
import { getHealth } from './api/api';
import { useApi } from './hooks/useApi';

export default function App() {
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
    <BrowserRouter>
      <NavBar backendStatus={backendStatus} />
      <Routes>
        <Route path="/"                element={<CitizenView />} />
        <Route path="/planner"         element={<PlannerView />} />
        <Route path="/digital-twin-3d" element={<DigitalTwin3D />} />
      </Routes>
    </BrowserRouter>
  );
}
