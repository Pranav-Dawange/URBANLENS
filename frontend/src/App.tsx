/**
 * src/App.tsx
 * ===========
 * Root application component.
 * - React Router sets up routes: /, /planner, /digital-twin-3d
 * - Calls GET /health on mount to check connectivity
 * - Passes backendStatus to NavBar for the connectivity indicator
 */

import { useEffect, useCallback } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import NavBar from './components/NavBar';
import Sidebar from './components/Sidebar';
import DigitalTwin3D from './pages/DigitalTwin3D';
import DigitalTwinPage from './pages/DigitalTwinPage';
import AreaAnalysis from './pages/AreaAnalysis';
import HeatHotspots from './pages/HeatHotspots';
import CompareAreas from './pages/CompareAreas';
import WhatIfSimulation from './pages/WhatIfSimulation';
import AskUrbanLensAI from './pages/AskUrbanLensAI';
import Methodology from './pages/Methodology';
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
      <div style={{ display: 'flex', height: '100vh', overflow: 'hidden' }}>
        <Sidebar />
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', height: '100%' }}>
          <NavBar backendStatus={backendStatus} />
          <div style={{ flex: 1, overflow: 'hidden' }}>
            <Routes>
              <Route path="/" element={<DigitalTwin3D />} />
              <Route path="/3d-digital-twin" element={<DigitalTwinPage />} />
              <Route path="/area-analysis" element={<AreaAnalysis />} />
              <Route path="/heat-hotspots" element={<HeatHotspots />} />
              <Route path="/compare-areas" element={<CompareAreas />} />
              <Route path="/what-if" element={<WhatIfSimulation />} />
              <Route path="/ask-urbanlensai" element={<AskUrbanLensAI />} />
              <Route path="/methodology" element={<Methodology />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </div>
        </div>
      </div>
    </BrowserRouter>
  );
}
