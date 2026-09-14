import React, { useState, useEffect, useCallback } from 'react';
import { MapContainer, TileLayer, CircleMarker, Popup, useMap } from 'react-leaflet';
import { Flame, MapPin, Loader2, Search } from 'lucide-react';
import { getHotspots, getExplanation, type Hotspot, type Explanation } from '../api/api';
import { useApi } from '../hooks/useApi';
import styles from './Page.module.css';

// ── Leaflet Helper ──────────────────────────────────────────────────────────
function MapCenterer({ lat, lon }: { lat: number; lon: number }) {
  const map = useMap();
  useEffect(() => {
    map.setView([lat, lon], 14, { animate: true });
  }, [lat, lon, map]);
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

  // Provide a color gradient for the top 50 hotspots based on rank (1 = dark red, 50 = yellow)
  const getMarkerColor = (rank: number) => {
    if (rank <= 5) return '#991b1b'; // Dark Red
    if (rank <= 15) return '#dc2626'; // Red
    if (rank <= 30) return '#ea580c'; // Orange
    return '#eab308'; // Yellow
  };

  return (
    <div className={styles.pageWrap}>
      <header className={styles.pageHeader}>
        <h1>Heat Hotspots</h1>
        <p>City-wide critical heat risk zones.</p>
        <div className={styles.alert} style={{ marginTop: '0.75rem', display: 'inline-block' }}>
          <strong>Note:</strong> This page identifies exact pixel/grid-level heat anomalies (30m resolution) across Pune, distinguishing localized heat islands from aggregate Ward-level analysis.
        </div>
      </header>

      {loading ? (
        <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Loading city-wide hotspots...</div>
      ) : error ? (
        <div className={styles.errorState}>Failed to load hotspots: {error.message}</div>
      ) : hotspots && hotspots.length > 0 ? (
        <div className={styles.hotspotsLayout}>
          {/* Left: Ranked Table */}
          <div className={styles.hotspotsListCard}>
            <div className={styles.cardHeader} style={{ marginBottom: '1rem' }}>
              <Flame size={18} color="#ef4444" />
              <h2>Top Critical Hotspots</h2>
            </div>
            <div className={styles.tableWrap}>
              <table className={styles.table}>
                <thead>
                  <tr>
                    <th>Rank</th>
                    <th>Location ID</th>
                    <th>LST (°C)</th>
                    <th>Coordinates</th>
                  </tr>
                </thead>
                <tbody>
                  {hotspots.map((hs) => (
                    <tr 
                      key={hs.location_id} 
                      className={`${styles.tableRow} ${selectedHotspot?.location_id === hs.location_id ? styles.selectedRow : ''}`}
                      onClick={() => setSelectedHotspot(hs)}
                    >
                      <td><span className={styles.rankBadge} style={{ background: getMarkerColor(hs.rank) }}>#{hs.rank}</span></td>
                      <td style={{ fontFamily: 'monospace', fontSize: '0.85rem' }}>{hs.location_id}</td>
                      <td><strong>{hs.predicted_lst.toFixed(2)}</strong></td>
                      <td style={{ fontSize: '0.8rem', color: '#64748b' }}>
                        {hs.latitude.toFixed(4)}, {hs.longitude.toFixed(4)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Right: Map & Explanation */}
          <div className={styles.hotspotsMapSide}>
            <div className={styles.mapCard}>
              <MapContainer 
                center={[18.5204, 73.8567]} 
                zoom={11} 
                style={{ height: '400px', width: '100%', borderRadius: '12px', zIndex: 0 }}
              >
                <TileLayer
                  url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
                  attribution="&copy; Esri"
                />
                {selectedHotspot && <MapCenterer lat={selectedHotspot.latitude} lon={selectedHotspot.longitude} />}
                
                {hotspots.map(hs => (
                  <CircleMarker
                    key={hs.location_id}
                    center={[hs.latitude, hs.longitude]}
                    radius={selectedHotspot?.location_id === hs.location_id ? 10 : 5}
                    pathOptions={{ 
                      color: selectedHotspot?.location_id === hs.location_id ? '#fff' : getMarkerColor(hs.rank),
                      fillColor: getMarkerColor(hs.rank),
                      fillOpacity: 0.8,
                      weight: selectedHotspot?.location_id === hs.location_id ? 3 : 1
                    }}
                    eventHandlers={{ click: () => setSelectedHotspot(hs) }}
                  >
                    <Popup>
                      <div style={{ fontSize: '0.85rem', fontWeight: 600 }}>Rank #{hs.rank}</div>
                      <div>LST: {hs.predicted_lst.toFixed(2)} °C</div>
                    </Popup>
                  </CircleMarker>
                ))}
              </MapContainer>
            </div>

            {selectedHotspot && (
              <div className={styles.card} style={{ marginTop: '1.5rem' }}>
                <div className={styles.cardHeader}>
                  <Search size={18} color="#eab308" />
                  <h3>Pixel Explanation (Location {selectedHotspot.location_id})</h3>
                </div>
                <div className={styles.shapContainer}>
                  {explainLoading ? (
                    <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Analyzing local pixel drivers...</div>
                  ) : explainError ? (
                    <div className={styles.errorState}>{explainError}</div>
                  ) : explanation ? (
                    <div className={styles.shapList}>
                      <p className={styles.textBlock} style={{ marginBottom: '1rem', fontSize: '0.85rem' }}>
                        SHAP feature contributions driving the heat at this exact 30m grid cell (Base LST: {explanation.base_value.toFixed(2)} °C):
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
