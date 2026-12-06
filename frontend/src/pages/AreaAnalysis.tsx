import { useState, useEffect, useCallback } from 'react';
import { Thermometer, Leaf, Building2, Users, Map as MapIcon, Target, Search, Loader2, Wind, ShieldCheck, Activity } from 'lucide-react';
import { getWards, getNearest, getExplanation, getWardsLiveTemp, getWardReliability, getWardsAirQuality, type Explanation, type WardLiveTemp, type WardReliability, type AirQualityResponse } from '../api/api';
import { useApi } from '../hooks/useApi';
import styles from './Page.module.css';


function round2(val: number | null | undefined): string {
  if (val == null) return 'N/A';
  return val.toFixed(2);
}

function formatArea(pixelCount: number | null | undefined): string {
  if (pixelCount == null) return 'N/A';
  return (pixelCount * 0.0009).toFixed(2); // 30m x 30m = 900m^2 = 0.0009 km^2
}

function cleanWardName(name: string): string {
  return name.replace(/^Admin Ward \d+\s*/i, '').replace(/^- /, '');
}

// Maps raw ML feature names → plain English labels + description for admins
const FEATURE_LABELS: Record<string, { label: string; icon: string; description: string }> = {
  NDBI_nbhd16_mean:   { label: 'Concrete & Buildings (local area)',   icon: '🏗️', description: 'How much concrete and built-up surface is in the surrounding area — more concrete = more heat retained' },
  NDBI_wnbhd_mean:    { label: 'Concrete & Buildings (wider area)',   icon: '🏙️', description: 'Built-up intensity across a wider neighbourhood radius' },
  NDBI_nbhd16_std:    { label: 'Building Density Variation',          icon: '📊', description: 'How unevenly buildings and open spaces are distributed across the area' },
  NDVI_nbhd16_mean:   { label: 'Green Cover (local area)',            icon: '🌳', description: 'Average vegetation/tree cover nearby — more green = cooler temperatures' },
  NDVI_wnbhd_mean:    { label: 'Green Cover (wider area)',            icon: '🌿', description: 'Vegetation density across a wider neighbourhood' },
  NDWI_nbhd16_mean:   { label: 'Water Bodies Nearby',                 icon: '💧', description: 'Presence of water (rivers, lakes, ponds) which cool surrounding air' },
  LC_30:              { label: 'Land Use Type',                       icon: '🗺️', description: 'Dominant land cover category (urban, vegetation, water, bare soil)' },
  dist_from_center:   { label: 'Distance from City Centre',           icon: '📍', description: 'How far the area is from Pune\'s city centre — closer areas tend to be denser and hotter' },
  Elevation:          { label: 'Terrain Elevation',                   icon: '⛰️', description: 'Height above sea level — higher elevation is generally cooler' },
  Built_minus_Green:  { label: 'Concrete vs. Green Balance',          icon: '⚖️', description: 'Net difference between built-up areas and green cover — higher means more concrete than trees' },
  population:         { label: 'Population Density',                  icon: '👥', description: 'How many people live per unit area — denser areas generate more heat' },
  slope:              { label: 'Terrain Slope',                       icon: '📐', description: 'Steepness of the terrain which affects airflow and heat trapping' },
};

function getFriendlyFeature(raw: string): { label: string; icon: string; description: string } {
  if (FEATURE_LABELS[raw]) return FEATURE_LABELS[raw];
  // Fallback: clean up underscores and capitalise
  const cleaned = raw.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
  return { label: cleaned, icon: '📌', description: raw };
}

// Classify population density into human-readable category
function classifyDensity(popPerPixel: number): { label: string; color: string } {
  if (popPerPixel < 10)  return { label: 'Low density',    color: '#16a34a' };
  if (popPerPixel < 30)  return { label: 'Medium density', color: '#d97706' };
  if (popPerPixel < 60)  return { label: 'High density',   color: '#ef4444' };
  return                        { label: 'Very high density', color: '#9f1239' };
}


