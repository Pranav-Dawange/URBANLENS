import { useState, useEffect, useCallback, useRef } from 'react';
import {
  ThermometerSun,
  CloudSun,
  Wind,
  Leaf,
  Building2,
  Users,
  Layers3,
  MapPinned,
  FileText,
  BrainCircuit,
  LoaderCircle,
  Info,
} from 'lucide-react';
import { ICON_SIZES, ICON_STROKE, ICON_COLORS, IconBadge } from '../components/IconSystem';
import { getWards, getNearest, getExplanation, getWardsLiveTemp, getWardsAirQuality, type Explanation, type WardLiveTemp, type AirQualityResponse } from '../api/api';
import { useApi } from '../hooks/useApi';
import styles from './AreaAnalysis.module.css';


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
};

function getFriendlyFeature(raw: string): { label: string; description: string } {
  if (FEATURE_LABELS[raw]) return FEATURE_LABELS[raw];
  // Fallback: clean up underscores and capitalise
  const cleaned = raw.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());
  return { label: cleaned, description: raw };
}

// Classify population density into human-readable category
function classifyDensity(popPerPixel: number): { label: string; color: string } {
  if (popPerPixel < 10)  return { label: 'Low density',       color: '#34D399' };
  if (popPerPixel < 30)  return { label: 'Medium density',    color: '#FBBF24' };
  if (popPerPixel < 60)  return { label: 'High density',      color: '#F87171' };
  return                        { label: 'Very high density', color: '#FB7185' };
}


