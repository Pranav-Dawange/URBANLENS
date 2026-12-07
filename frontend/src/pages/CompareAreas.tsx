import { useState, useEffect, useCallback } from 'react';
import {
  LoaderCircle,
  GitCompareArrows,
  PlusCircle,
  X,
  ChartNoAxesCombined,
  Thermometer,
  Leaf,
  Building2,
  Users,
  ShieldAlert,
} from 'lucide-react';
import { ICON_SIZES, ICON_STROKE, ICON_COLORS, IconBadge } from '../components/IconSystem';
import { getWards, getWard, type Ward } from '../api/api';
import { useApi } from '../hooks/useApi';
import styles from './CompareAreas.module.css';

const WARD_COLORS: string[] = ['#2DD4BF', '#7DD3FC', '#A78BFA'];

function cleanWardName(name: string): string {
  return name.replace(/^Admin Ward \d+\s*/i, '').replace(/^- /, '');
}

function round2(val: number | null | undefined): string {
  if (val == null) return 'N/A';
  return val.toFixed(2);
}

export default function CompareAreas() {
  // We allow comparing 2 or 3 wards. Initialize with 2 slots.
  const [selectedIds, setSelectedIds] = useState<string[]>(['', '']);
  
  // To populate the dropdown options
  const { data: allWards, loading: wardsLoading, error: wardsError, execute: fetchWards } = useApi(useCallback(getWards, []));
  
  // Data for the currently selected wards
  const [comparisonData, setComparisonData] = useState<(Ward | null)[]>([]);
  const [loadingComparison, setLoadingComparison] = useState(false);
  const [comparisonError, setComparisonError] = useState<string | null>(null);

  useEffect(() => {
    fetchWards();
  }, [fetchWards]);

  // When selectedIds change, fetch the individual ward data
  useEffect(() => {
    let cancelled = false;
    async function loadComparisons() {
      // Create an array of nulls matching the length of selectedIds
      const newData: (Ward | null)[] = Array(selectedIds.length).fill(null);
      
      const validIds = selectedIds.filter(id => id.trim() !== '');
      if (validIds.length === 0) {
        if (!cancelled) setComparisonData(newData);
        return;
      }

      setLoadingComparison(true);
      setComparisonError(null);
      
      try {
        // Fetch only the selected IDs, preserving their order via index mapping
        const fetchPromises = selectedIds.map(async (id) => {
          if (!id) return null;
          return await getWard(id);
        });
        
        const results = await Promise.all(fetchPromises);
        if (!cancelled) setComparisonData(results);
      } catch (err) {
        if (!cancelled) {
          setComparisonError(err instanceof Error ? err.message : 'Failed to fetch comparison data');
        }
      } finally {
        if (!cancelled) setLoadingComparison(false);
      }
    }
    
    loadComparisons();
    return () => { cancelled = true; };
  }, [selectedIds]);

  const handleSelectWard = (index: number, newId: string) => {
    setSelectedIds(prev => {
      const next = [...prev];
      next[index] = newId;
      return next;
    });
  };

  const addWardColumn = () => {
    if (selectedIds.length < 3) {
      setSelectedIds(prev => [...prev, '']);
    }
  };

  const removeWardColumn = (index: number) => {
    if (selectedIds.length > 2) {
      setSelectedIds(prev => prev.filter((_, i) => i !== index));
    }
  };

  // Metrics to display
  const metrics = [
    { key: 'mean_predicted_lst', label: 'Predicted LST (°C)', format: round2, icon: <Thermometer size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.orange} /> },
    { key: 'mean_ndvi', label: 'NDVI (Vegetation)', format: round2, icon: <Leaf size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.green} /> },
    { key: 'mean_ndbi', label: 'NDBI (Built-up)', format: round2, icon: <Building2 size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.blue} /> },
    { key: 'mean_population', label: 'Population', format: (val: number | null | undefined) => val != null ? Math.round(val).toLocaleString() : 'N/A', icon: <Users size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.muted} /> },
    { key: 'priority_score', label: 'Priority Score', format: (val: number | null | undefined) => val != null ? `${round2(val)} / 1.0` : 'Not Available', icon: <ShieldAlert size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.red} /> }
  ] as const;

  const loadedWards = comparisonData
    .map((ward, idx) => (ward ? { ward, idx, color: WARD_COLORS[idx] ?? '#38BDF8' } : null))
    .filter((entry): entry is { ward: Ward; idx: number; color: string } => entry !== null);

  const getMetricValueColor = (metricKey: (typeof metrics)[number]['key'], val: number | null | undefined): string | undefined => {
    if (val == null) return undefined;
    if (metricKey === 'mean_predicted_lst') {
      const vals = loadedWards.map(e => e.ward.mean_predicted_lst).filter((v): v is number => v != null);
      const maxLst = vals.length > 0 ? Math.max(...vals) : val;
      const minLst = vals.length > 0 ? Math.min(...vals) : val;
      if ((vals.length > 1 && val === maxLst && maxLst > minLst) || val >= 38.0) {
        return '#F87171';
      }
      return '#F1F5F9';
    }
    if (metricKey === 'mean_ndvi') {
      const vals = loadedWards.map(e => e.ward.mean_ndvi).filter((v): v is number => v != null);
      const maxNdvi = vals.length > 0 ? Math.max(...vals) : val;
      const minNdvi = vals.length > 0 ? Math.min(...vals) : val;
      if (vals.length > 1 && val === maxNdvi && maxNdvi > minNdvi) {
        return '#34D399';
      }
      return '#F1F5F9';
    }
    if (metricKey === 'mean_ndbi') {
      if (val >= 0.05) return '#F59E0B';
      return '#F1F5F9';
    }
    if (metricKey === 'priority_score') {
      if (val >= 0.65) return '#F87171';
      return '#F1F5F9';
    }
    return '#F1F5F9';
  };

  // Indicator Comparison grouped chart geometry
  const chartIndicators = [
    {
      label: 'Predicted LST (°C)',
      getPlotVal: (w: Ward) => w.mean_predicted_lst ?? 0,
      getDisplayVal: (w: Ward) => `${round2(w.mean_predicted_lst)} °C`,
    },
    {
      label: 'NDVI (×100)',
      getPlotVal: (w: Ward) => (w.mean_ndvi ?? 0) * 100,
      getDisplayVal: (w: Ward) => round2((w.mean_ndvi ?? 0) * 100),
    },
    {
      label: 'NDBI (×100)',
      getPlotVal: (w: Ward) => Math.max(0, (w.mean_ndbi ?? 0) * 100),
      getDisplayVal: (w: Ward) => round2((w.mean_ndbi ?? 0) * 100),
    },
    {
      label: 'Population',
      getPlotVal: (w: Ward) => w.mean_population ?? 0,
      getDisplayVal: (w: Ward) => Math.round(w.mean_population ?? 0).toLocaleString(),
    },
    {
      label: 'Priority (×10)',
      getPlotVal: (w: Ward) => (w.priority_score ?? 0) * 10,
      getDisplayVal: (w: Ward) => round2((w.priority_score ?? 0) * 10),
    },
  ];

  const allPlottedValues = loadedWards.flatMap(({ ward }) =>
    chartIndicators.map(ind => ind.getPlotVal(ward))
  );
  const rawMax = allPlottedValues.length > 0 ? Math.max(...allPlottedValues) : 40;
  const yMax = rawMax <= 40 ? 40 : Math.ceil(rawMax / 20) * 20;
  const yTicks = yMax === 40 ? [0, 15, 30, 40] : [0, Math.round(yMax / 3), Math.round((2 * yMax) / 3), yMax];

  const svgWidth = 760;
  const svgHeight = 225;
  const padLeft = 48;
  const padRight = 24;
  const padTop = 20;
  const padBottom = 36;
  const plotW = svgWidth - padLeft - padRight;
  const plotH = svgHeight - padTop - padBottom;
  const groupW = plotW / chartIndicators.length;

  return (
    <div className={styles.pageWrap}>
      <header className={styles.pageHeader}>
        <h1>Comparative Assessment</h1>
        <p>Side-by-side environmental and thermal risk comparison of Pune Wards.</p>
      </header>

      {/* Selector Section */}
      <section className={styles.card}>
        <div className={styles.cardTitleGroup}>
          <IconBadge tone="cyan" variant="heading">
            <GitCompareArrows size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
          </IconBadge>
          <h2 style={{ fontSize: '0.96rem', fontWeight: 700, color: '#F1F5F9', margin: 0 }}>
            Select Wards to Compare
          </h2>
        </div>
        
        {wardsLoading ? (
          <div className={styles.loadingState}><LoaderCircle size={ICON_SIZES.md} strokeWidth={ICON_STROKE} className={styles.spin} /> Loading wards...</div>
        ) : wardsError ? (
          <div className={styles.errorState}>Failed to load wards: {wardsError}</div>
        ) : (
          <div className={styles.compareControlsRow}>
            {selectedIds.map((id, idx) => (
              <div key={idx} className={styles.compareSelectorCol}>
                <div className={styles.selectorHeaderRow}>
                  <label className={styles.label}>Ward {idx + 1}</label>
                  {selectedIds.length > 2 && (
                    <button 
                      type="button"
                      className={styles.iconBtn} 
                      onClick={() => removeWardColumn(idx)}
                      title="Remove column"
                      aria-label={`Remove Ward ${idx + 1}`}
                    >
                      <X size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
                    </button>
                  )}
                </div>
                <select 
                  className={styles.select}
                  value={id}
                  onChange={(e) => handleSelectWard(idx, e.target.value)}
                >
                  <option value="">-- Select Ward --</option>
                  {allWards?.map(w => (
                    <option 
                      key={w.ward_id} 
                      value={w.ward_id}
                      disabled={selectedIds.includes(w.ward_id) && id !== w.ward_id}
                    >
                      {cleanWardName(w.ward_name)}
                    </option>
                  ))}
                </select>
              </div>
            ))}

            {selectedIds.length < 3 && (
              <div className={styles.addBtnWrap}>
                <button type="button" className={`${styles.btnSecondary} ul-icon-interactive`} onClick={addWardColumn}>
                  <PlusCircle size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.teal} /> Add Ward
                </button>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Comparison Table Section */}
      {comparisonError ? (
        <div className={styles.errorState}>Error fetching ward details: {comparisonError}</div>
      ) : loadingComparison ? (
        <div className={styles.card}>
          <div className={styles.loadingState}><LoaderCircle size={ICON_SIZES.md} strokeWidth={ICON_STROKE} className={styles.spin} /> Fetching comparison data...</div>
        </div>
      ) : (
        <>
          <section className={styles.tableCard}>
            <div className={styles.tableScroller}>
              <table className={styles.compareTable}>
                <thead>
                  <tr>
                    <th className={styles.metricColHeader} style={{ width: '28%' }}>Metric</th>
                    {selectedIds.map((_, idx) => {
                      const ward = comparisonData[idx];
                      const wardColor = WARD_COLORS[idx] ?? '#38BDF8';
                      return (
                        <th
                          key={idx}
                          style={{
                            width: `${72 / selectedIds.length}%`,
                            color: ward ? wardColor : '#64748B',
                          }}
                        >
                          {ward ? cleanWardName(ward.ward_name) : '—'}
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>
                  {metrics.map(metric => (
                    <tr key={metric.key}>
                      <td className={styles.metricLabel}>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '0.5rem' }}>
                          {metric.icon}
                          <span>{metric.label}</span>
                        </span>
                      </td>
                      {selectedIds.map((_, idx) => {
                        const ward = comparisonData[idx];
                        if (!ward) return <td key={idx} className={styles.emptyCell}>-</td>;
                        const val = ward[metric.key];
                        const valColor = getMetricValueColor(metric.key, val);
                        return (
                          <td
                            key={idx}
                            className={styles.metricValue}
                            style={valColor ? { color: valColor } : undefined}
                          >
                            {metric.format(val)}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* Indicator Comparison Grouped Bar Chart */}
          <section className={styles.card}>
            <div className={styles.cardHeader}>
              <div className={styles.cardTitleGroup}>
                <IconBadge tone="teal" variant="heading">
                  <ChartNoAxesCombined size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
                </IconBadge>
                <h2>Indicator Comparison</h2>
              </div>
              {loadedWards.length > 0 && (
                <div className={styles.chartLegend}>
                  {loadedWards.map(({ ward, idx, color }) => (
                    <span key={`${ward.ward_id}-${idx}`} className={styles.legendItem}>
                      <span className={styles.legendDot} style={{ background: color }} />
                      <span>{cleanWardName(ward.ward_name)}</span>
                    </span>
                  ))}
                </div>
              )}
            </div>

            {loadedWards.length === 0 ? (
              <div className={styles.chartEmpty}>
                Select wards above to render the side-by-side indicator bar chart.
              </div>
            ) : (
              <div className={styles.chartWrap}>
                <svg
                  className={styles.chartSvg}
                  viewBox={`0 0 ${svgWidth} ${svgHeight}`}
                  role="img"
                  aria-label="Indicator Comparison grouped bar chart"
                >
                  {yTicks.map((tick) => {
                    const y = padTop + plotH - (tick / yMax) * plotH;
                    return (
                      <g key={tick}>
                        <line
                          x1={padLeft}
                          y1={y}
                          x2={svgWidth - padRight}
                          y2={y}
                          className={tick === 0 ? styles.chartAxisLine : styles.chartGridLine}
                        />
                        <text
                          x={padLeft - 8}
                          y={y + 3.5}
                          textAnchor="end"
                          className={styles.chartAxisText}
                        >
                          {tick}
                        </text>
                      </g>
                    );
                  })}

                  {chartIndicators.map((ind, gIdx) => {
                    const groupCenter = padLeft + gIdx * groupW + groupW / 2;
                    const barW = loadedWards.length === 3 ? 18 : 22;
                    const barGap = 6;
                    const totalGroupBarsW = loadedWards.length * barW + (loadedWards.length - 1) * barGap;
                    const startX = groupCenter - totalGroupBarsW / 2;

                    return (
                      <g key={ind.label}>
                        {loadedWards.map(({ ward, idx, color }, bIdx) => {
                          const rawVal = ind.getPlotVal(ward);
                          const clampedVal = Math.max(0, Math.min(yMax, rawVal));
                          const barH = (clampedVal / yMax) * plotH;
                          const x = startX + bIdx * (barW + barGap);
                          const y = padTop + plotH - barH;
                          return (
                            <rect
                              key={`${ind.label}-${ward.ward_id}-${idx}`}
                              x={x}
                              y={y}
                              width={barW}
                              height={Math.max(barH, rawVal > 0 ? 2 : 0)}
                              fill={color}
                              rx={4}
                              ry={4}
                            >
                              <title>{`${cleanWardName(ward.ward_name)} — ${ind.label}: ${ind.getDisplayVal(ward)}`}</title>
                            </rect>
                          );
                        })}
                        <text
                          x={groupCenter}
                          y={padTop + plotH + 20}
                          textAnchor="middle"
                          className={styles.chartCategoryText}
                        >
                          {ind.label}
                        </text>
                      </g>
                    );
                  })}
                </svg>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
