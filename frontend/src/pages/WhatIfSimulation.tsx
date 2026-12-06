import { useState, useEffect, useCallback, useRef, Component, type ReactNode } from 'react';
import { Loader2, Beaker, Leaf, Building2, Calculator, RefreshCw, AlertTriangle } from 'lucide-react';
import { getWards, getNearest, simulate, type SimulationResult } from '../api/api';
import { useApi } from '../hooks/useApi';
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

// Maps raw ML feature names → plain English labels + description for admins
const FEATURE_LABELS: Record<string, { label: string; description: string }> = {
  NDBI_nbhd16_mean:   { label: 'Concrete & Buildings (local area)',   description: 'How much concrete and built-up surface is in the surrounding area — more concrete = more heat retained' },
  NDBI_wnbhd_mean:    { label: 'Concrete & Buildings (wider area)',   description: 'Built-up intensity across a wider neighbourhood radius' },
  NDBI_nbhd16_std:    { label: 'Building Density Variation',          description: 'How unevenly buildings and open spaces are distributed across the area' },
  NDVI_nbhd16_mean:   { label: 'Green Cover (local area)',            description: 'Average vegetation/tree cover nearby — more green = cooler temperatures' },
  NDVI_wnbhd_mean:    { label: 'Green Cover (wider area)',            description: 'Vegetation density across a wider neighbourhood' },
  NDWI_nbhd16_mean:   { label: 'Water Bodies Nearby',                 description: 'Presence of water (rivers, lakes, ponds) which cool surrounding air' },
  LC_30:              { label: 'Land Use Type',                       description: 'Dominant land cover category (urban, vegetation, water, bare soil)' },
  dist_from_center:   { label: 'Distance from City Centre',           description: 'How far the area is from Pune\'s city centre — closer areas tend to be denser and hotter' },
  Elevation:          { label: 'Terrain Elevation',                   description: 'Height above sea level — higher elevation is generally cooler' },
  Built_minus_Green:  { label: 'Concrete vs. Green Balance',          description: 'Net difference between built-up areas and green cover — higher means more concrete than trees' },
  population:         { label: 'Population Density',                  description: 'How many people live per unit area — denser areas generate more heat' },
  slope:              { label: 'Terrain Slope',                       description: 'Steepness of the terrain which affects airflow and heat trapping' },
  NDVI:               { label: 'Green Cover / Tree Canopy',          description: 'Normalized Difference Vegetation Index — vegetation cooling delta' },
  NDBI:               { label: 'Built-up / Concrete Surface',         description: 'Normalized Difference Built-up Index — built surface delta' },
};

function getFriendlyFeature(raw: string): { label: string; description: string } {
  if (FEATURE_LABELS[raw]) return FEATURE_LABELS[raw];
  const cleaned = raw.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
  return { label: cleaned, description: raw };
}