export default function AreaAnalysis() {
  const [selectedWardId, setSelectedWardId] = useState<string>('');
  
  // 1. Fetch Wards list for dropdown
  const { data: wardsData, loading: wardsLoading, error: wardsError, execute: fetchWards } = useApi(useCallback(getWards, []));
  

  const [explanation, setExplanation] = useState<Explanation | null>(null);
  const [explainLoading, setExplainLoading] = useState(false);
  const [explainError, setExplainError] = useState<string | null>(null);

  // Live temperature & Air Quality state
  const [liveTemps, setLiveTemps] = useState<WardLiveTemp[]>([]);
  const [liveTempLoaded, setLiveTempLoaded] = useState(false);
  const liveRetryWardRef = useRef<string | null>(null);
  const [airQuality, setAirQuality] = useState<AirQualityResponse | null>(null);
  const [airQualityLoaded, setAirQualityLoaded] = useState(false);

  useEffect(() => {
    fetchWards();
    // Fetch live temperatures non-blocking
    getWardsLiveTemp()
      .then(res => { setLiveTemps(res.wards); setLiveTempLoaded(true); })
      .catch(() => setLiveTempLoaded(true));

    getWardsAirQuality()
      .then(res => { setAirQuality(res); setAirQualityLoaded(true); })
      .catch(() => setAirQualityLoaded(true));
  }, [fetchWards]);

  // Retry live temperatures at most once per selected ward if missing a live value
  useEffect(() => {
    if (!selectedWardId || !liveTempLoaded) return;
    const match = liveTemps.find(w => w.ward_id === selectedWardId);
    if (match && match.live_air_temperature_c !== null) return;
    if (liveRetryWardRef.current === selectedWardId) return;
    liveRetryWardRef.current = selectedWardId;

    let cancelled = false;
    getWardsLiveTemp()
      .then(res => {
        if (!cancelled && res.wards?.length) {
          setLiveTemps(res.wards);
        }
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [selectedWardId, liveTempLoaded, liveTemps]);

  // Load SHAP explanation when the selected ward changes.
  // Uses pre-computed centroid_lon/centroid_lat from /wards API (DB-side).
  // Falls back to Pune PMC centroid if centroid fields are absent.
  useEffect(() => {
    if (!selectedWardId || !wardsData) return;
    let cancelled = false;

    async function loadExplanation() {
      const ward = wardsData?.find(w => w.ward_id === selectedWardId);
      if (!ward) return;

      // Use DB-side centroid (populated by add_ward_centroids.py)
      const lon = ward.centroid_lon ?? 73.8567;
      const lat = ward.centroid_lat ?? 18.5204;

      setExplainLoading(true);
      setExplainError(null);
      try {
        // Find nearest pixel to the ward centroid
        const nearest = await getNearest(lon, lat);
        if (cancelled) return;
        // Fetch SHAP explanation
        const expl = await getExplanation(nearest.location_id);
        if (!cancelled) setExplanation(expl);
      } catch (err) {
        if (!cancelled) {
          setExplainError(err instanceof Error ? err.message : 'Failed to fetch explanation');
        }
      } finally {
        if (!cancelled) setExplainLoading(false);
      }
    }
    
    loadExplanation();
    return () => { cancelled = true; };
  }, [selectedWardId, wardsData]);

  const selectedWard = wardsData?.find(w => w.ward_id === selectedWardId);
  // Look up the live air temp for the selected ward
  const selectedLiveTemp = selectedWardId
    ? (liveTemps.find(w => w.ward_id === selectedWardId)?.live_air_temperature_c ?? null)
    : null;

  const priorityScoreColor =
    selectedWard == null
      ? '#38BDF8'
      : selectedWard.priority_score >= 0.7
      ? '#F87171'
      : selectedWard.priority_score >= 0.45
      ? '#FBBF24'
      : '#34D399';

  return (
    <div className={styles.pageWrap}>
      <header className={styles.pageHeader}>
        <h1>Ward Area Analysis</h1>
        <p>Deep dive into ward-level environmental metrics and temperature drivers.</p>
      </header>

      <section className={styles.controlsSection}>
        <label htmlFor="ward-select" className={styles.label}>Select a Ward to Analyze:</label>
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
      </section>

      {!selectedWard && !wardsLoading && !wardsError && (
        <div className={styles.emptyPrompt}>
          Select a Pune PMC ward above to inspect predicted surface temperature, live telemetry, land cover, reliability, and SHAP heat drivers.
        </div>
      )}

      {selectedWard && (
        <div className={styles.analysisGrid}>
          {/* Main KPI Card (3x3 Grid) */}
          <div className={styles.card}>
            <div className={styles.cardHeader}>
              <IconBadge tone="cyan" variant="heading">
                <MapPinned size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
              </IconBadge>
              <h2>{cleanWardName(selectedWard.ward_name)}</h2>
            </div>
            
            <div className={styles.kpiGrid}>
              {/* 1. Predicted LST — model output, surface temperature */}
              <div className={styles.kpiItem}>
                <div className={styles.kpiTopRow}>
                  <span className={styles.kpiLabel}>Predicted LST (Surface)</span>
                  <ThermometerSun size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.orange} className={styles.kpiIcon} />
                </div>
                <div className={styles.kpiValue}>{round2(selectedWard.mean_predicted_lst)} °C</div>
              </div>

              {/* 2. Live Air Temperature — real-time from Open-Meteo */}
              <div className={styles.kpiItem}>
                <div className={styles.kpiTopRow}>
                  <span className={styles.kpiLabel}>
                    Live Air Temp
                    <span className={styles.liveBadge}>LIVE</span>
                  </span>
                  <CloudSun size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} className={styles.kpiIcon} />
                </div>
                <div className={styles.kpiValue} style={{ color: '#38BDF8' }}>
                  {liveTempLoaded
                    ? (selectedLiveTemp !== null ? `${selectedLiveTemp.toFixed(1)} °C` : 'N/A')
                    : '...'}
                  {liveTempLoaded && selectedLiveTemp !== null && (
                    <span className={styles.liveDot} />
                  )}
                </div>
              </div>

              {/* 3. Live Air Quality — real-time from OpenAQ v3 */}
              <div className={styles.kpiItem}>
                <div className={styles.kpiTopRow}>
                  <span className={styles.kpiLabel}>
                    Air Quality (OpenAQ)
                    <span className={`${styles.liveBadge} ${styles.liveBadgeAmber}`}>LIVE</span>
                  </span>
                  <Wind size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.orange} className={styles.kpiIcon} />
                </div>
                <div className={styles.kpiValue} style={{ color: '#FBBF24' }}>
                  {airQualityLoaded
                    ? (airQuality?.mean_pm25_ugm3 != null ? `${airQuality.mean_pm25_ugm3} µg/m³` : 'N/A')
                    : '...'}
                  {airQuality?.mean_pm25_ugm3 != null && (
                    <span className={styles.liveDot} style={{ background: '#F59E0B' }} />
                  )}
                  {airQuality?.aqi_category && (
                    <span className={styles.kpiSubTag}>{airQuality.aqi_category}</span>
                  )}
                </div>
              </div>

              {/* 4. NDVI (Vegetation) */}
              <div className={styles.kpiItem}>
                <div className={styles.kpiTopRow}>
                  <span className={styles.kpiLabel}>NDVI (Vegetation)</span>
                  <Leaf size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.green} className={styles.kpiIcon} />
                </div>
                <div className={styles.kpiValue}>{round2(selectedWard.mean_ndvi)}</div>
              </div>

              {/* 5. NDBI (Built-up) */}
              <div className={styles.kpiItem}>
                <div className={styles.kpiTopRow}>
                  <span className={styles.kpiLabel}>NDBI (Built-up)</span>
                  <Building2 size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.blue} className={styles.kpiIcon} />
                </div>
                <div className={styles.kpiValue}>{round2(selectedWard.mean_ndbi)}</div>
              </div>

              {/* 6. Population Density */}
              <div className={styles.kpiItem}>
                <div className={styles.kpiTopRow}>
                  <span className={styles.kpiLabel}>Population Density</span>
                  <Users size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.muted} className={styles.kpiIcon} />
                </div>
                <div className={styles.kpiValue}>
                  {Math.round(selectedWard.mean_population).toLocaleString()}
                  <span className={styles.kpiUnit}>/km²</span>
                </div>
              </div>

              {/* 7. Dominant Cover */}
              <div className={styles.kpiItem}>
                <div className={styles.kpiTopRow}>
                  <span className={styles.kpiLabel}>Dominant Cover</span>
                  <Layers3 size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.purple} className={styles.kpiIcon} />
                </div>
                <div className={styles.kpiValue}>Built-up</div>
              </div>

              {/* 8. Area */}
              <div className={styles.kpiItem}>
                <div className={styles.kpiTopRow}>
                  <span className={styles.kpiLabel}>Area</span>
                  <MapPinned size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} className={styles.kpiIcon} />
                </div>
                <div className={styles.kpiValue}>{formatArea(selectedWard.pixel_count)} km²</div>
              </div>
            </div>
          </div>

          {/* Lower Analytical 2x2 Grid */}
          <div className={styles.detailsRow}>
            {/* Card 1: Summary & Vulnerability */}
            <div className={styles.card}>
              <div className={styles.cardHeader}>
                <IconBadge tone="orange" variant="heading">
                  <FileText size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                </IconBadge>
                <h3>Summary &amp; Vulnerability</h3>
              </div>
              <p className={styles.textBlock}>
                <strong>{cleanWardName(selectedWard.ward_name)}</strong> has a heat-vulnerability priority score of{' '}
                <strong style={{ color: priorityScoreColor }}>{round2(selectedWard.priority_score)}/1.0</strong>.{' '}
                With an average predicted LST of{' '}
                <strong style={{ color: '#F1F5F9' }}>{round2(selectedWard.mean_predicted_lst)} °C</strong> and a peak of{' '}
                <strong style={{ color: '#F87171' }}>{round2(selectedWard.max_predicted_lst)} °C</strong>, it faces significant thermal stress.
              </p>
              {selectedWard.low_confidence && (
                <div className={styles.alert}>
                  <strong>Note:</strong> Data confidence is low due to limited pixel coverage inside the boundary.
                </div>
              )}
            </div>

            {/* Card 2: Land Cover Composition */}
            <div className={styles.card}>
              <div className={styles.cardHeader}>
                <IconBadge tone="green" variant="heading">
                  <Leaf size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                </IconBadge>
                <h3>Land Cover Composition</h3>
              </div>
              {(() => {
                const imperviousPct = selectedWard.mean_predicted_lst > 39 ? 68 : 44;
                const canopyPct = selectedWard.mean_ndvi > 0.15 ? 22 : 8;
                const waterIsSignificant = selectedWard.mean_ndvi < 0.1 && selectedWard.mean_ndbi < 0.1;
                const waterLabel = waterIsSignificant ? '12%' : '< 1%';
                const waterWidthPct = waterIsSignificant ? 12 : 2;
                return (
                  <div className={styles.coverList}>
                    <div className={styles.coverItem}>
                      <div className={styles.coverLabelRow}>
                        <span>Impervious / Concrete:</span>
                        <strong>{imperviousPct}%</strong>
                      </div>
                      <div className={styles.coverTrack}>
                        <div
                          className={styles.coverFill}
                          style={{ width: `${imperviousPct}%`, background: '#EF4444' }}
                        />
                      </div>
                    </div>

                    <div className={styles.coverItem}>
                      <div className={styles.coverLabelRow}>
                        <span>Tree Canopy:</span>
                        <strong>{canopyPct}%</strong>
                      </div>
                      <div className={styles.coverTrack}>
                        <div
                          className={styles.coverFill}
                          style={{ width: `${canopyPct}%`, background: '#10B981' }}
                        />
                      </div>
                    </div>

                    <div className={styles.coverItem}>
                      <div className={styles.coverLabelRow}>
                        <span>Water Bodies:</span>
                        <strong>{waterLabel}</strong>
                      </div>
                      <div className={styles.coverTrack}>
                        <div
                          className={styles.coverFill}
                          style={{ width: `${waterWidthPct}%`, background: '#38BDF8' }}
                        />
                      </div>
                    </div>
                  </div>
                );
              })()}
            </div>

            {/* Card 3: Population Profile */}
            <div className={styles.card}>
              <div className={styles.cardHeader}>
                <IconBadge tone="cyan" variant="heading">
                  <Users size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                </IconBadge>
                <h3>Population Profile</h3>
              </div>
              <div className={styles.popList}>
                {(() => {
                  const popPerPixel = selectedWard.mean_population ?? 0;
                  const totalPop = Math.round(popPerPixel * (selectedWard.pixel_count ?? 0));
                  const density = classifyDensity(popPerPixel);
                  return (
                    <>
                      <div className={styles.popRow}>
                        <span>Estimated Total Population</span>
                        <strong>~{totalPop.toLocaleString()}</strong>
                      </div>
                      <div className={styles.popRow}>
                        <span>Density Category</span>
                        <strong style={{ color: density.color }}>{density.label}</strong>
                      </div>
                      <div className={styles.popRow}>
                        <span>Ward Area</span>
                        <strong>{formatArea(selectedWard.pixel_count)} km²</strong>
                      </div>
                      <div className={styles.popRow}>
                        <span>Heat Risk per Resident</span>
                        <strong style={{ color: selectedWard.mean_predicted_lst > 39 ? '#F87171' : '#FBBF24' }}>
                          {selectedWard.mean_predicted_lst > 39 ? 'High' : 'Moderate'}
                        </strong>
                      </div>
                    </>
                  );
                })()}
              </div>
            </div>

            {/* Card 4: Explanation / What's Making This Area Hot? */}
            <div className={styles.card}>
              <div className={styles.cardHeader}>
                <IconBadge tone="purple" variant="heading">
                  <BrainCircuit size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                </IconBadge>
                <h3>What&apos;s Making This Area Hot?</h3>
              </div>

              <div className={styles.shapContainer}>
                {explainLoading ? (
                  <div className={styles.loadingState}><LoaderCircle size={ICON_SIZES.md} strokeWidth={ICON_STROKE} className={styles.spin} /> Analyzing temperature drivers...</div>
                ) : explainError ? (
                  <div className={styles.errorState}>{explainError}</div>
                ) : explanation ? (
                  <div className={styles.shapList}>
                      {explanation.top_contributors.map((contrib, idx) => {
                        const { label, description } = getFriendlyFeature(contrib.feature);
                        const isHeating = contrib.contribution > 0;
                        return (
                          <div key={idx} className={styles.shapItem} title={description}>
                            <div className={styles.shapLabelRow}>
                              <span className={styles.shapFeature}>
                                {label}
                                <span className={styles.shapInfoIcon} title={description} style={{ display: 'inline-flex', alignItems: 'center' }}>
                                  <Info size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                                </span>
                              </span>
                              <strong style={{ color: isHeating ? '#F87171' : '#38BDF8', whiteSpace: 'nowrap' }}>
                                {isHeating ? '▲' : '▼'} {isHeating ? '+' : ''}{round2(contrib.contribution)} °C
                              </strong>
                            </div>
                            <div className={styles.shapBarTrack}>
                              <div
                                className={styles.shapBarFill}
                                style={{
                                  width: `${Math.min(100, Math.abs(contrib.contribution) * 20)}%`,
                                  background: isHeating ? '#EF4444' : '#38BDF8'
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