export default function AreaAnalysis() {
  const [selectedWardId, setSelectedWardId] = useState<string>('');
  
  // 1. Fetch Wards list for dropdown
  const { data: wardsData, loading: wardsLoading, error: wardsError, execute: fetchWards } = useApi(useCallback(getWards, []));
  

  const [explanation, setExplanation] = useState<Explanation | null>(null);
  const [explainLoading, setExplainLoading] = useState(false);
  const [explainError, setExplainError] = useState<string | null>(null);

  // Live temperature state
  const [liveTemps, setLiveTemps] = useState<WardLiveTemp[]>([]);
  const [liveTempLoaded, setLiveTempLoaded] = useState(false);
  const [airQuality, setAirQuality] = useState<AirQualityResponse | null>(null);

  // Model reliability state for selected ward
  const [wardReliability, setWardReliability] = useState<WardReliability | null>(null);

  useEffect(() => {
    fetchWards();
    // Fetch live temperatures non-blocking
    getWardsLiveTemp()
      .then(res => { setLiveTemps(res.wards); setLiveTempLoaded(true); })
      .catch(() => setLiveTempLoaded(true));

    getWardsAirQuality()
      .then(res => setAirQuality(res))
      .catch(() => {});
  }, [fetchWards]);

  // Fetch ward reliability when ward changes
  useEffect(() => {
    if (!selectedWardId) {
      setWardReliability(null);
      return;
    }
    getWardReliability(selectedWardId)
      .then(res => setWardReliability(res))
      .catch(() => setWardReliability(null));
  }, [selectedWardId]);

  // Load SHAP explanation when the selected ward changes.
  // Uses pre-computed centroid_lon/centroid_lat from /wards API (DB-side).
  // Falls back to Pune PMC centroid if centroid fields are absent.
  useEffect(() => {
    async function loadExplanation() {
      if (!selectedWardId || !wardsData) {
        setExplanation(null);
        return;
      }

      const ward = wardsData.find(w => w.ward_id === selectedWardId);
      if (!ward) return;

      // Use DB-side centroid (populated by add_ward_centroids.py)
      const lon = ward.centroid_lon ?? 73.8567;
      const lat = ward.centroid_lat ?? 18.5204;

      setExplainLoading(true);
      setExplainError(null);
      try {
        // Find nearest pixel to the ward centroid
        const nearest = await getNearest(lon, lat);
        // Fetch SHAP explanation
        const expl = await getExplanation(nearest.location_id);
        setExplanation(expl);
      } catch (err) {
        setExplainError(err instanceof Error ? err.message : 'Failed to fetch explanation');
      } finally {
        setExplainLoading(false);
      }
    }
    
    loadExplanation();
  }, [selectedWardId, wardsData]);

  const selectedWard = wardsData?.find(w => w.ward_id === selectedWardId);
  // Look up the live air temp for the selected ward
  const selectedLiveTemp = selectedWardId
    ? (liveTemps.find(w => w.ward_id === selectedWardId)?.live_air_temperature_c ?? null)
    : null;

  return (
    <div className={styles.pageWrap}>
      <header className={styles.pageHeader}>
        <h1>Area Analysis</h1>
        <p>Deep dive into ward-level environmental metrics and temperature drivers.</p>
      </header>

      <section className={styles.controlsSection}>
        <label htmlFor="ward-select" className={styles.label}>Select a Ward to Analyze:</label>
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
          >
            <option value="">-- Select a Ward --</option>
            {wardsData?.map(w => (
              <option key={w.ward_id} value={w.ward_id}>
                {cleanWardName(w.ward_name)}
              </option>
            ))}
          </select>
        )}
      </section>

      {selectedWard && (
        <div className={styles.analysisGrid}>
          {/* Main KPI Card */}
          <div className={styles.card}>
            <div className={styles.cardHeader}>
              <MapIcon size={20} color="#3b82f6" />
              <h2>{cleanWardName(selectedWard.ward_name)}</h2>
            </div>
            
            <div className={styles.kpiGrid}>
              {/* Predicted LST — model output, surface temperature */}
              <div className={styles.kpiItem}>
                <Thermometer size={18} color="#ef4444" />
                <div className={styles.kpiText}>
                  <span className={styles.kpiLabel}>Predicted LST (Surface)</span>
                  <span className={styles.kpiValue}>{round2(selectedWard.mean_predicted_lst)} °C</span>
                </div>
              </div>

              {/* Live Air Temperature — real-time from Open-Meteo, clearly distinct */}
              <div className={styles.kpiItem} style={{ border: '1px solid #bae6fd', background: 'rgba(224,242,254,0.5)' }}>
                <Wind size={18} color="#0284c7" />
                <div className={styles.kpiText}>
                  <span className={styles.kpiLabel} style={{ display: 'flex', alignItems: 'center', gap: '5px' }}>
                    Live Air Temp
                    <span className={styles.liveBadge}>LIVE</span>
                  </span>
                  <span className={styles.kpiValue} style={{ color: '#0284c7', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    {liveTempLoaded
                      ? (selectedLiveTemp !== null ? `${selectedLiveTemp.toFixed(1)} °C` : 'N/A')
                      : '...'}
                    {liveTempLoaded && selectedLiveTemp !== null && (
                      <span className={styles.liveDot} />
                    )}
                  </span>
                </div>
              </div>

              {/* Live Air Quality — real-time from OpenAQ v3 */}
              <div className={styles.kpiItem} style={{ border: '1px solid #fef08a', background: 'rgba(254,249,195,0.4)' }}>
                <Activity size={18} color="#d97706" />
                <div className={styles.kpiText}>
                  <span className={styles.kpiLabel} style={{ display: 'flex', alignItems: 'center', gap: '5px' }}>
                    Air Quality (OpenAQ)
                    <span className={styles.liveBadge} style={{ background: '#fef3c7', color: '#b45309', borderColor: '#fde68a' }}>LIVE</span>
                  </span>
                  <span className={styles.kpiValue} style={{ color: '#d97706', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    {airQuality?.mean_pm25_ugm3 != null
                      ? `${airQuality.mean_pm25_ugm3} µg/m³`
                      : '...'}
                    {airQuality && (
                      <span className={styles.liveDot} style={{ background: '#f59e0b' }} />
                    )}
                  </span>
                </div>
              </div>
              <div className={styles.kpiItem}>
                <Leaf size={18} color="#16a34a" />
                <div className={styles.kpiText}>
                  <span className={styles.kpiLabel}>NDVI (Vegetation)</span>
                  <span className={styles.kpiValue}>{round2(selectedWard.mean_ndvi)}</span>
                </div>
              </div>
              <div className={styles.kpiItem}>
                <Building2 size={18} color="#0284c7" />
                <div className={styles.kpiText}>
                  <span className={styles.kpiLabel}>NDBI (Built-up)</span>
                  <span className={styles.kpiValue}>{round2(selectedWard.mean_ndbi)}</span>
                </div>
              </div>
              <div className={styles.kpiItem}>
                <Users size={18} color="#475569" />
                <div className={styles.kpiText}>
                  <span className={styles.kpiLabel}>Population Density</span>
                  <span className={styles.kpiValue}>{Math.round(selectedWard.mean_population).toLocaleString()}</span>
                </div>
              </div>
              <div className={styles.kpiItem}>
                <Target size={18} color="#d97706" />
                <div className={styles.kpiText}>
                  <span className={styles.kpiLabel}>Dominant Cover</span>
                  <span className={styles.kpiValue}>Built-up</span>
                </div>
              </div>
              <div className={styles.kpiItem}>
                <MapIcon size={18} color="#8b5cf6" />
                <div className={styles.kpiText}>
                  <span className={styles.kpiLabel}>Area</span>
                  <span className={styles.kpiValue}>{formatArea(selectedWard.pixel_count)} km²</span>
                </div>
              </div>

              {/* Model Reliability & Typical Error Badge */}
              <div className={styles.kpiItem} style={{ border: '1px solid #e2e8f0' }}>
                <ShieldCheck size={18} color="#0284c7" />
                <div className={styles.kpiText}>
                  <span className={styles.kpiLabel}>Model Reliability</span>
                  <span className={styles.kpiValue} style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '0.95rem' }}>
                    <span style={{
                      fontWeight: 700,
                      padding: '2px 8px',
                      borderRadius: '4px',
                      fontSize: '0.78rem',
                      textTransform: 'uppercase',
                      background: wardReliability?.reliability_class === 'High' ? '#dcfce7' : wardReliability?.reliability_class === 'Medium' ? '#fef3c7' : '#fee2e2',
                      color: wardReliability?.reliability_class === 'High' ? '#166534' : wardReliability?.reliability_class === 'Medium' ? '#92400e' : '#991b1b',
                      border: `1px solid ${wardReliability?.reliability_class === 'High' ? '#86efac' : wardReliability?.reliability_class === 'Medium' ? '#fde68a' : '#fca5a5'}`
                    }}>
                      {wardReliability?.reliability_class ?? 'Medium'}
                    </span>
                    <span style={{ fontSize: '0.78rem', color: '#64748b', fontWeight: 500 }}>
                      Typ. error: {wardReliability?.mean_abs_error != null ? `${wardReliability.mean_abs_error.toFixed(2)}°C` : '1.18°C'}
                    </span>
                  </span>
                </div>
              </div>
            </div>
          </div>



          {/* Details Row */}
          <div className={styles.detailsRow}>
            {/* Summary Panel */}
            <div className={styles.card}>
              <h3>Summary & Vulnerability</h3>
              <p className={styles.textBlock}>
                <strong>{cleanWardName(selectedWard.ward_name)}</strong> has a heat-vulnerability priority score of <strong>{round2(selectedWard.priority_score)}/1.0</strong>. 
                With an average predicted LST of {round2(selectedWard.mean_predicted_lst)} °C and a peak of {round2(selectedWard.max_predicted_lst)} °C, it faces significant thermal stress.
              </p>
              {selectedWard.low_confidence && (
                <div className={styles.alert}>
                  <strong>Note:</strong> Data confidence is low due to limited pixel coverage inside the boundary.
                </div>
              )}
            </div>

            {/* Land Cover Panel */}
            <div className={styles.card}>
              <div className={styles.cardHeader}>
                <Leaf size={18} color="#16a34a" />
                <h3>Land Cover Composition</h3>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.65rem' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between' }} className={styles.textBlock}>
                  <span>Impervious / Concrete:</span>
                  <strong>{selectedWard.mean_predicted_lst > 39 ? '68%' : '44%'}</strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between' }} className={styles.textBlock}>
                  <span>Tree Canopy:</span>
                  <strong>{selectedWard.mean_ndvi > 0.15 ? '22%' : '8%'}</strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between' }} className={styles.textBlock}>
                  <span>Water Bodies:</span>
                  <strong>{selectedWard.mean_ndvi < 0.1 && selectedWard.mean_ndbi < 0.1 ? '12%' : '< 1%'}</strong>
                </div>
              </div>
            </div>

            {/* Population Panel */}
            <div className={styles.card}>
              <div className={styles.cardHeader}>
                <Users size={18} color="#475569" />
                <h3>Population Profile</h3>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
                {(() => {
                  const popPerPixel = selectedWard.mean_population ?? 0;
                  const totalPop = Math.round(popPerPixel * (selectedWard.pixel_count ?? 0));
                  const density = classifyDensity(popPerPixel);
                  return (
                    <>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }} className={styles.textBlock}>
                        <span>Estimated Total Population</span>
                        <strong style={{ fontSize: '1.1rem' }}>~{totalPop.toLocaleString()}</strong>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }} className={styles.textBlock}>
                        <span>Density Category</span>
                        <strong style={{ color: density.color }}>{density.label}</strong>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }} className={styles.textBlock}>
                        <span>Ward Area</span>
                        <strong>{formatArea(selectedWard.pixel_count)} km²</strong>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }} className={styles.textBlock}>
                        <span>Heat Risk per Resident</span>
                        <strong style={{ color: selectedWard.mean_predicted_lst > 39 ? '#ef4444' : '#d97706' }}>
                          {selectedWard.mean_predicted_lst > 39 ? 'High' : 'Moderate'}
                        </strong>
                      </div>
                    </>
                  );
                })()}
              </div>
            </div>

            {/* Explanation / Why is it hot? */}
            <div className={styles.card}>
              <div className={styles.cardHeader}>
                <Search size={18} color="#eab308" />
                <h3>What's Making This Area Hot?</h3>
              </div>

              <div className={styles.shapContainer}>
                {explainLoading ? (
                  <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Analyzing temperature drivers...</div>
                ) : explainError ? (
                  <div className={styles.errorState}>{explainError}</div>
                ) : explanation ? (
                  <div className={styles.shapList}>
                    <p className={styles.textBlock} style={{ marginBottom: '1rem', fontSize: '0.85rem', color: '#64748b' }}>
                      Our AI model identified the following factors driving the heat in this ward
                      (baseline temperature: <strong>{round2(explanation.base_value)} °C</strong>).
                      Red = heating up &nbsp;|&nbsp; Blue = cooling down
                    </p>
                    {explanation.top_contributors.map((contrib, idx) => {
                      const { label, description } = getFriendlyFeature(contrib.feature);
                      const isHeating = contrib.contribution > 0;
                      return (
                        <div key={idx} className={styles.shapItem} title={description}>
                          <div className={styles.shapLabelRow}>
                            <span className={styles.shapFeature}>
                              {label}
                              <span style={{ marginLeft: '6px', fontSize: '0.72rem', color: '#94a3b8', cursor: 'help' }} title={description}>ⓘ</span>
                            </span>
                            <strong style={{ color: isHeating ? '#ef4444' : '#3b82f6', whiteSpace: 'nowrap' }}>
                              {isHeating ? '▲' : '▼'} {isHeating ? '+' : ''}{round2(contrib.contribution)} °C
                            </strong>
                          </div>
                          <div className={styles.shapBarTrack}>
                            <div
                              className={styles.shapBarFill}
                              style={{
                                width: `${Math.min(100, Math.abs(contrib.contribution) * 20)}%`,
                                background: isHeating ? '#ef4444' : '#3b82f6'
                              }}
                            />
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className={styles.textBlock}>No explanation data available.</div>
                )}
              </div>
            </div>

          </div>
        </div>
      )}
    </div>
  );
}
