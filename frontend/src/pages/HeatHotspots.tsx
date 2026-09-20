import { useState, useEffect, useCallback } from 'react';
import { MapContainer, TileLayer, CircleMarker, Popup, useMap } from 'react-leaflet';
import { Flame, Loader2, Search, Map } from 'lucide-react';
import { getHotspots, getExplanation, type Hotspot, type Explanation } from '../api/api';
import { useApi } from '../hooks/useApi';
import type { LatLngBoundsExpression } from 'leaflet';
import styles from './Page.module.css';

// ── Fit all markers into view on initial load ────────────────────────────────
// Using fitBounds instead of a fixed center+zoom so ALL hotspots are visible
// regardless of how tightly or widely they are spread geographically.
function FitBoundsOnLoad({ hotspots }: { hotspots: Hotspot[] }) {
  const map = useMap();
  useEffect(() => {
    if (!hotspots.length) return;
    const bounds: LatLngBoundsExpression = hotspots.map(
      (hs) => [hs.latitude, hs.longitude] as [number, number]
    );
    // Pad 20% around the bounding box so edge markers aren't clipped
    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 15 });
  }, [map, hotspots]);
  return null;
}

// ── Gently pan to a selected marker without changing zoom ────────────────────
function PanToSelected({ hotspot }: { hotspot: Hotspot | null }) {
  const map = useMap();
  useEffect(() => {
    if (!hotspot) return;
    map.panTo([hotspot.latitude, hotspot.longitude], { animate: true, duration: 0.5 });
  }, [map, hotspot]);
  return null;
}

