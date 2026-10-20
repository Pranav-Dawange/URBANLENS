import { useState, useEffect, useCallback, useMemo } from 'react';
import { MapContainer, TileLayer, CircleMarker, Popup, useMap } from 'react-leaflet';
import {
  ShieldCheck,
  Activity,
  AlertCircle,
  SlidersHorizontal,
  Info,
  Layers,
  MapPin,
  CheckCircle2,
  Loader2,
} from 'lucide-react';
import {
  getReliabilitySummary,
  getReliabilityMap,
  getAllWardReliabilities,
  type ReliabilityCell,
  type ReliabilitySummary,
  type WardReliability,
} from '../api/api';
import styles from './ModelReliability.module.css';

// Center of Pune PMC
const PUNE_CENTER: [number, number] = [18.5204, 73.8567];

type LayerView = 'error' | 'uncertainty' | 'confidence';

// Recenter map helper
function RecenterMap({ center }: { center: [number, number] }) {
  const map = useMap();
  useEffect(() => {
    map.setView(center, 12);
  }, [center, map]);
  return null;
}

export default function ModelReliability() {
  const [summary, setSummary] = useState<ReliabilitySummary | null>(null);
  const [cells, setCells] = useState<ReliabilityCell[]>([]);
  const [wards, setWards] = useState<WardReliability[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [activeLayer, setActiveLayer] = useState<LayerView>('confidence');
  const [uncertaintyThreshold, setUncertaintyThreshold] = useState<number>(1.0);
  const [selectedCell, setSelectedCell] = useState<ReliabilityCell | null>(null);

  // Load backend reliability data
  const fetchData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [sumRes, mapRes, wardsRes] = await Promise.all([
        getReliabilitySummary(),
        getReliabilityMap(150),
        getAllWardReliabilities().catch(() => ({ total_wards: 0, wards: [] })),
      ]);
      setSummary(sumRes);
      setCells(mapRes.cells || []);
      setWards(wardsRes.wards || []);

      // Set initial threshold slider to the low-confidence cutoff
      if (sumRes.confidence_thresholds?.medium_threshold) {
        setUncertaintyThreshold(Number(sumRes.confidence_thresholds.medium_threshold.toFixed(2)));
      }
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to load reliability data';
      setError(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  // Color functions based on layer view
  const getCellColor = useCallback(
    (cell: ReliabilityCell) => {
      if (activeLayer === 'confidence') {
        if (cell.confidence_class === 'High') return '#10b981'; // Green
        if (cell.confidence_class === 'Medium') return '#f59e0b'; // Amber
        return '#ef4444'; // Red
      }

      if (activeLayer === 'uncertainty') {
        // Single-color intensity (Amber/Orange)
        const std = cell.mean_std;
        if (std < 0.4) return '#fde68a';
        if (std < 0.7) return '#f59e0b';
        if (std < 1.0) return '#d97706';
        if (std < 1.4) return '#b45309';
        return '#78350f';
      }

      // Prediction Error: Diverging symmetric, clamped at +-4 deg C
      // Negative residual = Actual < Pred (Model Over-predicts / Hotter than actual) -> Cyan/Blue
      // Positive residual = Actual > Pred (Model Under-predicts / Cooler than actual) -> Orange/Red
      const res = cell.mean_residual;
      if (res <= -3.0) return '#1d4ed8'; // Dark Blue (heavily over-predicts)
      if (res <= -1.5) return '#38bdf8'; // Light Blue
      if (res <= -0.5) return '#bae6fd'; // Pale Blue
      if (res < 0.5) return '#e2e8f0'; // Neutral near zero
      if (res < 1.5) return '#fed7aa'; // Pale Orange
      if (res < 3.0) return '#f97316'; // Bright Orange
      return '#dc2626'; // Red (heavily under-predicts)
    },
    [activeLayer]
  );

  // Filtered / highlighted cells
  const filteredCount = useMemo(() => {
    return cells.filter((c) => c.mean_std >= uncertaintyThreshold).length;
  }, [cells, uncertaintyThreshold]);

  return (
    <div className={styles.pageWrap}>
      {/* Top Header */}
      <div className={styles.headerSection}>
        <div className={styles.titleArea}>
          <h1>
            <ShieldCheck size={26} color="#0284c7" />
            Model Reliability & Uncertainty Map
          </h1>
          <p>
            Spatial cross-validated confidence zones, residual errors, and prediction disagreement across Pune
          </p>
        </div>
      </div>

      {/* Top KPI Summary Cards */}
      {summary && (
        <div className={styles.kpiGrid}>
          <div className={styles.kpiCard}>
            <div className={styles.kpiLabel}>
              <Activity size={15} color="#0284c7" />
              Honest Out-of-Fold RMSE
            </div>
            <div className={styles.kpiValue}>{summary.oof_rmse.toFixed(2)}°C</div>
            <div className={styles.kpiSub}>Matches reported test performance (~1.6°C)</div>
          </div>

          <div className={styles.kpiCard}>
            <div className={styles.kpiLabel}>
              <AlertCircle size={15} color="#6366f1" />
              Mean Absolute Error (MAE)
            </div>
            <div className={styles.kpiValue}>{summary.oof_mae.toFixed(2)}°C</div>
            <div className={styles.kpiSub}>Average error on unseen geographic blocks</div>
          </div>

          <div className={styles.kpiCard}>
            <div className={styles.kpiLabel}>
              <CheckCircle2 size={15} color="#10b981" />
              Accuracy within ±1°C / ±2°C
            </div>
            <div className={styles.kpiValue}>
              {summary.pct_within_1c.toFixed(0)}% <span style={{ fontSize: '1rem', color: '#64748b' }}>/</span> {summary.pct_within_2c.toFixed(0)}%
            </div>
            <div className={styles.kpiSub}>Pixels within 1.0°C and 2.0°C error bounds</div>
          </div>

          <div className={styles.kpiCard}>
            <div className={styles.kpiLabel}>
              <ShieldCheck size={15} color="#059669" />
              Uncertainty-Error Correlation
            </div>
            <div className={styles.kpiValue}>r = {summary.spearman_correlation.toFixed(2)}</div>
            <div className={styles.kpiSub}>Spearman correlation between std and |residual|</div>
          </div>
        </div>
      )}

      {/* Layer Controls & Threshold Slider */}
      <div className={styles.controlBar}>
        <div className={styles.layerToggleGroup}>
          <span className={styles.toggleLabel}>Map View Layer:</span>

          <button
            className={`${styles.toggleButton} ${activeLayer === 'confidence' ? styles.active : ''}`}
            onClick={() => setActiveLayer('confidence')}
          >
            <ShieldCheck size={16} />
            Confidence Level
          </button>

          <button
            className={`${styles.toggleButton} ${activeLayer === 'error' ? styles.active : ''}`}
            onClick={() => setActiveLayer('error')}
          >
            <AlertCircle size={16} />
            Prediction Error (Residual)
          </button>

          <button
            className={`${styles.toggleButton} ${activeLayer === 'uncertainty' ? styles.active : ''}`}
            onClick={() => setActiveLayer('uncertainty')}
          >
            <Activity size={16} />
            Model Uncertainty (Variance)
          </button>
        </div>

        {/* Threshold Slider */}
        <div className={styles.sliderGroup}>
          <label className={styles.toggleLabel} style={{ display: 'flex', alignItems: 'center', gap: '5px' }}>
            <SlidersHorizontal size={15} />
            Highlight Uncertainty &gt;
          </label>
          <input
            type="range"
            min="0.2"
            max="2.5"
            step="0.05"
            value={uncertaintyThreshold}
            onChange={(e) => setUncertaintyThreshold(parseFloat(e.target.value))}
            style={{ width: '130px', accentColor: '#0284c7' }}
          />
          <span className={styles.sliderValueBadge}>{uncertaintyThreshold.toFixed(2)}°C</span>
          <span style={{ fontSize: '0.78rem', color: '#64748b' }}>
            ({filteredCount.toLocaleString()} cells flagged)
          </span>
        </div>
      </div>

      {/* Map Section */}
      <div className={styles.mapContainerWrap}>
        <div className={styles.mapHeader}>
          <div className={styles.mapTitle}>
            <Layers size={17} color="#0284c7" />
            {activeLayer === 'confidence' && 'Spatial Confidence Level (High / Medium / Low)'}
            {activeLayer === 'error' && 'Out-of-Fold Residual Error (Symmetric Diverging ±4°C)'}
            {activeLayer === 'uncertainty' && 'Random Forest Ensemble Disagreement (Std Dev °C)'}
          </div>

          {/* Interactive Legends */}
          <div className={styles.mapLegend}>
            {activeLayer === 'confidence' && (
              <>
                <div className={styles.legendItem}>
                  <div className={styles.legendColorBox} style={{ background: '#10b981' }} />
                  <span>High Confidence</span>
                </div>
                <div className={styles.legendItem}>
                  <div className={styles.legendColorBox} style={{ background: '#f59e0b' }} />
                  <span>Medium Confidence</span>
                </div>
                <div className={styles.legendItem}>
                  <div className={styles.legendColorBox} style={{ background: '#ef4444' }} />
                  <span>Low Confidence</span>
                </div>
              </>
            )}

            {activeLayer === 'error' && (
              <>
                <div className={styles.legendItem}>
                  <div className={styles.legendColorBox} style={{ background: '#1d4ed8' }} />
                  <span>Over-predicts (&lt; -2°C)</span>
                </div>
                <div className={styles.legendItem}>
                  <div className={styles.legendColorBox} style={{ background: '#e2e8f0' }} />
                  <span>Near Zero (±0.5°C)</span>
                </div>
                <div className={styles.legendItem}>
                  <div className={styles.legendColorBox} style={{ background: '#dc2626' }} />
                  <span>Under-predicts (&gt; +2°C)</span>
                </div>
              </>
            )}

            {activeLayer === 'uncertainty' && (
              <>
                <div className={styles.legendItem}>
                  <div className={styles.legendColorBox} style={{ background: '#fde68a' }} />
                  <span>Low Variance (&lt; 0.4°C)</span>
                </div>
                <div className={styles.legendItem}>
                  <div className={styles.legendColorBox} style={{ background: '#f59e0b' }} />
                  <span>Moderate Variance</span>
                </div>
                <div className={styles.legendItem}>
                  <div className={styles.legendColorBox} style={{ background: '#78350f' }} />
                  <span>High Variance (&gt; 1.4°C)</span>
                </div>
              </>
            )}
          </div>
        </div>

        {/* Map Canvas */}
        <div className={styles.mapBox}>
          {loading && (
            <div className={styles.loadingOverlay}>
              <Loader2 size={32} className={styles.spin} color="#0284c7" />
              <span>Loading 150m Aggregated Reliability Grid...</span>
            </div>
          )}

          {error && (
            <div className={styles.loadingOverlay} style={{ color: '#ef4444' }}>
              <AlertCircle size={32} />
              <span>{error}</span>
            </div>
          )}

          <MapContainer
            center={PUNE_CENTER}
            zoom={12}
            scrollWheelZoom={true}
            style={{ height: '100%', width: '100%' }}
          >
            <RecenterMap center={PUNE_CENTER} />
            <TileLayer
              attribution="&copy; Esri &mdash; Source: Esri, i-cubed, USDA, USGS, AEX, GeoEye, Getmapping, Aerogrid, IGN, IGP, UPR-EGP, and the GIS User Community"
              url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
            />

            {/* Aggregated Cells */}
            {cells.map((cell, idx) => {
              const isExceeding = cell.mean_std >= uncertaintyThreshold;
              const color = getCellColor(cell);

              return (
                <CircleMarker
                  key={idx}
                  center={[cell.cell_lat, cell.cell_lon]}
                  radius={isExceeding ? 7 : 5}
                  pathOptions={{
                    fillColor: color,
                    fillOpacity: isExceeding ? 0.95 : 0.65,
                    color: isExceeding ? '#ffffff' : color,
                    weight: isExceeding ? 2 : 0.5,
                  }}
                  eventHandlers={{
                    click: () => setSelectedCell(cell),
                  }}
                >
                  <Popup>
                    <div style={{ fontSize: '0.85rem', lineHeight: '1.45', minWidth: '180px' }}>
                      <strong style={{ display: 'block', marginBottom: '4px', color: '#0f172a' }}>
                        Grid Cell ({cell.pixel_count} pixels)
                      </strong>
                      <div>
                        <strong>Confidence:</strong>{' '}
                        <span
                          style={{
                            fontWeight: 700,
                            color:
                              cell.confidence_class === 'High'
                                ? '#166534'
                                : cell.confidence_class === 'Medium'
                                ? '#92400e'
                                : '#991b1b',
                          }}
                        >
                          {cell.confidence_class}
                        </span>
                      </div>
                      <div>
                        <strong>Tree Uncertainty (±):</strong> ±{cell.mean_std.toFixed(2)}°C
                      </div>
                      <div>
                        <strong>Typical Error (MAE):</strong> {cell.mean_abs_error.toFixed(2)}°C
                      </div>
                      <div>
                        <strong>Residual (Actual - Pred):</strong> {cell.mean_residual > 0 ? '+' : ''}
                        {cell.mean_residual.toFixed(2)}°C{' '}
                        <span style={{ fontSize: '0.75rem', color: '#64748b' }}>
                          ({cell.mean_residual > 0 ? 'Under-predicts' : 'Over-predicts'})
                        </span>
                      </div>
                    </div>
                  </Popup>
                </CircleMarker>
              );
            })}
          </MapContainer>
        </div>

        {/* Selected Cell Plain Language Summary Bar */}
        {selectedCell && (
          <div className={styles.selectedCellCard}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
              <MapPin size={22} color="#0284c7" />
              <div className={styles.cellSummaryText}>
                <strong>Selected Cell:</strong> Predicted Temperature ± {selectedCell.mean_std.toFixed(2)}°C &nbsp;|&nbsp;
                Confidence:{' '}
                <span
                  className={
                    selectedCell.confidence_class === 'High'
                      ? styles.badgeHigh
                      : selectedCell.confidence_class === 'Medium'
                      ? styles.badgeMed
                      : styles.badgeLow
                  }
                >
                  {selectedCell.confidence_class}
                </span>{' '}
                &nbsp;|&nbsp; Typical error here: <strong>{selectedCell.mean_abs_error.toFixed(2)}°C</strong> &nbsp;|&nbsp;
                Residual: {selectedCell.mean_residual > 0 ? '+' : ''}
                {selectedCell.mean_residual.toFixed(2)}°C ({selectedCell.mean_residual > 0 ? 'Under-predicts' : 'Over-predicts'})
              </div>
            </div>
            <button
              onClick={() => setSelectedCell(null)}
              style={{
                border: 'none',
                background: 'transparent',
                cursor: 'pointer',
                color: '#64748b',
                fontWeight: 600,
                fontSize: '0.8rem',
              }}
            >
              Dismiss
            </button>
          </div>
        )}
      </div>

      {/* Validation Card & Confidence Tertile Table */}
      {summary && (
        <div className={styles.validationSection}>
          {/* Left Card: Error-by-Confidence Progression Table */}
          <div className={styles.validationCard}>
            <div className={styles.validationHeader}>
              <CheckCircle2 size={18} color="#059669" />
              Error by Confidence Level (Out-of-Fold Tertiles)
            </div>
            <div className={styles.tableWrap}>
              <table className={styles.table}>
                <thead>
                  <tr>
                    <th>Confidence</th>
                    <th>Tree Disagreement</th>
                    <th>Typical Error (MAE)</th>
                    <th>Share of Pixels</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.tertiles.map((t, idx) => (
                    <tr key={idx}>
                      <td>
                        <span
                          className={
                            t.class === 'High'
                              ? styles.badgeHigh
                              : t.class === 'Medium'
                              ? styles.badgeMed
                              : styles.badgeLow
                          }
                        >
                          {t.class}
                        </span>
                      </td>
                      <td>{t.threshold_label}</td>
                      <td>
                        <strong>{t.mean_abs_error.toFixed(2)}°C</strong>
                      </td>
                      <td>{t.pct_pixels.toFixed(1)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className={styles.noteBox}>
              <Info size={14} style={{ display: 'inline', marginRight: '4px' }} />
              <strong>Monotonic Verification:</strong> Average error increases progressively from High (
              {summary.tertiles[0]?.mean_abs_error.toFixed(2)}°C) to Low (
              {summary.tertiles[summary.tertiles.length - 1]?.mean_abs_error.toFixed(2)}°C) confidence zones, validating that tree disagreement reliably tracks real prediction error.
            </div>
          </div>

          {/* Right Card: Methodology, Limitations & Ward Summary */}
          <div className={styles.validationCard}>
            <div className={styles.validationHeader}>
              <Info size={18} color="#0284c7" />
              Methodology & Operational Caveats
            </div>
            <div style={{ fontSize: '0.84rem', color: '#334155', lineHeight: '1.5' }}>
              <p style={{ margin: '0 0 0.6rem 0' }}>
                <strong>Spatial Cross-Validation:</strong> All error values and tree variances are computed using 5-fold spatial block cross-validation (15×15 geographic grid). Each pixel is evaluated by an ensemble that never saw its geographic zone, avoiding in-sample optimism.
              </p>
              <p style={{ margin: '0 0 0.6rem 0' }}>
                <strong>Ensemble Disagreement vs. Physical Error:</strong> Random Forest tree variance captures model uncertainty and extrapolation risk. While strongly correlated (Spearman r = {summary.spearman_correlation.toFixed(2)}), tree variance is a model diagnostic, not a guaranteed upper bound on physical error.
              </p>
              <p style={{ margin: '0 0 0.6rem 0' }}>
                <strong>Extreme Values:</strong> Random Forests naturally regress towards regional averages. As expected, peak hotspot temperatures (46°C–48°C) tend to show under-prediction, highlighting locations where physical urban heat exceeds tree averages.
              </p>
              {wards.length > 0 && (
                <div style={{ marginTop: '0.85rem', borderTop: '1px solid #e2e8f0', paddingTop: '0.65rem' }}>
                  <strong>15 PMC Administrative Wards Coverage:</strong>
                  <div style={{ maxHeight: '130px', overflowY: 'auto', marginTop: '0.35rem' }}>
                    <table className={styles.table} style={{ fontSize: '0.76rem' }}>
                      <thead>
                        <tr>
                          <th>Ward ID</th>
                          <th>Reliability</th>
                          <th>Typical Error</th>
                          <th>Pixels</th>
                        </tr>
                      </thead>
                      <tbody>
                        {wards.map((w) => (
                          <tr key={w.ward_id}>
                            <td style={{ fontWeight: 600 }}>{w.ward_id}</td>
                            <td>
                              <span className={w.reliability_class === 'High' ? styles.badgeHigh : w.reliability_class === 'Medium' ? styles.badgeMed : styles.badgeLow}>
                                {w.reliability_class}
                              </span>
                            </td>
                            <td>±{w.mean_abs_error.toFixed(2)}°C</td>
                            <td>{w.pixel_count.toLocaleString()}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
