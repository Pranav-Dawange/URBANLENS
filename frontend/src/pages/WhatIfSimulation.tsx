import { useState, useEffect, useCallback, useRef, Component, type ReactNode } from 'react';
import {
  LoaderCircle,
  SlidersHorizontal,
  Leaf,
  Building2,
  FlaskConical,
  RefreshCw,
  CircleAlert,
  ChartNoAxesCombined,
  MapPin,
  Snowflake,
  Flame,
  BrainCircuit,
  Info,
} from 'lucide-react';
import { ICON_SIZES, ICON_STROKE, ICON_COLORS, IconBadge } from '../components/IconSystem';
import { getWards, getNearest, simulate, type SimulationResult } from '../api/api';
import { useApi } from '../hooks/useApi';
import styles from './WhatIfSimulation.module.css';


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
        <div style={{ padding: '2rem', textAlign: 'center', background: '#080F1E', minHeight: 'calc(100vh - 52px)', color: '#F1F5F9' }}>
          <CircleAlert size={40} strokeWidth={ICON_STROKE} color={ICON_COLORS.red} style={{ marginBottom: '1rem' }} />
          <h2 style={{ color: '#F87171', marginBottom: '0.5rem' }}>Simulation Page Error</h2>
          <p style={{ color: '#94A3B8', marginBottom: '1.5rem' }}>{this.state.message}</p>
          <button
            style={{ padding: '0.5rem 1.25rem', background: '#5EEAD4', color: '#042F2E', fontWeight: 700, border: 'none', borderRadius: '6px', cursor: 'pointer' }}
            onClick={() => this.setState({ hasError: false, message: '' })}
          >
            <RefreshCw size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} style={{ display: 'inline', marginRight: '6px' }} />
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
        <h1>What-If Scenario Tool</h1>
        <p>Model the thermal impact of urban interventions using the Random Forest backend.</p>
      </header>

      <div className={styles.simLayout}>
        {/* Left Column: Controls */}
        <div className={styles.simControlsColumn}>
          <section className={styles.card}>
            <div className={styles.cardHeader}>
              <IconBadge tone="cyan" variant="heading">
                <SlidersHorizontal size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
              </IconBadge>
              <h2>Scenario Configuration</h2>
            </div>
            
            <div className={styles.fieldBlock}>
              <label htmlFor="ward-select" className={styles.label} style={{ display: 'inline-flex', alignItems: 'center', gap: '0.35rem' }}>
                <MapPin size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} />
                <span>1. Select Target Ward</span>
              </label>
              {wardsLoading ? (
                <div className={styles.loadingState}><LoaderCircle size={ICON_SIZES.md} strokeWidth={ICON_STROKE} className={styles.spin} /> Loading wards...</div>
              ) : wardsError ? (
                <div className={styles.errorState}>Failed to load wards: {wardsError}</div>
              ) : (
                <select 
                  id="ward-select" 
                  className={styles.select}
                  value={selectedWardId}
                  onChange={(e) => setSelectedWardId(e.target.value)}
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
              <div className={styles.slidersStack}>
                {/* B. NDVI Slider */}
                <div className={styles.sliderCard}>
                  <div className={styles.sliderTopRow}>
                    <label className={styles.sliderLabel}>
                      <Leaf size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.green} /> Change in NDVI (Vegetation)
                    </label>
                    <span
                      className={styles.sliderDeltaVal}
                      style={{ color: ndviDelta > 0 ? '#34D399' : (ndviDelta < 0 ? '#F87171' : '#94A3B8') }}
                    >
                      {ndviDelta > 0 ? '+' : ''}{ndviDelta.toFixed(2)}
                    </span>
                  </div>
                  <input
                    type="range"
                    min="-0.50"
                    max="0.50"
                    step="0.05"
                    value={ndviDelta}
                    onChange={(e) => setNdviDelta(parseFloat(e.target.value))}
                    className={`${styles.rangeSlider} ${styles.rangeSliderNdvi}`}
                  />
                  <div className={styles.sliderBounds}>
                    <span>-0.50 (Deforestation)</span>
                    <span>0.00</span>
                    <span>+0.50 (Afforestation)</span>
                  </div>
                </div>

                {/* C. NDBI Slider */}
                <div className={styles.sliderCard}>
                  <div className={styles.sliderTopRow}>
                    <label className={styles.sliderLabel}>
                      <Building2 size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.orange} /> Change in NDBI (Built-up)
                    </label>
                    <span
                      className={styles.sliderDeltaVal}
                      style={{ color: ndbiDelta > 0 ? '#F87171' : (ndbiDelta < 0 ? '#34D399' : '#94A3B8') }}
                    >
                      {ndbiDelta > 0 ? '+' : ''}{ndbiDelta.toFixed(2)}
                    </span>
                  </div>
                  <input
                    type="range"
                    min="-0.50"
                    max="0.50"
                    step="0.05"
                    value={ndbiDelta}
                    onChange={(e) => setNdbiDelta(parseFloat(e.target.value))}
                    className={`${styles.rangeSlider} ${styles.rangeSliderNdbi}`}
                  />
                  <div className={styles.sliderBounds}>
                    <span>-0.50 (Demolition)</span>
                    <span>0.00</span>
                    <span>+0.50 (New Construction)</span>
                  </div>
                </div>

                <button 
                  className={styles.btnPrimary} 
                  onClick={handleSimulate}
                  disabled={simLoading}
                >
                  {simLoading ? (
                    <>
                      <LoaderCircle size={ICON_SIZES.md} strokeWidth={ICON_STROKE} className={styles.spin} /> Running Backend Simulation...
                    </>
                  ) : (
                    <>
                      <FlaskConical size={ICON_SIZES.md} strokeWidth={ICON_STROKE} /> Run Simulation
                    </>
                  )}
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
          <section className={styles.card}>
            <div className={styles.cardHeader}>
              <IconBadge tone="teal" variant="heading">
                <ChartNoAxesCombined size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
              </IconBadge>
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
                <LoaderCircle size={ICON_SIZES.empty} strokeWidth={ICON_STROKE} className={styles.spin} color={ICON_COLORS.cyan} />
                <p>Computing scenario...</p>
              </div>
            ) : simResult ? (() => {
              const minVal = Math.min(simResult.baseline_LST_C, simResult.simulated_LST_C);
              const maxVal = Math.max(simResult.baseline_LST_C, simResult.simulated_LST_C);
              const rangeMin = Math.max(0, Math.floor((minVal - 10) / 5) * 5);
              const rangeMax = Math.max(rangeMin + 10, Math.ceil((maxVal + 4) / 2) * 2);
              const span = rangeMax - rangeMin || 1;
              const basePct = Math.max(4, Math.min(100, ((simResult.baseline_LST_C - rangeMin) / span) * 100));
              const simPct = Math.max(4, Math.min(100, ((simResult.simulated_LST_C - rangeMin) / span) * 100));
              const isWarmingDelta = simResult.change_C > 0;
              const isCoolingDelta = simResult.change_C < 0;

              return (
              <div className={styles.simResultsData}>

                {(Math.abs(ndviDelta - (simResult.changes?.NDVI ?? 0)) > 1e-6 ||
                  Math.abs(ndbiDelta - (simResult.changes?.NDBI ?? 0)) > 1e-6) && (
                  <div className={styles.staleBanner}>
                    Slider selection changed ({ndviDelta >= 0 ? '+' : ''}{ndviDelta.toFixed(2)} NDVI, {ndbiDelta >= 0 ? '+' : ''}{ndbiDelta.toFixed(2)} NDBI). Click <strong>Run Simulation</strong> to evaluate the latest parameters.
                  </div>
                )}

                {/* Section A: Baseline & Simulated LST */}
                <div className={styles.simResultsGrid}>
                  <div className={styles.simResultBox}>
                    <div className={styles.simResultLabel}>Baseline LST</div>
                    <div className={styles.simResultValue} title={`Exact: ${simResult.baseline_LST_C.toFixed(4)} °C`}>
                      {simResult.baseline_LST_C.toFixed(2)} °C
                    </div>
                  </div>
                  
                  <div className={styles.simResultBox}>
                    <div className={styles.simResultLabel}>Simulated LST</div>
                    <div
                      className={styles.simResultValue}
                      style={{ color: isWarmingDelta ? '#FB923C' : (isCoolingDelta ? '#34D399' : '#F1F5F9') }}
                      title={`Exact: ${simResult.simulated_LST_C.toFixed(4)} °C`}
                    >
                      {simResult.simulated_LST_C.toFixed(2)} °C
                    </div>
                  </div>
                </div>

                {/* Section B: Predicted Temperature Change (Ensemble Mean) */}
                <div
                  className={`${styles.simDeltaBox} ${
                    isWarmingDelta ? styles.simDeltaWarming : (isCoolingDelta ? styles.simDeltaCooling : '')
                  }`}
                >
                  <div className={styles.simResultLabel}>Predicted Temperature Change (Ensemble Mean)</div>
                  <div
                    className={styles.simDeltaValue}
                    style={{
                      color: isWarmingDelta ? '#F87171' : (isCoolingDelta ? '#34D399' : '#94A3B8'),
                      display: 'inline-flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: '0.5rem',
                    }}
                    title={`Exact: ${simResult.change_C.toFixed(4)} °C`}
                  >
                    {isCoolingDelta ? (
                      <Snowflake size={ICON_SIZES.xl} strokeWidth={ICON_STROKE} color={ICON_COLORS.teal} />
                    ) : isWarmingDelta ? (
                      <Flame size={ICON_SIZES.xl} strokeWidth={ICON_STROKE} color={ICON_COLORS.red} />
                    ) : null}
                    <span>{simResult.change_C > 0 ? '+' : ''}{simResult.change_C.toFixed(2)} °C</span>
                  </div>
                  <div className={styles.simDeltaExplain}>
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

                {/* Section C: Surface Temperature Comparison Bars */}
                <div className={styles.comparisonCard}>
                  <div className={styles.comparisonHeader}>
                    <span className={styles.comparisonTitle}>Surface Temperature Comparison</span>
                    <span className={styles.comparisonRange}>
                      RANGE: {rangeMin} °C - {rangeMax} °C
                    </span>
                  </div>
                  <div className={styles.comparisonRow}>
                    <span className={styles.comparisonLabel}>Baseline</span>
                    <div className={styles.comparisonTrack}>
                      <div
                        className={styles.comparisonFill}
                        style={{ width: `${basePct}%`, background: '#7DD3FC' }}
                      />
                    </div>
                    <span className={styles.comparisonVal}>{simResult.baseline_LST_C.toFixed(2)} °C</span>
                  </div>
                  <div className={styles.comparisonRow}>
                    <span className={styles.comparisonLabel}>Simulated</span>
                    <div className={styles.comparisonTrack}>
                      <div
                        className={styles.comparisonFill}
                        style={{
                          width: `${simPct}%`,
                          background: isWarmingDelta ? '#F87171' : (isCoolingDelta ? '#34D399' : '#94A3B8'),
                        }}
                      />
                    </div>
                    <span className={styles.comparisonVal}>{simResult.simulated_LST_C.toFixed(2)} °C</span>
                  </div>
                </div>

                {/* Section D: Changes applied — null-safe guard prevents crash if key is missing */}
                {simResult.changes && Object.keys(simResult.changes).length > 0 && (
                  <div className={styles.subSection}>
                    <h4 className={styles.subSectionTitle}>Changes Applied (deltas):</h4>
                    <ul className={styles.deltaList}>
                      {Object.entries(simResult.changes).map(([key, val]) => {
                        const { label, description } = getFriendlyFeature(key);
                        const deltaVal = val as number;
                        const deltaColor =
                          key === 'NDBI'
                            ? (deltaVal > 0 ? '#F87171' : (deltaVal < 0 ? '#34D399' : '#94A3B8'))
                            : (deltaVal > 0 ? '#34D399' : (deltaVal < 0 ? '#F87171' : '#94A3B8'));
                        return (
                          <li key={key} title={description} className={styles.rowItem}>
                            <span className={styles.rowItemLabel}>
                              <span>{label}</span>
                              <span className={styles.infoIcon} title={description} style={{ display: 'inline-flex', alignItems: 'center' }}>
                                <Info size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                              </span>
                            </span>
                            <strong className={styles.rowItemVal} style={{ color: deltaColor }}>
                              {deltaVal > 0 ? '+' : ''}{deltaVal.toFixed(2)}
                            </strong>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                )}

                {/* Section E: SHAP top contributors (backend returns these when explainer is available) */}
                {simResult.top_contributors_after_change && simResult.top_contributors_after_change.length > 0 && (
                  <div className={styles.subSection}>
                    <h4 className={styles.subSectionTitle} style={{ display: 'inline-flex', alignItems: 'center', gap: '0.45rem' }}>
                      <BrainCircuit size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.purple} />
                      <span>Top Factors Driving Simulated Temperature:</span>
                    </h4>
                    <p className={styles.subSectionDesc}>
                      Red = warming effect &nbsp;|&nbsp; Green = cooling relief
                    </p>
                    <ul className={styles.shapList}>
                      {simResult.top_contributors_after_change.map(({ feature, contribution }) => {
                        const { label, description } = getFriendlyFeature(feature);
                        const isWarming = contribution > 0;
                        return (
                          <li key={feature} title={description} className={styles.rowItem}>
                            <span className={styles.rowItemLabel}>
                              <span>{label}</span>
                              <span className={styles.infoIcon} title={description} style={{ display: 'inline-flex', alignItems: 'center' }}>
                                <Info size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                              </span>
                            </span>
                            <strong
                              className={styles.rowItemVal}
                              style={{ color: isWarming ? '#F87171' : '#34D399' }}
                            >
                              {isWarming ? '▲ +' : '▼ '}{contribution.toFixed(3)} °C
                            </strong>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                )}

              </div>
              );
            })() : null}
          </section>
        </div>
      </div>
    </div>
    </SimErrorBoundary>
  );
}