export default function WhatIfSimulation() {
  const [selectedWardId, setSelectedWardId] = useState<string>('');
  
  // Wards list for dropdown
  const { data: wardsData, loading: wardsLoading, error: wardsError, execute: fetchWards } = useApi(useCallback(getWards, []));

  // Simulation State
  const [ndviDelta, setNdviDelta] = useState<number>(0);
  const [ndbiDelta, setNdbiDelta] = useState<number>(0);
  const [simResult, setSimResult] = useState<SimulationResult | null>(null);
  const [simLoading, setSimLoading] = useState(false);
  const [simError, setSimError] = useState<string | null>(null);
  const [nearestLocId, setNearestLocId] = useState<number | null>(null);
  const simSeqRef = useRef(0);

  useEffect(() => {
    fetchWards();
  }, [fetchWards]);

  // When ward changes, find the nearest pixel for simulation.
  // Uses pre-computed centroid_lon/centroid_lat from /wards API (DB-side).
  // Falls back to a Pune PMC centroid if the ward's centroid is somehow absent.
  useEffect(() => {
    let cancelled = false;
    async function resolveLocation() {
      simSeqRef.current += 1;
      setSimResult(null);
      setNearestLocId(null);
      setSimError(null);
      setNdviDelta(0);
      setNdbiDelta(0);

      if (!selectedWardId || !wardsData) return;

      const ward = wardsData.find(w => w.ward_id === selectedWardId);
      if (!ward) return;

      // Use DB-side centroid (populated by add_ward_centroids.py)
      const lon = ward.centroid_lon ?? 73.8567;
      const lat = ward.centroid_lat ?? 18.5204;

      try {
        const nearest = await getNearest(lon, lat);
        if (!cancelled) {
          setNearestLocId(nearest.location_id);
        }
      } catch (err) {
        if (!cancelled) {
          setSimError(err instanceof Error ? err.message : 'Failed to resolve location for simulation');
        }
      }
    }
    
    resolveLocation();
    return () => { cancelled = true; };
  }, [selectedWardId, wardsData]);

  const handleSimulate = async () => {
    if (nearestLocId === null) return;

    const reqId = ++simSeqRef.current;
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

      if (reqId !== simSeqRef.current) return;

      // Guard: if backend ever returns an unexpected shape, surface it clearly
      if (typeof res.baseline_LST_C !== 'number' || typeof res.simulated_LST_C !== 'number') {
        throw new Error('Unexpected response from /simulate — missing LST values.');
      }

      setSimResult(res);
    } catch (err: unknown) {
      if (reqId !== simSeqRef.current) return;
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
      if (reqId === simSeqRef.current) {
        setSimLoading(false);
      }
    }
  };


  return (
    <SimErrorBoundary>
    <div className={styles.pageWrap}>
      <header className={styles.pageHeader}>
        <h1>What-If Simulation</h1>
        <p>Model the thermal impact of urban interventions using the Random Forest backend.</p>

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

                {(Math.abs(ndviDelta - (simResult.changes?.NDVI ?? 0)) > 1e-6 ||
                  Math.abs(ndbiDelta - (simResult.changes?.NDBI ?? 0)) > 1e-6) && (
                  <div style={{
                    background: '#fffbeb',
                    border: '1px solid #fcd34d',
                    color: '#92400e',
                    borderRadius: '8px',
                    padding: '0.6rem 0.85rem',
                    fontSize: '0.8rem',
                    fontWeight: 500,
                  }}>
                    Slider selection changed ({ndviDelta >= 0 ? '+' : ''}{ndviDelta.toFixed(2)} NDVI, {ndbiDelta >= 0 ? '+' : ''}{ndbiDelta.toFixed(2)} NDBI). Click <strong>Run Simulation</strong> to evaluate the latest parameters.
                  </div>
                )}

                <div className={styles.simResultsGrid}>
                  <div className={styles.simResultBox}>
                    <div className={styles.simResultLabel}>Baseline LST</div>
                    <div className={styles.simResultValue} style={{ color: '#475569' }} title={`Exact: ${simResult.baseline_LST_C.toFixed(4)} °C`}>
                      {simResult.baseline_LST_C.toFixed(2)} °C
                    </div>
                  </div>
                  
                  <div className={styles.simResultBox}>
                    <div className={styles.simResultLabel}>Simulated LST</div>
                    <div className={styles.simResultValue} style={{ color: '#0f172a' }} title={`Exact: ${simResult.simulated_LST_C.toFixed(4)} °C`}>
                      {simResult.simulated_LST_C.toFixed(2)} °C
                    </div>
                  </div>
                </div>

                <div className={styles.simDeltaBox} style={{ background: simResult.change_C > 0 ? '#fef2f2' : (simResult.change_C < 0 ? '#ecfdf5' : '#f8fafc'), borderColor: simResult.change_C > 0 ? '#fecaca' : (simResult.change_C < 0 ? '#a7f3d0' : '#e2e8f0') }}>
                  <div className={styles.simResultLabel}>Predicted Temperature Change (Ensemble Mean)</div>
                  <div className={styles.simResultValue} style={{ color: simResult.change_C > 0 ? '#dc2626' : (simResult.change_C < 0 ? '#059669' : '#64748b'), fontSize: '2rem' }} title={`Exact: ${simResult.change_C.toFixed(4)} °C`}>
                    {simResult.change_C > 0 ? '+' : ''}{simResult.change_C.toFixed(2)} °C
                  </div>
                  <div style={{ fontSize: '0.85rem', color: '#475569', marginTop: '0.45rem', fontWeight: 500 }}>
                    {simResult.change_C <= -0.1
                      ? `Cooling Effect projected (${Math.abs(simResult.change_C).toFixed(2)} °C reduction in surface temperature)`
                      : simResult.change_C < 0
                      ? 'Minor Cooling Effect projected (near-neutral thermal shift)'
                      : simResult.change_C >= 0.1
                      ? `Warming Effect projected (+${simResult.change_C.toFixed(2)} °C increase in surface temperature)`
                      : simResult.change_C > 0
                      ? 'Minor Warming Effect projected (near-neutral thermal shift)'
                      : 'No net thermal change projected'}
                  </div>
                </div>

                {/* Changes applied — null-safe guard prevents crash if key is missing */}
                {simResult.changes && Object.keys(simResult.changes).length > 0 && (
                  <div style={{ marginTop: '2rem' }}>
                    <h4 style={{ fontSize: '0.95rem', fontWeight: 600, color: '#334155', marginBottom: '0.75rem' }}>Changes Applied (deltas):</h4>
                    <ul style={{ listStyleType: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
                      {Object.entries(simResult.changes).map(([key, val]) => {
                        const { label, description } = getFriendlyFeature(key);
                        const deltaVal = val as number;
                        return (
                          <li key={key} title={description} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '0.5rem 0.75rem', background: '#f1f5f9', borderRadius: '6px', fontSize: '0.85rem' }}>
                            <span style={{ color: '#334155' }}>
                              {label}
                              <span style={{ marginLeft: '6px', fontSize: '0.72rem', color: '#94a3b8', cursor: 'help' }} title={description}>ⓘ</span>
                            </span>
                            <strong style={{ color: deltaVal > 0 ? '#16a34a' : (deltaVal < 0 ? '#ef4444' : '#64748b') }}>
                              {deltaVal > 0 ? '+' : ''}{deltaVal.toFixed(2)}
                            </strong>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                )}

                {/* SHAP top contributors (backend returns these when explainer is available) */}
                {simResult.top_contributors_after_change && simResult.top_contributors_after_change.length > 0 && (
                  <div style={{ marginTop: '2rem' }}>
                    <h4 style={{ fontSize: '0.95rem', fontWeight: 600, color: '#334155', marginBottom: '0.45rem' }}>Top Factors Driving Simulated Temperature:</h4>
                    <p style={{ fontSize: '0.78rem', color: '#64748b', marginBottom: '0.65rem' }}>
                      Red = warming effect &nbsp;|&nbsp; Green = cooling relief
                    </p>
                    <ul style={{ listStyleType: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
                      {simResult.top_contributors_after_change.map(({ feature, contribution }) => {
                        const { label, description } = getFriendlyFeature(feature);
                        const isWarming = contribution > 0;
                        return (
                          <li key={feature} title={description} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '0.5rem 0.75rem', background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: '6px', fontSize: '0.82rem' }}>
                            <span style={{ color: '#334155' }}>
                              {label}
                              <span style={{ marginLeft: '6px', fontSize: '0.72rem', color: '#94a3b8', cursor: 'help' }} title={description}>ⓘ</span>
                            </span>
                            <strong style={{ color: isWarming ? '#dc2626' : '#059669', whiteSpace: 'nowrap' }}>
                              {isWarming ? '▲ +' : '▼ '}{contribution.toFixed(3)} °C
                            </strong>
                          </li>
                        );
                      })}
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

