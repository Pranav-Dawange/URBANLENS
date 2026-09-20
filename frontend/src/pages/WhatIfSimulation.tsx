import { useState, useEffect, useCallback, Component, type ReactNode } from 'react';
import { Loader2, Beaker, Leaf, Building2, Calculator, AlertTriangle, RefreshCw } from 'lucide-react';
import { getWards, getWardsGeoJson, getNearest, simulate, type SimulationResult } from '../api/api';
import { useApi } from '../hooks/useApi';
import * as turf from '@turf/turf';
import styles from './Page.module.css';

// ---------------------------------------------------------------------------
// Error boundary — catches any render-time crash in this page so the app
// never goes entirely blank.  A friendly error card is shown instead.
// ---------------------------------------------------------------------------
interface EBState { hasError: boolean; message: string }
class SimErrorBoundary extends Component<{ children: ReactNode }, EBState> {
  state: EBState = { hasError: false, message: '' };
  static getDerivedStateFromError(err: Error): EBState {
    return { hasError: true, message: err.message };
  }
  render() {
    if (this.state.hasError) {
      return (
        <div style={{ padding: '2rem', textAlign: 'center' }}>
          <AlertTriangle size={40} color="#ef4444" style={{ marginBottom: '1rem' }} />
          <h2 style={{ color: '#ef4444', marginBottom: '0.5rem' }}>Simulation Page Error</h2>
          <p style={{ color: '#64748b', marginBottom: '1.5rem' }}>{this.state.message}</p>
          <button
            style={{ padding: '0.5rem 1.25rem', background: '#3b82f6', color: '#fff', border: 'none', borderRadius: '8px', cursor: 'pointer' }}
            onClick={() => this.setState({ hasError: false, message: '' })}
          >
            <RefreshCw size={14} style={{ display: 'inline', marginRight: '6px' }} />
            Try Again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}


function cleanWardName(name: string): string {
  return name.replace(/^Admin Ward \d+\s*/i, '').replace(/^- /, '');
}

export default function WhatIfSimulation() {
  const [selectedWardId, setSelectedWardId] = useState<string>('');
  
  // Wards list for dropdown
  const { data: wardsData, loading: wardsLoading, error: wardsError, execute: fetchWards } = useApi(useCallback(getWards, []));
  
  // GeoJSON to compute centroids
  const { data: geoData, execute: fetchGeo } = useApi(useCallback(getWardsGeoJson, []));

  // Simulation State
  const [ndviDelta, setNdviDelta] = useState<number>(0);
  const [ndbiDelta, setNdbiDelta] = useState<number>(0);
  const [simResult, setSimResult] = useState<SimulationResult | null>(null);
  const [simLoading, setSimLoading] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);
  const [nearestLocId, setNearestLocId] = useState<number | null>(null);

  useEffect(() => {
    fetchWards();
    fetchGeo();
  }, [fetchWards, fetchGeo]);

  // When ward changes, find the nearest pixel for simulation
  useEffect(() => {
    async function resolveLocation() {
      setSimResult(null);
      setNearestLocId(null);
      setSimError(null);
      setNdviDelta(0);
      setNdbiDelta(0);

      if (!selectedWardId || !geoData) return;

      const feature = geoData.features.find(f => f.properties.ward_id === selectedWardId);
      if (!feature) return;

      try {
        const centroid = turf.centroid(feature as any);
        const [lon, lat] = centroid.geometry.coordinates;
        const nearest = await getNearest(lon, lat);
        setNearestLocId(nearest.location_id);
      } catch (err) {
        setSimError(err instanceof Error ? err.message : 'Failed to resolve location for simulation');
      }
    }
    
    resolveLocation();
  }, [selectedWardId, geoData]);

  const handleSimulate = async () => {
    if (nearestLocId === null) return;
    
    setSimLoading(true);
    setSimError(null);
    try {
      const changes: Record<string, number> = {};
      if (ndviDelta !== 0) changes['NDVI'] = ndviDelta;
      if (ndbiDelta !== 0) changes['NDBI'] = ndbiDelta;

      if (Object.keys(changes).length === 0) {
        throw new Error("Please adjust at least one parameter before simulating.");
      }

      const res = await simulate({
        location_id: nearestLocId,
        changes
      });

      // Guard: if backend ever returns an unexpected shape, surface it clearly
      if (typeof res.baseline_LST_C !== 'number' || typeof res.simulated_LST_C !== 'number') {
        throw new Error('Unexpected response from /simulate — missing LST values.');
      }

      setSimResult(res);
    } catch (err: unknown) {
      let message = 'Simulation failed';
      if (err instanceof Error) {
        message = err.message;
      } else if (typeof err === 'object' && err !== null && 'response' in err) {
        // Axios error — extract backend detail message
        const axErr = err as { response?: { data?: { detail?: string }; status?: number } };
        message = axErr.response?.data?.detail ?? `Backend error ${axErr.response?.status ?? ''}`.trim();
      }
      setSimError(message);
    } finally {
      setSimLoading(false);
    }
  };


  return (
    <SimErrorBoundary>
    <div className={styles.pageWrap}>
      <header className={styles.pageHeader}>
        <h1>What-If Simulation</h1>
        <p>Model the thermal impact of urban interventions using the Random Forest backend.</p>
        <div className={styles.alert} style={{ marginTop: '0.75rem', display: 'inline-block' }}>
          <AlertTriangle size={14} style={{ display: 'inline', marginRight: '4px' }} />
          <strong>Disclaimer:</strong> This is a model-based projection, not a guaranteed real-world outcome.
        </div>
      </header>

      <div className={styles.simLayout}>
        {/* Left Column: Controls */}
        <div className={styles.simControlsColumn}>
          <section className={styles.card}>
            <div className={styles.cardHeader}>
              <Beaker size={20} color="#3b82f6" />
              <h2>Scenario Configuration</h2>
            </div>
            
            <div style={{ marginBottom: '1.5rem', marginTop: '1rem' }}>
              <label htmlFor="ward-select" className={styles.label} style={{ display: 'block', marginBottom: '0.5rem' }}>
                1. Select Target Ward
              </label>
              {wardsLoading ? (
                <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Loading wards...</div>
              ) : wardsError ? (
                <div className={styles.errorState}>Failed to load wards: {wardsError}</div>
              ) : (
                <select 
                  id="ward-select" 
                  className={styles.select}
                  value={selectedWardId}
                  onChange={(e) => setSelectedWardId(e.target.value)}
                  style={{ width: '100%' }}
                >
                  <option value="">-- Select a Ward --</option>
                  {wardsData?.map(w => (
                    <option key={w.ward_id} value={w.ward_id}>
                      {cleanWardName(w.ward_name)}
                    </option>
                  ))}
                </select>
              )}
            </div>

            {nearestLocId !== null && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '1.5rem' }}>
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '0.5rem' }}>
                    <label className={styles.label} style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                      <Leaf size={16} color="#16a34a" /> Change in NDVI (Vegetation)
                    </label>
                    <strong style={{ color: ndviDelta > 0 ? '#16a34a' : (ndviDelta < 0 ? '#ef4444' : '#64748b') }}>
                      {ndviDelta > 0 ? '+' : ''}{ndviDelta.toFixed(2)}
                    </strong>
                  </div>
                  <input
                    type="range"
                    min="-0.50"
                    max="0.50"
                    step="0.05"
                    value={ndviDelta}
                    onChange={(e) => setNdviDelta(parseFloat(e.target.value))}
                    className={styles.rangeSlider}
                  />
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.75rem', color: '#64748b', marginTop: '0.25rem' }}>
                    <span>-0.50 (Deforestation)</span>
                    <span>0.00</span>
                    <span>+0.50 (Afforestation)</span>
                  </div>
                </div>

                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: '0.5rem' }}>
                    <label className={styles.label} style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                      <Building2 size={16} color="#0284c7" /> Change in NDBI (Built-up)
                    </label>
                    <strong style={{ color: ndbiDelta > 0 ? '#ef4444' : (ndbiDelta < 0 ? '#16a34a' : '#64748b') }}>
                      {ndbiDelta > 0 ? '+' : ''}{ndbiDelta.toFixed(2)}
                    </strong>
                  </div>
                  <input
                    type="range"
                    min="-0.50"
                    max="0.50"
                    step="0.05"
                    value={ndbiDelta}
                    onChange={(e) => setNdbiDelta(parseFloat(e.target.value))}
                    className={styles.rangeSlider}
                  />
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.75rem', color: '#64748b', marginTop: '0.25rem' }}>
                    <span>-0.50 (Demolition)</span>
                    <span>0.00</span>
                    <span>+0.50 (New Construction)</span>
                  </div>
                </div>

                <button 
                  className={styles.btnPrimary} 
                  onClick={handleSimulate}
                  disabled={simLoading}
                  style={{ marginTop: '0.5rem', height: '44px' }}
                >
                  {simLoading ? <><Loader2 size={18} className={styles.spin} /> Running Backend Simulation...</> : <><Calculator size={18} /> Run Simulation</>}
                </button>

                {simError && (
                  <div className={styles.errorState}>{simError}</div>
                )}
              </div>
            )}
          </section>
        </div>

        {/* Right Column: Results */}
        <div className={styles.simResultsColumn}>
          <section className={styles.card} style={{ minHeight: '100%' }}>
            <div className={styles.cardHeader}>
              <Calculator size={20} color="#8b5cf6" />
              <h2>Simulation Results</h2>
            </div>

            {!selectedWardId ? (
              <div className={styles.emptyStateWrap}>
                <p>Select a ward to begin simulation.</p>
              </div>
            ) : !simResult && !simLoading ? (
              <div className={styles.emptyStateWrap}>
                <p>Configure scenario parameters and click <strong>Run Simulation</strong> to see projected impacts.</p>
              </div>
            ) : simLoading ? (
              <div className={styles.emptyStateWrap}>
                <Loader2 size={32} className={styles.spin} color="#8b5cf6" style={{ marginBottom: '1rem' }} />
                <p>Computing scenario...</p>
              </div>
            ) : simResult ? (
              <div className={styles.simResultsData}>
                
                <div className={styles.simResultsGrid}>
                  <div className={styles.simResultBox}>
                    <div className={styles.simResultLabel}>Baseline LST</div>
                    <div className={styles.simResultValue} style={{ color: '#475569' }}>
                      {simResult.baseline_LST_C.toFixed(2)} °C
                    </div>
                  </div>
                  
                  <div className={styles.simResultBox}>
                    <div className={styles.simResultLabel}>Simulated LST</div>
                    <div className={styles.simResultValue} style={{ color: '#0f172a' }}>
                      {simResult.simulated_LST_C.toFixed(2)} °C
                    </div>
                  </div>
                </div>

                <div className={styles.simDeltaBox} style={{ background: simResult.change_C > 0 ? '#fef2f2' : (simResult.change_C < 0 ? '#ecfdf5' : '#f8fafc'), borderColor: simResult.change_C > 0 ? '#fecaca' : (simResult.change_C < 0 ? '#a7f3d0' : '#e2e8f0') }}>
                  <div className={styles.simResultLabel}>Net Change in LST</div>
                  <div className={styles.simResultValue} style={{ color: simResult.change_C > 0 ? '#dc2626' : (simResult.change_C < 0 ? '#059669' : '#64748b'), fontSize: '2rem' }}>
                    {simResult.change_C > 0 ? '+' : ''}{simResult.change_C.toFixed(2)} °C
                  </div>
                  <div style={{ fontSize: '0.85rem', color: '#64748b', marginTop: '0.5rem' }}>
                    {simResult.change_C > 0 ? 'Warming Effect projected' : (simResult.change_C < 0 ? 'Cooling Effect projected' : 'No significant thermal change projected')}
                  </div>
                </div>

                {/* Changes applied — null-safe guard prevents crash if key is missing */}
                {simResult.changes && Object.keys(simResult.changes).length > 0 && (
                  <div style={{ marginTop: '2rem' }}>
                    <h4 style={{ fontSize: '0.95rem', fontWeight: 600, color: '#334155', marginBottom: '0.75rem' }}>Changes Applied (deltas):</h4>
                    <ul style={{ listStyleType: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
                      {Object.entries(simResult.changes).map(([key, val]) => (
                        <li key={key} style={{ display: 'flex', justifyContent: 'space-between', padding: '0.5rem', background: '#f1f5f9', borderRadius: '6px', fontSize: '0.85rem' }}>
                          <span>{key}</span>
                          <strong style={{ color: (val as number) > 0 ? '#16a34a' : '#ef4444' }}>{(val as number) > 0 ? '+' : ''}{(val as number).toFixed(2)}</strong>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* SHAP top contributors (backend returns these when explainer is available) */}
                {simResult.top_contributors_after_change && simResult.top_contributors_after_change.length > 0 && (
                  <div style={{ marginTop: '2rem' }}>
                    <h4 style={{ fontSize: '0.95rem', fontWeight: 600, color: '#334155', marginBottom: '0.75rem' }}>Top Feature Contributions (after change):</h4>
                    <ul style={{ listStyleType: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
                      {simResult.top_contributors_after_change.map(({ feature, contribution }) => (
                        <li key={feature} style={{ display: 'flex', justifyContent: 'space-between', padding: '0.4rem 0.5rem', background: '#f8fafc', borderRadius: '6px', fontSize: '0.82rem' }}>
                          <span style={{ color: '#475569' }}>{feature}</span>
                          <strong style={{ color: contribution > 0 ? '#dc2626' : '#059669' }}>
                            {contribution > 0 ? '+' : ''}{contribution.toFixed(3)}
                          </strong>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

              </div>
            ) : null}
          </section>
        </div>
      </div>
    </div>
    </SimErrorBoundary>
  );
}

