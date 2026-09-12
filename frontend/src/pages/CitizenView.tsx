/**
 * src/pages/CitizenView.tsx
 * =========================
 * Main citizen-facing dashboard — Urban Heat Explorer.
 * Hosts the interactive LST map (MapView) full-screen below the NavBar.
 * Chat, simulation, and detail panels will be layered on top in subsequent steps.
 */

import MapView from '../components/MapView';

export default function CitizenView() {
  return (
    <main style={{ width: '100%', height: 'calc(100vh - 56px)', overflow: 'hidden' }}>
      <MapView />
    </main>
  );
}
