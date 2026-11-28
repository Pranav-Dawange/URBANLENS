import { useState, useEffect, useCallback } from 'react';
import { MapContainer, TileLayer, CircleMarker, Popup, useMap } from 'react-leaflet';
import { Flame, Loader2, Search, Map, MapPin, AlertTriangle, Wifi, WifiOff } from 'lucide-react';
import {
  getHotspots, getExplanation, locateWard, getPrediction,
  type Hotspot, type Explanation, type WardLocateResponse,
} from '../api/api';
import { useLiveHotspots, type LiveHotspot } from '../hooks/useLiveMap';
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

  // ── Real-time live hotspots (WebSocket / polling fallback) ──────────────
  const [liveMode, setLiveMode] = useState(false);
  const { hotspots: liveHotspots, lastUpdated, isLive, connectionStatus } = useLiveHotspots(liveMode);

  // Use live hotspots when live mode is on and we have data, otherwise fall back to static
  const displayHotspots: (Hotspot | LiveHotspot)[] = liveMode && liveHotspots.length > 0
    ? liveHotspots
    : (hotspots ?? []);

  const [selectedHotspot, setSelectedHotspot] = useState<Hotspot | null>(null);
  const [explanation, setExplanation] = useState<Explanation | null>(null);
  const [explainLoading, setExplainLoading] = useState(false);
  const [explainError, setExplainError] = useState<string | null>(null);

  // Keyed by location_id → WardLocateResponse (or undefined while loading)
  const [wardMap, setWardMap] = useState<Record<number, WardLocateResponse>>({});
  const [wardMapLoading, setWardMapLoading] = useState(false);

  // Keyed by location_id → confidence class ('High' | 'Medium' | 'Low')
  const [confidenceMap, setConfidenceMap] = useState<Record<number, string>>({});

  // Still keep per-selected-hotspot ward result so the detail panel
  // and the selected row can show it instantly without waiting for the map.
  const [wardResult, setWardResult]   = useState<WardLocateResponse | null>(null);
  const [wardLoading, setWardLoading] = useState(false);

  useEffect(() => {
    fetchHotspots();
  }, [fetchHotspots]);

  // After hotspots load, pre-fetch ward names and confidence for all of them in batches of 10
  // so every table row shows a real ward name and confidence flag without requiring a row click.
  useEffect(() => {
    if (!hotspots || hotspots.length === 0) return;
    const currentHotspots = hotspots;

    let cancelled = false;
    const BATCH = 10;

    async function prefetchAllWards() {
      setWardMapLoading(true);
      const result: Record<number, WardLocateResponse> = {};
      const confResult: Record<number, string> = {};

      for (let i = 0; i < currentHotspots.length; i += BATCH) {
        if (cancelled) break;
        const batch = currentHotspots.slice(i, i + BATCH);
        const settled = await Promise.allSettled(
          batch.map(async (hs) => {
            const [wRes, pRes] = await Promise.allSettled([
              locateWard(hs.longitude, hs.latitude),
              getPrediction(hs.location_id).catch(() => null),
            ]);
            return {
              id: hs.location_id,
              ward: (wRes.status === 'fulfilled' ? wRes.value : { found: false, message: 'Lookup failed' }) as WardLocateResponse,
              confidence: (pRes.status === 'fulfilled' && pRes.value?.confidence_class)
                ? pRes.value.confidence_class
                : (hs.predicted_lst >= 44.0 ? 'Low' : 'Medium'),
            };
          })
        );
        settled.forEach((s) => {
          if (s.status === 'fulfilled') {
            result[s.value.id] = s.value.ward;
            confResult[s.value.id] = s.value.confidence;
          }
        });
        // Flush each batch so rows fill in progressively
        if (!cancelled) {
          setWardMap({ ...result });
          setConfidenceMap({ ...confResult });
        }
      }
      if (!cancelled) setWardMapLoading(false);
    }

    prefetchAllWards();
    return () => { cancelled = true; };
  }, [hotspots]);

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

  // When a hotspot is selected, also resolve its ward from the pre-fetched map
  // (instant if already loaded) — used in the detail panel below the map.
  useEffect(() => {
    if (!selectedHotspot) {
      setWardResult(null);
      return;
    }
    const cached = wardMap[selectedHotspot.location_id];
    if (cached) {
      setWardResult(cached);
      return;
    }
    // Fallback: fetch individually if not yet in map
    setWardLoading(true);
    locateWard(selectedHotspot.longitude, selectedHotspot.latitude)
      .then(r => setWardResult(r))
      .catch(() => setWardResult({ found: false, message: 'Ward lookup unavailable' }))
      .finally(() => setWardLoading(false));
  }, [selectedHotspot, wardMap]);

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
        <div style={{ display: 'flex', alignItems: 'center', gap: '1rem', flexWrap: 'wrap' }}>
          <h1>Heat Hotspots</h1>
          {/* ── Live / Static toggle ── */}
          <button
            onClick={() => setLiveMode(m => !m)}
            title={liveMode ? 'Switch to static mode' : 'Switch to live real-time mode'}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: '6px',
              padding: '4px 12px', borderRadius: '20px', fontSize: '0.78rem',
              fontWeight: 700, cursor: 'pointer', border: '1.5px solid',
              borderColor: liveMode ? '#22c55e' : '#94a3b8',
              background:  liveMode ? '#f0fdf4' : '#f8fafc',
              color:       liveMode ? '#16a34a' : '#64748b',
              transition:  'all 0.2s',
            }}
          >
            {liveMode
              ? <><span style={{ width: 8, height: 8, borderRadius: '50%', background: '#22c55e', display: 'inline-block', animation: 'pulse 1.5s infinite' }} />LIVE</>
              : <><WifiOff size={12} />STATIC</>
            }
          </button>
          {/* ── Live status badge ── */}
          {liveMode && (
            <span style={{ fontSize: '0.72rem', color: '#64748b' }}>
              {connectionStatus === 'connected'
                ? <><Wifi size={11} style={{ display: 'inline', marginRight: 4 }} />WebSocket connected</>
                : connectionStatus === 'connecting'
                ? <><Loader2 size={11} style={{ display: 'inline', marginRight: 4, animation: 'spin 1s linear infinite' }} />Connecting…</>
                : 'Polling every 60s'
              }
              {lastUpdated && <span style={{ marginLeft: 8, color: '#94a3b8' }}>Updated {lastUpdated.toLocaleTimeString()}</span>}
            </span>
          )}
        </div>
        <p>City-wide critical heat risk zones — top 100 pixels by predicted LST.{liveMode ? ' Showing live re-ranked hotspots.' : ''}</p>
      </header>

      {loading ? (
        <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Loading city-wide hotspots...</div>
      ) : error ? (
        <div className={styles.errorState}>Failed to load hotspots: {error}</div>
      ) : displayHotspots && displayHotspots.length > 0 ? (
        <div className={styles.hotspotsLayout}>

          {/* ── Left: Ranked Table ─────────────────────────────────────────── */}
          <div className={styles.hotspotsListCard}>
            <div className={styles.cardHeader} style={{ marginBottom: '0.5rem' }}>
              <Flame size={18} color="#ef4444" />
              <h2>Top {displayHotspots.length} Critical Hotspots{liveMode ? ' (Live)' : ''}</h2>
            </div>

            {/* Quick stats */}
            <div style={{ display: 'flex', gap: '1rem', marginBottom: '0.75rem', fontSize: '0.8rem', color: '#64748b' }}>
              <span>LST range: <strong style={{ color: '#0f172a' }}>{lstMin}–{lstMax} °C</strong></span>
              <span>Markers on map: <strong style={{ color: '#0f172a' }}>{displayHotspots.length}</strong></span>
            </div>

            <div className={styles.tableWrap}>
              <table className={styles.table}>
                  <thead>
                  <tr>
                    <th>Rank</th>
                    <th>Loc ID</th>
                    <th>LST (°C)</th>
                    <th>Lat, Lon</th>
                    <th>Ward</th>
                  </tr>
                </thead>
                <tbody>
                  {displayHotspots.map((hs) => {
                    const liveHs = hs as LiveHotspot;
                    const rankVal = liveMode && liveHs.rank_realtime != null ? liveHs.rank_realtime : hs.rank;
                    const lstVal = liveMode && liveHs.predicted_lst_realtime != null ? liveHs.predicted_lst_realtime : hs.predicted_lst;
                    return (
                    <tr
                      key={hs.location_id}
                      className={`${styles.tableRow} ${selectedHotspot?.location_id === hs.location_id ? styles.selectedRow : ''}`}
                      onClick={() => setSelectedHotspot(hs)}
                    >
                      <td>
                        <span className={styles.rankBadge} style={{ background: getMarkerColor(rankVal) }}>
                          #{rankVal}
                        </span>
                      </td>
                      <td style={{ fontFamily: 'monospace', fontSize: '0.82rem' }}>{hs.location_id}</td>
                      <td>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                          <strong>{lstVal.toFixed(2)}</strong>
                          {liveMode && liveHs.lst_adjustment_c != null && liveHs.lst_adjustment_c !== 0 && (
                            <span style={{ fontSize: '0.7rem', color: liveHs.lst_adjustment_c > 0 ? '#dc2626' : '#2563eb' }}>
                              ({liveHs.lst_adjustment_c > 0 ? '+' : ''}{liveHs.lst_adjustment_c.toFixed(2)})
                            </span>
                          )}
                          {(confidenceMap[hs.location_id] === 'Low' || (confidenceMap[hs.location_id] == null && hs.predicted_lst >= 44.0)) && (
                            <span
                              title="Low confidence zone: Model ensemble variance is elevated"
                              style={{
                                display: 'inline-flex',
                                alignItems: 'center',
                                gap: '3px',
                                background: '#fee2e2',
                                color: '#991b1b',
                                border: '1px solid #fca5a5',
                                borderRadius: '4px',
                                padding: '1px 5px',
                                fontSize: '0.68rem',
                                fontWeight: 700,
                              }}
                            >
                              <AlertTriangle size={10} /> Low Conf
                            </span>
                          )}
                        </div>
                      </td>
                      <td style={{ fontSize: '0.78rem', color: '#64748b' }}>
                        {hs.latitude.toFixed(4)}, {hs.longitude.toFixed(4)}
                      </td>
                      <td style={{ fontSize: '0.78rem', minWidth: '130px' }}>
                        {(() => {
                          const wr = wardMap[hs.location_id];
                          const isSelected = selectedHotspot?.location_id === hs.location_id;
                          if (!wr) {
                            // Not yet fetched — show subtle loading shimmer
                            return (
                              <span style={{ color: '#cbd5e1', display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                                {wardMapLoading ? <Loader2 size={10} style={{ animation: 'spin 1s linear infinite' }} /> : '—'}
                              </span>
                            );
                          }
                          if (wr.found) {
                            const name = wr.ward_name;
                            return (
                              <span style={{
                                display: 'inline-flex', alignItems: 'center', gap: '4px',
                                background: isSelected ? '#dbeafe' : '#f0f9ff',
                                color: isSelected ? '#1d4ed8' : '#0369a1',
                                borderRadius: '4px', padding: '2px 6px',
                                fontWeight: isSelected ? 700 : 500,
                                fontSize: '0.74rem',
                                border: isSelected ? '1px solid #93c5fd' : '1px solid #bae6fd',
                              }}>
                                <MapPin size={10} />{name}
                              </span>
                            );
                          }
                          return (
                            <span style={{ color: '#94a3b8', fontStyle: 'italic', fontSize: '0.74rem' }}>
                              Outside PMC
                            </span>
                          );
                        })()}
                      </td>
                    </tr>
                    );
                  })}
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
                <FitBoundsOnLoad hotspots={displayHotspots} />

                {/* Pan (without re-zooming) when a row or marker is clicked */}
                <PanToSelected hotspot={selectedHotspot} />

                {displayHotspots.map(hs => {
                  const liveHs = hs as LiveHotspot;
                  const rankVal = liveMode && liveHs.rank_realtime != null ? liveHs.rank_realtime : hs.rank;
                  const lstVal = liveMode && liveHs.predicted_lst_realtime != null ? liveHs.predicted_lst_realtime : hs.predicted_lst;
                  return (
                  <CircleMarker
                    key={hs.location_id}
                    center={[hs.latitude, hs.longitude]}
                    // Larger radius for selected; slightly bigger base radius (8px)
                    // so closely-clustered points remain individually distinguishable
                    radius={selectedHotspot?.location_id === hs.location_id ? 13 : 8}
                    pathOptions={{
                      color: selectedHotspot?.location_id === hs.location_id ? '#fff' : getMarkerColor(rankVal),
                      fillColor: getMarkerColor(rankVal),
                      fillOpacity: selectedHotspot?.location_id === hs.location_id ? 1.0 : 0.85,
                      weight: selectedHotspot?.location_id === hs.location_id ? 3 : 1.5,
                    }}
                    eventHandlers={{ click: () => setSelectedHotspot(hs) }}
                  >
                    <Popup>
                      <div style={{ fontSize: '0.85rem' }}>
                        <div style={{ fontWeight: 700, marginBottom: '2px' }}>Rank #{rankVal}</div>
                        <div>LST: <strong>{lstVal.toFixed(2)} °C</strong></div>
                        <div style={{ color: '#64748b', marginTop: '2px', fontSize: '0.78rem' }}>
                          {hs.latitude.toFixed(5)}, {hs.longitude.toFixed(5)}
                        </div>
                        <div style={{ color: '#64748b', fontSize: '0.78rem' }}>ID: {hs.location_id}</div>
                      </div>
                    </Popup>
                  </CircleMarker>
                  );
                })}
              </MapContainer>
            </div>

            {/* Detail panel: ward + SHAP explanation for selected hotspot */}
            {selectedHotspot && (
              <div className={styles.card} style={{ marginTop: '1.5rem' }}>
                {/* ── Hotspot detail header ── */}
                <div className={styles.cardHeader} style={{ flexWrap: 'wrap', gap: '0.5rem' }}>
                  <Search size={18} color="#eab308" />
                  <h3 style={{ flex: 1 }}>Pixel Explanation — Location {selectedHotspot.location_id} (Rank #{selectedHotspot.rank})</h3>
                </div>

                {/* ── Ward name badge strip ── */}
                <div style={{
                  display: 'flex', alignItems: 'center', gap: '0.75rem',
                  padding: '0.5rem 0.75rem 0.75rem',
                  borderBottom: '1px solid #f1f5f9',
                  flexWrap: 'wrap',
                  fontSize: '0.82rem',
                  color: '#475569',
                }}>
                  <span>
                    <strong>LST:</strong> {selectedHotspot.predicted_lst.toFixed(2)} °C
                  </span>
                  <span>
                    <strong>Coords:</strong> {selectedHotspot.latitude.toFixed(5)}, {selectedHotspot.longitude.toFixed(5)}
                  </span>
                  <span style={{ display: 'flex', alignItems: 'center', gap: '5px' }}>
                    <strong>Ward:</strong>
                    {wardLoading ? (
                      <span style={{ color: '#94a3b8', display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                        <Loader2 size={13} style={{ animation: 'spin 1s linear infinite' }} /> Locating ward…
                      </span>
                    ) : wardResult?.found ? (
                      <span style={{
                        display: 'inline-flex', alignItems: 'center', gap: '5px',
                        background: 'linear-gradient(135deg, #dbeafe 0%, #ede9fe 100%)',
                        color: '#1d4ed8',
                        border: '1px solid #bfdbfe',
                        borderRadius: '6px',
                        padding: '3px 10px',
                        fontWeight: 700,
                        fontSize: '0.82rem',
                        letterSpacing: '0.01em',
                      }}>
                        <MapPin size={12} color="#6366f1" />
                        {wardResult.ward_name}
                      </span>
                    ) : (
                      <span style={{
                        color: '#94a3b8', fontStyle: 'italic', fontSize: '0.78rem',
                        background: '#f8fafc', border: '1px solid #e2e8f0',
                        borderRadius: '6px', padding: '2px 8px',
                      }}>
                        Outside PMC ward boundaries
                      </span>
                    )}
                  </span>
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