export default function HeatHotspots() {
  const { data: hotspots, loading, error, execute: fetchHotspots } = useApi(useCallback(getHotspots, []));

  const [selectedHotspot, setSelectedHotspot] = useState<Hotspot | null>(null);
  const [explanation, setExplanation] = useState<Explanation | null>(null);
  const [explainLoading, setExplainLoading] = useState(false);
  const [explainError, setExplainError] = useState<string | null>(null);

  useEffect(() => {
    fetchHotspots();
  }, [fetchHotspots]);

  // When a hotspot is clicked, fetch its SHAP explanation
  useEffect(() => {
    async function loadExpl() {
      if (!selectedHotspot) {
        setExplanation(null);
        return;
      }
      setExplainLoading(true);
      setExplainError(null);
      try {
        const expl = await getExplanation(selectedHotspot.location_id);
        setExplanation(expl);
      } catch (err) {
        setExplainError(err instanceof Error ? err.message : 'Failed to fetch explanation');
      } finally {
        setExplainLoading(false);
      }
    }
    loadExpl();
  }, [selectedHotspot]);

  // Color scale: rank 1–5 (darkest red) → rank 51–100 (amber/yellow)
  const getMarkerColor = (rank: number) => {
    if (rank <= 5)  return '#7f1d1d'; // Darkest red — extreme heat
    if (rank <= 15) return '#dc2626'; // Red
    if (rank <= 30) return '#ea580c'; // Orange-red
    if (rank <= 50) return '#f97316'; // Orange
    return '#eab308';                 // Yellow — still significant
  };

  const lstValues = hotspots?.map(h => h.predicted_lst) ?? [];
  const lstMin = lstValues.length ? Math.min(...lstValues).toFixed(1) : '—';
  const lstMax = lstValues.length ? Math.max(...lstValues).toFixed(1) : '—';

  return (
    <div className={styles.pageWrap}>
      <header className={styles.pageHeader}>
        <h1>Heat Hotspots</h1>
        <p>City-wide critical heat risk zones — top 100 pixels by predicted LST.</p>

      </header>

      {loading ? (
        <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Loading city-wide hotspots...</div>
      ) : error ? (
        <div className={styles.errorState}>Failed to load hotspots: {error}</div>
      ) : hotspots && hotspots.length > 0 ? (
        <div className={styles.hotspotsLayout}>

          {/* ── Left: Ranked Table ─────────────────────────────────────────── */}
          <div className={styles.hotspotsListCard}>
            <div className={styles.cardHeader} style={{ marginBottom: '0.5rem' }}>
              <Flame size={18} color="#ef4444" />
              <h2>Top {hotspots.length} Critical Hotspots</h2>
            </div>

            {/* Quick stats */}
            <div style={{ display: 'flex', gap: '1rem', marginBottom: '0.75rem', fontSize: '0.8rem', color: '#64748b' }}>
              <span>LST range: <strong style={{ color: '#0f172a' }}>{lstMin}–{lstMax} °C</strong></span>
              <span>Markers on map: <strong style={{ color: '#0f172a' }}>{hotspots.length}</strong></span>
            </div>

            <div className={styles.tableWrap}>
              <table className={styles.table}>
                <thead>
                  <tr>
                    <th>Rank</th>
                    <th>Loc ID</th>
                    <th>LST (°C)</th>
                    <th>Lat, Lon</th>
                  </tr>
                </thead>
                <tbody>
                  {hotspots.map((hs) => (
                    <tr
                      key={hs.location_id}
                      className={`${styles.tableRow} ${selectedHotspot?.location_id === hs.location_id ? styles.selectedRow : ''}`}
                      onClick={() => setSelectedHotspot(hs)}
                    >
                      <td>
                        <span className={styles.rankBadge} style={{ background: getMarkerColor(hs.rank) }}>
                          #{hs.rank}
                        </span>
                      </td>
                      <td style={{ fontFamily: 'monospace', fontSize: '0.82rem' }}>{hs.location_id}</td>
                      <td><strong>{hs.predicted_lst.toFixed(2)}</strong></td>
                      <td style={{ fontSize: '0.78rem', color: '#64748b' }}>
                        {hs.latitude.toFixed(4)}, {hs.longitude.toFixed(4)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* ── Right: Map & Explanation ───────────────────────────────────── */}
          <div className={styles.hotspotsMapSide}>
            <div className={styles.mapCard}>

              {/* Legend */}
              <div style={{
                display: 'flex', gap: '0.75rem', alignItems: 'center', flexWrap: 'wrap',
                padding: '0.5rem 0.75rem', marginBottom: '0.5rem', fontSize: '0.78rem', color: '#475569'
              }}>
                <Map size={14} />
                <strong>LST Severity:</strong>
                {[
                  { label: 'Rank 1–5', color: '#7f1d1d' },
                  { label: '6–15',    color: '#dc2626' },
                  { label: '16–30',   color: '#ea580c' },
                  { label: '31–50',   color: '#f97316' },
                  { label: '51–100',  color: '#eab308' },
                ].map(({ label, color }) => (
                  <span key={label} style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                    <span style={{ width: 12, height: 12, borderRadius: '50%', background: color, display: 'inline-block' }} />
                    {label}
                  </span>
                ))}
                {selectedHotspot && (
                  <span style={{ marginLeft: 'auto', color: '#3b82f6', fontWeight: 600 }}>
                    Selected: #{selectedHotspot.rank} — {selectedHotspot.predicted_lst.toFixed(2)} °C
                  </span>
                )}
              </div>

              {/*
                IMPORTANT: centre/zoom here are only used as the initial fallback.
                FitBoundsOnLoad overrides them immediately after mount to fit all markers.
                We keep a broad fallback (Pune city centre, z=12) so there's no flash of
                an empty map before fitBounds fires.
              */}
              <MapContainer
                center={[18.5204, 73.8567]}
                zoom={12}
                style={{ height: '520px', width: '100%', borderRadius: '12px', zIndex: 0 }}
              >
                <TileLayer
                  url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
                  attribution="&copy; Esri"
                />

                {/* Fit all 100 markers into the initial viewport */}
                <FitBoundsOnLoad hotspots={hotspots} />

                {/* Pan (without re-zooming) when a row or marker is clicked */}
                <PanToSelected hotspot={selectedHotspot} />

                {hotspots.map(hs => (
                  <CircleMarker
                    key={hs.location_id}
                    center={[hs.latitude, hs.longitude]}
                    // Larger radius for selected; slightly bigger base radius (8px)
                    // so closely-clustered points remain individually distinguishable
                    radius={selectedHotspot?.location_id === hs.location_id ? 13 : 8}
                    pathOptions={{
                      color: selectedHotspot?.location_id === hs.location_id ? '#fff' : getMarkerColor(hs.rank),
                      fillColor: getMarkerColor(hs.rank),
                      fillOpacity: selectedHotspot?.location_id === hs.location_id ? 1.0 : 0.85,
                      weight: selectedHotspot?.location_id === hs.location_id ? 3 : 1.5,
                    }}
                    eventHandlers={{ click: () => setSelectedHotspot(hs) }}
                  >
                    <Popup>
                      <div style={{ fontSize: '0.85rem' }}>
                        <div style={{ fontWeight: 700, marginBottom: '2px' }}>Rank #{hs.rank}</div>
                        <div>LST: <strong>{hs.predicted_lst.toFixed(2)} °C</strong></div>
                        <div style={{ color: '#64748b', marginTop: '2px', fontSize: '0.78rem' }}>
                          {hs.latitude.toFixed(5)}, {hs.longitude.toFixed(5)}
                        </div>
                        <div style={{ color: '#64748b', fontSize: '0.78rem' }}>ID: {hs.location_id}</div>
                      </div>
                    </Popup>
                  </CircleMarker>
                ))}
              </MapContainer>
            </div>

            {/* SHAP explanation panel for selected hotspot */}
            {selectedHotspot && (
              <div className={styles.card} style={{ marginTop: '1.5rem' }}>
                <div className={styles.cardHeader}>
                  <Search size={18} color="#eab308" />
                  <h3>Pixel Explanation — Location {selectedHotspot.location_id} (Rank #{selectedHotspot.rank})</h3>
                </div>
                <div className={styles.shapContainer}>
                  {explainLoading ? (
                    <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Analysing local pixel drivers...</div>
                  ) : explainError ? (
                    <div className={styles.errorState}>{explainError}</div>
                  ) : explanation ? (
                    <div className={styles.shapList}>
                      <p className={styles.textBlock} style={{ marginBottom: '1rem', fontSize: '0.85rem' }}>
                        SHAP feature contributions driving the heat at this exact 30 m grid cell
                        (Base LST: {explanation.base_value.toFixed(2)} °C):
                      </p>
                      {explanation.top_contributors.map((contrib, idx) => (
                        <div key={idx} className={styles.shapItem}>
                          <div className={styles.shapLabelRow}>
                            <span className={styles.shapFeature}>{contrib.feature}</span>
                            <strong style={{ color: contrib.contribution > 0 ? '#ef4444' : '#3b82f6' }}>
                              {contrib.contribution > 0 ? '+' : ''}{contrib.contribution.toFixed(2)} °C
                            </strong>
                          </div>
                          <div className={styles.shapBarTrack}>
                            <div
                              className={styles.shapBarFill}
                              style={{
                                width: `${Math.min(100, Math.abs(contrib.contribution) * 20)}%`,
                                background: contrib.contribution > 0 ? '#ef4444' : '#3b82f6'
                              }}
                            />
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className={styles.textBlock}>No explanation data available.</div>
                  )}
                </div>
              </div>
            )}
          </div>
        </div>
      ) : (
        <div className={styles.textBlock}>No hotspots available.</div>
      )}
    </div>
  );
}
