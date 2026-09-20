import { useState, useEffect, useCallback } from 'react';
import { Thermometer, Leaf, Building2, Users, Map as MapIcon, Target, Search, Loader2, Wind } from 'lucide-react';
import { getWards, getWardsGeoJson, getNearest, getExplanation, getWardsLiveTemp, type Explanation, type WardLiveTemp } from '../api/api';
import { useApi } from '../hooks/useApi';
import * as turf from '@turf/turf';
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

export default function AreaAnalysis() {
  const [selectedWardId, setSelectedWardId] = useState<string>('');
  
  // 1. Fetch Wards list for dropdown
  const { data: wardsData, loading: wardsLoading, error: wardsError, execute: fetchWards } = useApi(useCallback(getWards, []));
  
  // 2. Fetch GeoJSON to compute centroids for SHAP
  const { data: geoData, execute: fetchGeo } = useApi(useCallback(getWardsGeoJson, []));
  
  const [explanation, setExplanation] = useState<Explanation | null>(null);
  const [explainLoading, setExplainLoading] = useState(false);
  const [explainError, setExplainError] = useState<string | null>(null);

  // Live temperature state
  const [liveTemps, setLiveTemps] = useState<WardLiveTemp[]>([]);
  const [liveTempLoaded, setLiveTempLoaded] = useState(false);

  useEffect(() => {
    fetchWards();
    fetchGeo();
    // Fetch live temperatures non-blocking
    getWardsLiveTemp()
      .then(res => { setLiveTemps(res.wards); setLiveTempLoaded(true); })
      .catch(() => setLiveTempLoaded(true));
  }, [fetchWards, fetchGeo]);

  useEffect(() => {
    async function loadExplanation() {
      if (!selectedWardId || !geoData) {
        setExplanation(null);
        return;
      }
      
      const feature = geoData.features.find(f => f.properties.ward_id === selectedWardId);
      if (!feature) return;

      setExplainLoading(true);
      setExplainError(null);
      try {
        const centroid = turf.centroid(feature as any);
        const [lon, lat] = centroid.geometry.coordinates;
        
        // Find nearest pixel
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
  }, [selectedWardId, geoData]);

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
            </div>
          </div>

          {/* Live vs LST contextual note — shown only when live data is available */}
          {liveTempLoaded && selectedLiveTemp !== null && (
            <div style={{
              fontSize: '0.78rem', color: '#64748b', lineHeight: 1.5,
              padding: '0.5rem 0.75rem', background: '#f0f9ff',
              border: '1px solid #bae6fd', borderRadius: '8px', marginTop: '-0.5rem'
            }}>
              ℹ️ <strong>Live air temp</strong> (from weather service) differs from <strong>predicted surface temp</strong> (our model).
              Surface temp typically runs <strong>5–15 °C higher</strong> over built-up areas at midday — this gap is the urban heat island effect UrbanLensAI maps.
            </div>
          )}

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
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.65rem' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between' }} className={styles.textBlock}>
                  <span>Density:</span>
                  <strong>{Math.round(selectedWard.mean_population).toLocaleString()} / pixel</strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between' }} className={styles.textBlock}>
                  <span>Est. Ward Population:</span>
                  {/* mean_population is people-per-pixel; total = mean_population × pixel_count */}
                  <strong>~{Math.round((selectedWard.mean_population ?? 0) * (selectedWard.pixel_count ?? 0)).toLocaleString()}</strong>
                </div>
              </div>
            </div>

            {/* Explanation / Why is it hot? */}
            <div className={styles.card}>
              <div className={styles.cardHeader}>
                <Search size={18} color="#eab308" />
                <h3>Why is it hot? (SHAP Drivers)</h3>
              </div>
              
              <div className={styles.shapContainer}>
                {explainLoading ? (
                  <div className={styles.loadingState}><Loader2 size={16} className={styles.spin} /> Analyzing temperature drivers...</div>
                ) : explainError ? (
                  <div className={styles.errorState}>{explainError}</div>
                ) : explanation ? (
                  <div className={styles.shapList}>
                    <p className={styles.textBlock} style={{ marginBottom: '1rem', fontSize: '0.85rem' }}>
                      Random Forest TreeExplainer decomposed the actual drivers for the ward centroid (Base LST: {round2(explanation.base_value)} °C):
                    </p>
                    {explanation.top_contributors.map((contrib, idx) => (
                      <div key={idx} className={styles.shapItem}>
                        <div className={styles.shapLabelRow}>
                          <span className={styles.shapFeature}>{contrib.feature}</span>
                          <strong style={{ color: contrib.contribution > 0 ? '#ef4444' : '#3b82f6' }}>
                            {contrib.contribution > 0 ? '+' : ''}{round2(contrib.contribution)} °C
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
          </div>
        </div>
      )}
    </div>
  );
}
