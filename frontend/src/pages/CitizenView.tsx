/**
 * src/pages/CitizenView.tsx
 * =========================
 * Main citizen-facing dashboard — Urban Heat Explorer.
 * Hosts the interactive Leaflet LST map (MapView) full-screen below the NavBar.
 * The "Open 3D Digital Twin" button floats over the top-right and navigates
 * to /digital-twin-3d.
 */

import { useNavigate } from 'react-router-dom';
import MapView from '../components/MapView';

export default function CitizenView() {
  const navigate = useNavigate();

  return (
    <main style={{ position: 'relative', width: '100%', height: 'calc(100vh - 56px)', overflow: 'hidden' }}>
      <MapView />

      {/* ── Open 3D Digital Twin button — floats over map top-right ── */}
      <button
        id="open-3d-twin-btn"
        onClick={() => navigate('/digital-twin-3d')}
        style={{
          position:       'absolute',
          top:            '14px',
          right:          '14px',
          zIndex:         1100,
          display:        'flex',
          alignItems:     'center',
          gap:            '0.45rem',
          padding:        '0.55rem 1.1rem',
          background:     'linear-gradient(135deg, rgba(212,100,20,0.92) 0%, rgba(160,50,10,0.92) 100%)',
          backdropFilter: 'blur(10px)',
          border:         '1px solid rgba(245,167,74,0.55)',
          borderRadius:   '10px',
          color:          '#fff',
          fontSize:       '0.82rem',
          fontWeight:     700,
          fontFamily:     'inherit',
          cursor:         'pointer',
          letterSpacing:  '0.03em',
          boxShadow:      '0 4px 20px rgba(212,100,20,0.4)',
          transition:     'transform 0.15s, box-shadow 0.15s',
          textShadow:     '0 1px 3px rgba(0,0,0,0.4)',
        }}
        onMouseEnter={e => {
          (e.currentTarget as HTMLButtonElement).style.transform = 'translateY(-1px)';
          (e.currentTarget as HTMLButtonElement).style.boxShadow = '0 6px 28px rgba(212,100,20,0.6)';
        }}
        onMouseLeave={e => {
          (e.currentTarget as HTMLButtonElement).style.transform = 'translateY(0)';
          (e.currentTarget as HTMLButtonElement).style.boxShadow = '0 4px 20px rgba(212,100,20,0.4)';
        }}
        title="Open the CesiumJS 3D Digital Twin viewer"
      >
        <span style={{ fontSize: '1rem', lineHeight: 1 }}>🏙️</span>
        <span>Open 3D Digital Twin</span>
        <span style={{ fontSize: '0.7rem', opacity: 0.8 }}>↗</span>
      </button>
    </main>
  );
}
