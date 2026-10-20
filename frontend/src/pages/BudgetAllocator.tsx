import { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import {
  Download,
  RotateCcw,
  AlertTriangle,
  Info,
  Check,
  ChevronDown,
  X,
  Layers,
  ArrowUpDown,
  BarChart3,
  MapPin,
  SlidersHorizontal,
  Sparkles,
  ShieldCheck,
  Coins,
  TrendingDown,
  Building2,
} from 'lucide-react';
import { MapContainer, TileLayer, GeoJSON, useMap, ZoomControl } from 'react-leaflet';
import L, { type Layer } from 'leaflet';

// ── Auto-fit ward bounds helper ───────────────────────────────────────────
function AutoFitWards({ data }: { data: any }) {
  const map = useMap();
  useEffect(() => {
    if (!data) return;
    try {
      const geoLayer = L.geoJSON(data);
      const bounds = geoLayer.getBounds();
      if (bounds.isValid()) {
        map.fitBounds(bounds, { padding: [16, 16], maxZoom: 13 });
      }
    } catch {
      // ignore
    }
  }, [map, data]);
  return null;
}
import {
  getBudgetCatalog,
  solveBudgetOptimization,
  getWardsGeoJson,
  type BudgetCatalog,
  type SolveBudgetResponse,
  type WardAllocation,
  type WardProperties,
} from '../api/api';
import styles from './BudgetAllocator.module.css';

// ---------------------------------------------------------------------------
// Constants & Color Schemes
// ---------------------------------------------------------------------------
const PUNE_CENTRE: [number, number] = [18.5204, 73.8567];
const DEFAULT_ZOOM = 11;

const INTERVENTION_CONFIG: Record<
  string,
  { label: string; color: string; unitLabel: string; costCr: number }
> = {
  urban_forestry: {
    label: 'Urban Forestry',
    color: '#10b981',
    unitLabel: 'ha',
    costCr: 0.15,
  },
  cool_roofs: {
    label: 'Cool Roofs',
    color: '#3b82f6',
    unitLabel: '10k m²',
    costCr: 0.12,
  },
  cool_pavements: {
    label: 'Cool Pavements',
    color: '#64748b',
    unitLabel: 'km',
    costCr: 0.28,
  },
  water_mist: {
    label: 'Misting Nodes',
    color: '#06b6d4',
    unitLabel: 'nodes',
    costCr: 0.085,
  },
  green_transit: {
    label: 'Transit Shelters',
    color: '#0d9488',
    unitLabel: 'shelters',
    costCr: 0.045,
  },
};

const STRATEGIES: Array<{
  key: 'equity' | 'vulnerable' | 'utilitarian' | 'cooling';
  label: string;
}> = [
  { key: 'equity', label: 'Equitable Distribution' },
  { key: 'vulnerable', label: 'Vulnerable Population' },
  { key: 'utilitarian', label: 'Citizen Density Focus' },
  { key: 'cooling', label: 'Maximum Thermal Cooling' },
];

const PRESETS = [
  { label: '₹5 Cr (Pilot)', value: 5 },
  { label: '₹15 Cr (Priority)', value: 15 },
  { label: '₹30 Cr (Standard)', value: 30 },
  { label: '₹50 Cr (Comprehensive)', value: 50 },
];

function formatIndianNumber(num: number | null | undefined): string {
  if (num === null || num === undefined || isNaN(num)) return '0';
  return Math.round(num).toLocaleString('en-IN');
}

function formatCompactIndian(num: number): string {
  if (num >= 10000000) return `${(num / 10000000).toFixed(2)} Cr`;
  if (num >= 100000) return `${(num / 100000).toFixed(1)} L`;
  return Math.round(num).toLocaleString('en-IN');
}

function cleanWardName(name: string): string {
  return name.replace(/^Admin Ward \d+\s*/i, '').replace(/^- /, '');
}

function normalizeKey(str: string): string {
  return str.toLowerCase().replace(/[^a-z0-9]/g, '');
}

// ---------------------------------------------------------------------------
// Main Component
// ---------------------------------------------------------------------------
export default function BudgetAllocator() {
  // Catalog & GeoJSON
  const [catalog, setCatalog] = useState<BudgetCatalog | null>(null);
  const [geoJsonData, setGeoJsonData] = useState<GeoJSON.FeatureCollection<GeoJSON.Geometry, WardProperties> | null>(null);
  const [initialLoading, setInitialLoading] = useState(true);

  // Form Controls State
  const [budgetCr, setBudgetCr] = useState<number>(25.0);
  const [strategy, setStrategy] = useState<'equity' | 'vulnerable' | 'utilitarian' | 'cooling'>('equity');

  // Priority protection toggle
  const [protectPriority, setProtectPriority] = useState<boolean>(false);
  const [equityFloorPct, setEquityFloorPct] = useState<number>(50);
  const [topKWards, setTopKWards] = useState<number>(5);

  // Balance toggle
  const [keepBalanced, setKeepBalanced] = useState<boolean>(false);
  const [maxSharePct, setMaxSharePct] = useState<number>(60);

  // Collapsible tuning drawer state
  const [tuningOpen, setTuningOpen] = useState<boolean>(false);

  // Active interventions
  const [activeInterventions, setActiveInterventions] = useState<Record<string, boolean>>({
    urban_forestry: true,
    cool_roofs: true,
    cool_pavements: true,
    water_mist: true,
    green_transit: true,
  });

  // Ward inclusion filter
  const [selectedWardIds, setSelectedWardIds] = useState<string[]>(['all']);
  const [wardDropdownOpen, setWardDropdownOpen] = useState(false);
  const wardDropdownRef = useRef<HTMLDivElement>(null);

  // Solution State
  const [solution, setSolution] = useState<SolveBudgetResponse | null>(null);
  const [isSolving, setIsSolving] = useState<boolean>(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // UI Interactive States
  const [mapShadingMode, setMapShadingMode] = useState<'budget' | 'cooling'>('cooling');
  const [basemapType, setBasemapType] = useState<'satellite' | 'streets'>('satellite');
  const [selectedWardDetail, setSelectedWardDetail] = useState<WardAllocation | null>(null);
  const [sortField, setSortField] = useState<'allocated_budget_cr' | 'cooling_achieved_c' | 'priority_rank' | 'person_degrees_relieved' | 'ward_name'>('allocated_budget_cr');
  const [sortAsc, setSortAsc] = useState<boolean>(false);
  const [exportSuccess, setExportSuccess] = useState<boolean>(false);

  // Ref to cancel ongoing requests
  const abortControllerRef = useRef<AbortController | null>(null);
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const isFirstLoadRef = useRef(true);

  // Close ward dropdown when clicking outside
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (wardDropdownRef.current && !wardDropdownRef.current.contains(event.target as Node)) {
        setWardDropdownOpen(false);
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  // 1. Initial Load: Catalog & GeoJSON
  useEffect(() => {
    let mounted = true;
    async function loadData() {
      try {
        const [catData, geoData] = await Promise.all([
          getBudgetCatalog(),
          getWardsGeoJson().catch(() => null),
        ]);
        if (!mounted) return;
        setCatalog(catData);
        setGeoJsonData(geoData);
      } catch (err: any) {
        if (!mounted) return;
        setErrorMessage(err?.response?.data?.detail || err.message || 'Failed to load catalog');
      } finally {
        if (mounted) setInitialLoading(false);
      }
    }
    loadData();
    return () => {
      mounted = false;
    };
  }, []);

  // 2. Solve Function
  const executeSolve = useCallback(
    async (overrideBudget?: number, overrideStrategy?: 'equity' | 'vulnerable' | 'utilitarian' | 'cooling') => {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
      const controller = new AbortController();
      abortControllerRef.current = controller;

      // Construct weights
      const weights: Record<string, number> = {};
      let anyInterventionActive = false;
      Object.entries(activeInterventions).forEach(([k, active]) => {
        weights[k] = active ? 1.0 : 0.0;
        if (active) anyInterventionActive = true;
      });

      if (!anyInterventionActive || selectedWardIds.length === 0) {
        setSolution(null);
        return;
      }

      setIsSolving(true);
      setErrorMessage(null);

      try {
        const res = await solveBudgetOptimization(
          {
            total_budget_cr: overrideBudget !== undefined ? overrideBudget : budgetCr,
            optimization_mode: overrideStrategy !== undefined ? overrideStrategy : strategy,
            equity_floor_pct: protectPriority ? equityFloorPct : 0.0,
            top_priority_wards: protectPriority ? topKWards : 5,
            ward_inclusion: selectedWardIds.includes('all') ? ['all'] : selectedWardIds,
            intervention_weights: weights,
            max_share_pct: keepBalanced ? maxSharePct : null,
          },
          controller.signal
        );

        setSolution(res);
      } catch (err: any) {
        if (err.name === 'CanceledError' || err.name === 'AbortError') {
          return;
        }
        const detail = err?.response?.data?.detail || err.message || 'Optimization failed';
        setErrorMessage(typeof detail === 'string' ? detail : JSON.stringify(detail));
      } finally {
        setIsSolving(false);
      }
    },
    [
      budgetCr,
      strategy,
      protectPriority,
      equityFloorPct,
      topKWards,
      selectedWardIds,
      activeInterventions,
      keepBalanced,
      maxSharePct,
    ]
  );

  // Auto re-solve debounce (400ms) on controls change; immediate on first catalog load
  useEffect(() => {
    if (!catalog) return;
    if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);

    if (isFirstLoadRef.current) {
      isFirstLoadRef.current = false;
      debounceTimerRef.current = setTimeout(() => {
        executeSolve(25.0, 'equity');
      }, 0);
      return;
    }

    debounceTimerRef.current = setTimeout(() => {
      executeSolve();
    }, 400);

    return () => {
      if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);
    };
  }, [
    budgetCr,
    strategy,
    protectPriority,
    equityFloorPct,
    topKWards,
    keepBalanced,
    maxSharePct,
    activeInterventions,
    selectedWardIds,
    catalog,
    executeSolve,
  ]);

  // Lookup allocated ward by id or name
  const allocationMap = useMemo(() => {
    const map = new Map<string, WardAllocation>();
    if (!solution) return map;
    solution.ward_allocations.forEach((wa) => {
      map.set(wa.ward_id, wa);
      map.set(normalizeKey(wa.ward_name), wa);
    });
    return map;
  }, [solution]);

  // Sorted allocations for table
  const sortedAllocations = useMemo(() => {
    if (!solution) return [];
    return [...solution.ward_allocations].sort((a, b) => {
      let valA: any = a[sortField];
      let valB: any = b[sortField];
      if (sortField === 'ward_name') {
        return sortAsc ? a.ward_name.localeCompare(b.ward_name) : b.ward_name.localeCompare(a.ward_name);
      }
      return sortAsc ? valA - valB : valB - valA;
    });
  }, [solution, sortField, sortAsc]);

  // Active interventions that actually received budget allocation (> 0 Cr across the city)
  // Omits any empty columns that have 0 allocation
  const allocatedInterventionKeys = useMemo(() => {
    if (!solution || !solution.summary?.intervention_mix_cr) return [];
    return Object.keys(INTERVENTION_CONFIG).filter(
      (key) => (solution.summary.intervention_mix_cr[key] || 0) > 0.001
    );
  }, [solution]);

  // Max values for shading
  const { maxBudget, maxCooling } = useMemo(() => {
    if (!solution) return { maxBudget: 1, maxCooling: 1 };
    let b = 1;
    let c = 1;
    solution.ward_allocations.forEach((wa) => {
      if (wa.allocated_budget_cr > b) b = wa.allocated_budget_cr;
      if (wa.cooling_achieved_c > c) c = wa.cooling_achieved_c;
    });
    return { maxBudget: b, maxCooling: c };
  }, [solution]);

  // CSV Export Generator — fully compatible with Microsoft Excel, Google Sheets, & Windows
  const downloadCsv = () => {
    if (!solution || !solution.ward_allocations || solution.ward_allocations.length === 0) return;

    try {
      const dateStr = new Date().toISOString().split('T')[0];

      // Active interventions that have allocation > 0 across the city
      const activeInvKeys = Object.keys(INTERVENTION_CONFIG).filter((k) => {
        const total = solution.summary?.intervention_mix_cr?.[k] || 0;
        return total > 0.0001;
      });

      // Standard, meaningful column headers (no useless technical ward_id slug)
      const headers = [
        'Priority Rank',
        'Ward Name',
        'Allocated Budget (Cr)',
        'Cooling Relief (deg C)',
        'Baseline LST (deg C)',
        'Projected LST (deg C)',
        'Heat Relief (Person-Degrees)',
        'Vulnerable Relief (Person-Deg)',
        ...activeInvKeys.map((k) => `${INTERVENTION_CONFIG[k]?.label || k} (Cr)`),
      ];

      const escapeCell = (val: any) => {
        if (val === null || val === undefined) return '""';
        const str = String(val).replace(/"/g, '""');
        return `"${str}"`;
      };

      const rows = solution.ward_allocations.map((w) => [
        escapeCell(w.priority_rank ? `#${w.priority_rank}` : ''),
        escapeCell(cleanWardName(w.ward_name)),
        (w.allocated_budget_cr ?? 0).toFixed(2),
        (w.cooling_achieved_c ?? 0).toFixed(2),
        (w.baseline_lst_c ?? 0).toFixed(1),
        (w.post_intervention_lst_c ?? 0).toFixed(1),
        Math.round(w.person_degrees_relieved ?? 0),
        Math.round(w.vulnerable_person_degrees_relieved ?? 0),
        ...activeInvKeys.map((k) => (w.investments?.[k]?.cost_cr || 0).toFixed(2)),
      ]);

      const nWards = solution.ward_allocations.length || 1;
      const avgBaseline = solution.ward_allocations.reduce((s, w) => s + (w.baseline_lst_c || 0), 0) / nWards;
      const avgPost = solution.ward_allocations.reduce((s, w) => s + (w.post_intervention_lst_c || 0), 0) / nWards;

      // Summary total row with zero empty holes
      const summaryRow = [
        escapeCell('SUMMARY'),
        escapeCell('City-wide Total / Average'),
        (solution.summary?.total_budget_allocated_cr ?? 0).toFixed(2),
        (solution.summary?.city_average_cooling_c ?? 0).toFixed(2),
        avgBaseline.toFixed(1),
        avgPost.toFixed(1),
        Math.round(solution.summary?.total_person_degrees_relieved ?? 0),
        Math.round(solution.summary?.vulnerable_person_degrees_relieved ?? 0),
        ...activeInvKeys.map((k) => (solution.summary?.intervention_mix_cr?.[k] || 0).toFixed(2)),
      ];

      // Build standard CSV lines with CRLF for universal Windows/Excel compatibility
      const csvLines = [
        headers.map((h) => escapeCell(h)).join(','),
        ...rows.map((r) => r.join(',')),
        summaryRow.join(','),
      ];

      // Prepend UTF-8 BOM (\uFEFF) so Excel on Windows recognizes it as valid UTF-8 CSV
      const csvContent = '\uFEFF' + csvLines.join('\r\n');
      const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8' });

      // Clean filename
      const budgetVal = Math.round(solution.summary?.total_budget_requested_cr || 25);
      const mode = (solution.summary?.optimization_mode || 'equity').replace(/[^a-zA-Z0-9]/g, '_');
      const fileName = `UrbanLensAI_Budget_Allocation_${budgetVal}Cr_${mode}_${dateStr}.csv`;

      // Standard cross-browser trigger
      const nav = window.navigator as any;
      if (nav && nav.msSaveOrOpenBlob) {
        nav.msSaveOrOpenBlob(blob, fileName);
      } else {
        const url = window.URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.style.display = 'none';
        link.href = url;
        link.setAttribute('download', fileName);
        document.body.appendChild(link);
        link.click();

        setTimeout(() => {
          if (document.body.contains(link)) {
            document.body.removeChild(link);
          }
          window.URL.revokeObjectURL(url);
        }, 15000);
      }

      setExportSuccess(true);
      setTimeout(() => setExportSuccess(false), 3000);
    } catch (err) {
      console.error('Error generating CSV allocation export:', err);
    }
  };

  // Leaflet Polygon Styling — realistic transparent overlay on aerial imagery
  const getFeatureStyle = (feature: any) => {
    const props = feature.properties || {};
    const normName = normalizeKey(props.name || '');
    const alloc = allocationMap.get(props.ward_id) || allocationMap.get(normName);

    if (!alloc || alloc.allocated_budget_cr <= 0) {
      return {
        fillColor: '#0f172a',
        fillOpacity: basemapType === 'satellite' ? 0.45 : 0.25,
        color: basemapType === 'satellite' ? 'rgba(255, 255, 255, 0.45)' : '#cbd5e1',
        weight: 1.5,
        dashArray: '3, 4',
      };
    }

    if (mapShadingMode === 'budget') {
      const ratio = Math.min(1, alloc.allocated_budget_cr / maxBudget);
      return {
        fillColor: '#0284c7',
        fillOpacity: basemapType === 'satellite' ? 0.35 + 0.42 * ratio : 0.4 + 0.5 * ratio,
        color: basemapType === 'satellite' ? '#ffffff' : '#0369a1',
        weight: 2,
      };
    } else {
      const ratio = Math.min(1, alloc.cooling_achieved_c / maxCooling);
      return {
        fillColor: '#10b981',
        fillOpacity: basemapType === 'satellite' ? 0.35 + 0.42 * ratio : 0.4 + 0.5 * ratio,
        color: basemapType === 'satellite' ? '#ffffff' : '#059669',
        weight: 2,
      };
    }
  };

  const onEachWardFeature = (feature: any, layer: Layer) => {
    const props = feature.properties || {};
    const normName = normalizeKey(props.name || '');
    const alloc = allocationMap.get(props.ward_id) || allocationMap.get(normName);
    const wardName = cleanWardName(props.name || '');

    layer.bindTooltip(
      `<div style="font-family: system-ui, sans-serif; font-size: 11px; padding: 2px 4px; line-height: 1.4;">
        <strong style="color: #0f172a; font-size: 12px; display: block; margin-bottom: 2px;">${wardName}</strong>
        ${alloc && alloc.allocated_budget_cr > 0 ? `
          <div style="color: #0369a1; font-weight: 700;">
            Budget: ₹ ${alloc.allocated_budget_cr.toFixed(2)} Cr
          </div>
          <div style="color: #15803d; font-weight: 700;">
            Cooling: -${alloc.cooling_achieved_c.toFixed(2)} °C
          </div>
        ` : '<div style="color: #64748b;">Unfunded in this scenario</div>'}
      </div>`,
      { sticky: true, opacity: 0.95 }
    );

    layer.on({
      mouseover: (e) => {
        const target = e.target as any;
        target.setStyle({
          weight: 3,
          color: '#fbbf24',
          fillOpacity: 0.75,
        });
        target.bringToFront();
      },
      mouseout: (e) => {
        const target = e.target as any;
        target.setStyle(getFeatureStyle(feature));
      },
      click: () => {
        if (alloc) {
          setSelectedWardDetail(alloc);
        } else if (catalog) {
          const catW = catalog.wards.find((w) => w.ward_id === props.ward_id || normalizeKey(w.ward_name) === normName);
          if (catW) {
            setSelectedWardDetail({
              ward_id: catW.ward_id,
              ward_name: catW.ward_name,
              priority_rank: catW.priority_rank,
              allocated_budget_cr: 0,
              cooling_achieved_c: 0,
              baseline_lst_c: catW.baseline_lst_c,
              post_intervention_lst_c: catW.baseline_lst_c,
              person_degrees_relieved: 0,
              vulnerable_person_degrees_relieved: 0,
              investments: {},
            });
          }
        }
      },
    });
  };

  // Loading Skeleton State
  if (initialLoading) {
    return (
      <div className={styles.pageWrap}>
        <div className={styles.headerRow}>
          <div className={styles.titleArea}>
            <div style={{ width: '220px', height: '24px', background: '#e2e8f0', borderRadius: '8px' }} />
            <div style={{ width: '340px', height: '36px', background: '#e2e8f0', borderRadius: '12px' }} />
          </div>
        </div>
        <div style={{ height: '140px', background: '#ffffff', borderRadius: '20px', border: '1px solid #e2e8f0' }} />
        <div className={styles.bentoGrid}>
          {[1, 2, 3, 4, 5, 6].map((i) => (
            <div key={i} style={{ height: '90px', background: '#ffffff', borderRadius: '18px', border: '1px solid #e2e8f0' }} />
          ))}
        </div>
      </div>
    );
  }

  const allInterventionsOff = Object.values(activeInterventions).every((v) => !v);
  const noWardsSelected = selectedWardIds.length === 0;
  const activeTuningCount = (protectPriority ? 1 : 0) + (keepBalanced ? 1 : 0);

  return (
    <div className={styles.pageWrap}>
      {/* ── 1. Page Header ── */}
      <header className={styles.headerRow}>
        <div className={styles.titleArea}>
          <div className={styles.badgeRow}>
            <span className={styles.labBadge}>
              <Sparkles size={12} />
              COOLING OPTIMIZER
            </span>
            <span className={styles.fileRefBadge}>
              PUNE URBAN REGION · 15 WARDS
            </span>
          </div>

          <h1 className={styles.mainTitle}>
            <span className={styles.iconGradient}>
              <Building2 size={22} />
            </span>
            Ward Budget Allocator & Cooling Optimizer
          </h1>
          <p className={styles.mainSubtitle}>
            Allocates municipal cooling capital based on UrbanLensAI's Random Forest heat-vulnerability prioritization. All cooling figures are model-based projections.
          </p>
        </div>

        <div className={styles.headerActions}>
          <button
            className={styles.exportBtn}
            onClick={downloadCsv}
            disabled={!solution || solution.ward_allocations.length === 0}
            title="Download allocation plan in CSV format"
          >
            {exportSuccess ? (
              <>
                <Check size={14} style={{ color: '#16a34a' }} />
                <span>Exported (.CSV)!</span>
              </>
            ) : (
              <>
                <Download size={14} />
                <span>Export Allocation Plan (CSV)</span>
              </>
            )}
          </button>
        </div>
      </header>

      {/* ── 2. Error Banner ── */}
      {errorMessage && (
        <div className={styles.errorCard} role="alert">
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.65rem' }}>
            <AlertTriangle size={18} />
            <span>
              <strong>Optimization Error:</strong> {errorMessage}
            </span>
          </div>
          <button className={styles.exportBtn} style={{ padding: '0.35rem 0.75rem', fontSize: '0.75rem' }} onClick={() => executeSolve()}>
            <RotateCcw size={13} style={{ display: 'inline', marginRight: '4px' }} />
            Retry
          </button>
        </div>
      )}

      {/* ── 3. Minimalist Command Deck (Controls Island) ── */}
      <section className={styles.commandDeck}>
        {/* Tier 1: Core Primary Controls */}
        <div className={styles.deckPrimaryRow}>
          {/* Budget Dial */}
          <div className={styles.budgetBlock}>
            <div className={styles.budgetHeader}>
              <span className={styles.deckLabel}>Total Budget</span>
              <div className={styles.bigBudgetValue}>
                <span>₹ {budgetCr.toFixed(1)}</span>
                <span style={{ fontSize: '0.9rem', color: '#64748b', fontWeight: 600 }}>Cr</span>
              </div>
            </div>

            <div className={styles.budgetSliderRow}>
              <input
                type="range"
                className={styles.sleekSlider}
                min={1}
                max={50}
                step={0.5}
                value={budgetCr}
                onChange={(e) => setBudgetCr(parseFloat(e.target.value))}
              />
              <div className={styles.budgetInputBadge}>
                <span>₹</span>
                <input
                  type="number"
                  className={styles.budgetNumberInput}
                  min={1}
                  max={50}
                  step={0.5}
                  value={budgetCr}
                  onChange={(e) => {
                    const val = parseFloat(e.target.value);
                    if (!isNaN(val)) setBudgetCr(Math.max(1, Math.min(50, val)));
                  }}
                />
                <span style={{ color: '#64748b', fontSize: '0.75rem' }}>Cr</span>
              </div>
            </div>

            <div className={styles.presetPillRow}>
              {PRESETS.map((p) => (
                <button
                  key={p.value}
                  type="button"
                  className={`${styles.presetPill} ${budgetCr === p.value ? styles.presetPillActive : ''}`}
                  onClick={() => setBudgetCr(p.value)}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>

          {/* Strategy Segmented Switch */}
          <div className={styles.strategyBlock}>
            <span className={styles.deckLabel}>Strategy Objective</span>
            <div className={styles.pillSegmented}>
              {STRATEGIES.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  className={`${styles.strategyBtn} ${strategy === s.key ? styles.strategyBtnActive : ''}`}
                  onClick={() => setStrategy(s.key)}
                >
                  {s.label}
                </button>
              ))}
            </div>
            <div className={styles.strategyNote}>
              {strategy === 'equity'
                ? 'Equitable fund distribution across all 15 administrative wards.'
                : strategy === 'vulnerable'
                ? 'Prioritizes high-density wards with severe heat vulnerability.'
                : strategy === 'utilitarian'
                ? 'Maximizes total urban population receiving thermal relief.'
                : 'Maximizes city-wide net surface temperature reduction (°C).'}
            </div>
          </div>

          {/* Action & Tune Cluster */}
          <div className={styles.deckActionCluster}>
            <button
              type="button"
              className={`${styles.tuneToggleBtn} ${tuningOpen ? styles.tuneToggleBtnActive : ''}`}
              onClick={() => setTuningOpen(!tuningOpen)}
              title="Fine-tune priority floors and portfolio balance"
            >
              <SlidersHorizontal size={14} />
              <span>Tuning</span>
              {activeTuningCount > 0 && <span className={styles.tuneBadge}>{activeTuningCount}</span>}
            </button>

            <button
              type="button"
              className={styles.solveQuickBtn}
              onClick={() => {
                if (debounceTimerRef.current) clearTimeout(debounceTimerRef.current);
                executeSolve();
              }}
              disabled={isSolving || allInterventionsOff || noWardsSelected}
            >
              {isSolving ? (
                <>
                  <RotateCcw size={14} className={styles.pulseDot} />
                  <span>Optimizing…</span>
                </>
              ) : (
                <>
                  <Check size={14} />
                  <span>Solve</span>
                </>
              )}
            </button>
          </div>
        </div>

        {/* Collapsible Tuning Drawer (Minimal & Breathable) */}
        {tuningOpen && (
          <div className={styles.tuningDrawer}>
            {/* Priority Protection */}
            <div className={styles.tuningCard}>
              <div className={styles.tuningToggleHeader} onClick={() => setProtectPriority(!protectPriority)}>
                <span className={styles.tuningLabel}>
                  <ShieldCheck size={15} color="#0284c7" />
                  Protect priority wards
                </span>
                <div className={`${styles.switchTrack} ${protectPriority ? styles.switchTrackActive : ''}`}>
                  <div className={`${styles.switchThumb} ${protectPriority ? styles.switchThumbActive : ''}`} />
                </div>
              </div>

              {protectPriority && (
                <div className={styles.subSliderBlock}>
                  <div className={styles.subSliderMeta}>
                    <span>Minimum budget floor:</span>
                    <strong style={{ color: '#0284c7' }}>{equityFloorPct}%</strong>
                  </div>
                  <input
                    type="range"
                    className={styles.sleekSlider}
                    min={10}
                    max={100}
                    step={5}
                    value={equityFloorPct}
                    onChange={(e) => setEquityFloorPct(parseInt(e.target.value, 10))}
                  />
                  <div className={styles.subSliderMeta}>
                    <span>Reserved for top:</span>
                    <strong style={{ color: '#0284c7' }}>{topKWards} priority wards</strong>
                  </div>
                  <input
                    type="range"
                    className={styles.sleekSlider}
                    min={1}
                    max={15}
                    step={1}
                    value={topKWards}
                    onChange={(e) => setTopKWards(parseInt(e.target.value, 10))}
                  />
                </div>
              )}
            </div>

            {/* Keep Mix Balanced */}
            <div className={styles.tuningCard}>
              <div className={styles.tuningToggleHeader} onClick={() => setKeepBalanced(!keepBalanced)}>
                <span className={styles.tuningLabel}>
                  <Layers size={15} color="#0284c7" />
                  Keep the mix balanced
                </span>
                <div className={`${styles.switchTrack} ${keepBalanced ? styles.switchTrackActive : ''}`}>
                  <div className={`${styles.switchThumb} ${keepBalanced ? styles.switchThumbActive : ''}`} />
                </div>
              </div>

              {keepBalanced && (
                <div className={styles.subSliderBlock}>
                  <div className={styles.subSliderMeta}>
                    <span>Max share for any single intervention:</span>
                    <strong style={{ color: '#0284c7' }}>{maxSharePct}%</strong>
                  </div>
                  <input
                    type="range"
                    className={styles.sleekSlider}
                    min={20}
                    max={90}
                    step={5}
                    value={maxSharePct}
                    onChange={(e) => setMaxSharePct(parseInt(e.target.value, 10))}
                  />
                  <div style={{ fontSize: '0.7rem', color: '#64748b' }}>
                    Prevents a single intervention from consuming all funds.
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {/* Tier 2: Intervention Chips & Ward Filter Bar */}
        <div className={styles.interventionBar}>
          <div className={styles.interventionPillList}>
            <span style={{ fontSize: '0.72rem', fontWeight: 800, color: '#475569', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
              Interventions:
            </span>
            {Object.entries(INTERVENTION_CONFIG).map(([key, cfg]) => {
              const active = activeInterventions[key] ?? true;
              return (
                <button
                  key={key}
                  type="button"
                  className={`${styles.interventionChip} ${active ? styles.interventionChipActive : ''}`}
                  onClick={() =>
                    setActiveInterventions((prev) => ({
                      ...prev,
                      [key]: !prev[key],
                    }))
                  }
                >
                  <span
                    className={styles.chipDot}
                    style={{
                      background: active ? cfg.color : '#cbd5e1',
                    }}
                  />
                  <span>{cfg.label}</span>
                </button>
              );
            })}
            {Object.values(activeInterventions).some((v) => !v) && (
              <button
                type="button"
                className={styles.interventionChip}
                style={{ borderStyle: 'dashed', color: '#0284c7' }}
                onClick={() =>
                  setActiveInterventions({
                    urban_forestry: true,
                    cool_roofs: true,
                    cool_pavements: true,
                    water_mist: true,
                    green_transit: true,
                  })
                }
                title="Enable all 5 cooling interventions"
              >
                + Enable All
              </button>
            )}
          </div>

          {/* Ward Inclusion Filter Pill */}
          <div className={styles.wardDropdownWrap} ref={wardDropdownRef}>
            <button
              type="button"
              className={styles.wardDropdownTrigger}
              onClick={() => setWardDropdownOpen(!wardDropdownOpen)}
            >
              <span>
                {selectedWardIds.includes('all')
                  ? 'All 15 Wards'
                  : `${selectedWardIds.length} of 15 Wards`}
              </span>
              <ChevronDown size={14} />
            </button>

            {wardDropdownOpen && (
              <div className={styles.wardDropdownMenu}>
                <div className={styles.wardMenuHeader}>
                  <span>Select Ward Coverage</span>
                  <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
                    <span
                      style={{ color: '#0b3b60', fontWeight: 700, cursor: 'pointer' }}
                      onClick={() => setSelectedWardIds(['all'])}
                    >
                      All Wards
                    </span>
                    <span style={{ color: '#cbd5e1' }}>|</span>
                    <span
                      style={{ color: '#b91c1c', fontWeight: 700, cursor: 'pointer' }}
                      onClick={() => setSelectedWardIds([])}
                    >
                      Clear
                    </span>
                  </div>
                </div>
                <div
                  className={styles.wardMenuItem}
                  onClick={() => {
                    setSelectedWardIds(selectedWardIds.includes('all') ? [] : ['all']);
                  }}
                >
                  <input type="checkbox" readOnly checked={selectedWardIds.includes('all')} />
                  <strong>All 15 Wards</strong>
                </div>
                {catalog?.wards.map((w) => {
                  const allWardIds = (catalog?.wards || []).map((x) => x.ward_id);
                  const isChecked = selectedWardIds.includes('all') || selectedWardIds.includes(w.ward_id);
                  return (
                    <div
                      key={w.ward_id}
                      className={styles.wardMenuItem}
                      onClick={() => {
                        let next: string[];
                        if (selectedWardIds.includes('all')) {
                          next = allWardIds.filter((id) => id !== w.ward_id);
                        } else if (selectedWardIds.includes(w.ward_id)) {
                          next = selectedWardIds.filter((id) => id !== w.ward_id);
                        } else {
                          next = [...selectedWardIds, w.ward_id];
                          if (next.length >= allWardIds.length) {
                            next = ['all'];
                          }
                        }
                        setSelectedWardIds(next);
                      }}
                    >
                      <input type="checkbox" readOnly checked={isChecked} />
                      <span>{cleanWardName(w.ward_name)}</span>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </section>

      {/* ── 4. Empty State When Off ── */}
      {(allInterventionsOff || noWardsSelected) && (
        <div className={styles.emptyStateCard}>
          <AlertTriangle size={32} color="#f59e0b" />
          <h3 style={{ fontSize: '1.1rem', fontWeight: 700, color: '#0f172a', margin: 0 }}>
            No Active Parameters
          </h3>
          <p style={{ fontSize: '0.85rem', maxWidth: '420px', margin: 0 }}>
            {allInterventionsOff
              ? 'Please turn on at least one civil cooling intervention chip above to compute allocations.'
              : 'Please select at least one ward to compute optimal budget allocation.'}
          </p>
        </div>
      )}

      {/* ── 5. Bento Grid KPIs ── */}
      {solution && !allInterventionsOff && !noWardsSelected && (
        <>
          <div className={styles.bentoGrid}>
            {/* Card 1: Total Budget Allocated */}
            <div className={styles.bentoCard}>
              <div className={styles.bentoHeader}>
                <span className={styles.bentoLabel}>Sanctioned Outlay</span>
                <div className={styles.bentoIconWrap} style={{ background: '#e0f2fe', color: '#0b3b60' }}>
                  <Coins size={15} />
                </div>
              </div>
              <div className={styles.bentoValue} style={{ color: '#0b3b60' }}>
                ₹ {solution.summary.total_budget_allocated_cr.toFixed(2)}
                <span style={{ fontSize: '0.85rem', fontWeight: 700, marginLeft: '3px' }}>Cr</span>
              </div>
              <div className={styles.bentoSub}>
                {solution.summary.unallocated_cr > 0.05 ? (
                  <span style={{ color: '#b45309' }}>₹ {solution.summary.unallocated_cr.toFixed(2)} Cr unallocated</span>
                ) : (
                  <span style={{ color: '#15803d' }}>100% Capital Allocated</span>
                )}
              </div>
            </div>

            {/* Card 2: Projected City-wide Cooling */}
            <div className={styles.bentoCard}>
              <div className={styles.bentoHeader}>
                <span className={styles.bentoLabel}>Avg City Cooling</span>
                <div className={styles.bentoIconWrap} style={{ background: '#ecfdf5', color: '#15803d' }}>
                  <TrendingDown size={15} />
                </div>
              </div>
              <div className={styles.bentoValue} style={{ color: '#15803d' }}>
                -{solution.summary.city_average_cooling_c.toFixed(2)} °C
              </div>
              <div className={styles.bentoSub}>
                Simulated surface temp reduction
              </div>
            </div>

            {/* Card 3: Vulnerable Population Relief */}
            <div className={styles.bentoCard}>
              <div className={styles.bentoHeader}>
                <span className={styles.bentoLabel}>Vulnerable Relief</span>
                <div className={styles.bentoIconWrap} style={{ background: '#fffbeb', color: '#b45309' }}>
                  <ShieldCheck size={15} />
                </div>
              </div>
              <div className={styles.bentoValue} style={{ color: '#b45309' }}>
                {formatCompactIndian(solution.summary.vulnerable_person_degrees_relieved)}
              </div>
              <div className={styles.bentoSub}>
                Priority high-density wards
              </div>
            </div>

            {/* Card 4: Total Citizen Relief */}
            <div className={styles.bentoCard}>
              <div className={styles.bentoHeader}>
                <span className={styles.bentoLabel}>Total Relief</span>
                <div className={styles.bentoIconWrap} style={{ background: '#f1f5f9', color: '#334155' }}>
                  <BarChart3 size={15} />
                </div>
              </div>
              <div className={styles.bentoValue} style={{ color: '#0f172a' }}>
                {formatCompactIndian(solution.summary.total_person_degrees_relieved)}
              </div>
              <div className={styles.bentoSub}>
                Net person-degrees relieved
              </div>
            </div>

            {/* Card 5: Cost Efficiency */}
            <div className={styles.bentoCard}>
              <div className={styles.bentoHeader}>
                <span className={styles.bentoLabel}>Cost / Degree</span>
                <div className={styles.bentoIconWrap} style={{ background: '#f1f5f9', color: '#475569' }}>
                  <Coins size={15} />
                </div>
              </div>
              <div className={styles.bentoValue} style={{ color: '#0f172a' }}>
                {solution.summary.cost_per_person_degree_inr !== null
                  ? `₹ ${solution.summary.cost_per_person_degree_inr.toFixed(1)}`
                  : '—'}
              </div>
              <div className={styles.bentoSub}>
                Unit relief expenditure
              </div>
            </div>

            {/* Card 6: Wards Covered */}
            <div className={styles.bentoCard}>
              <div className={styles.bentoHeader}>
                <span className={styles.bentoLabel}>Wards Sanctioned</span>
                <div className={styles.bentoIconWrap} style={{ background: '#e0f2fe', color: '#0b3b60' }}>
                  <MapPin size={15} />
                </div>
              </div>
              <div className={styles.bentoValue} style={{ color: '#0b3b60' }}>
                {solution.summary.wards_funded}{' '}
                <span style={{ fontSize: '0.85rem', color: '#64748b', fontWeight: 600 }}>/ 15</span>
              </div>
              <div className={styles.bentoSub}>
                Top: {solution.summary.top_funded_ward ? cleanWardName(solution.summary.top_funded_ward) : 'None'}
              </div>
            </div>
          </div>

          {/* ── 7. Split Studio (Map + Live Bar Studio) ── */}
          <div className={styles.studioSplit}>
            {/* Left: Map Card */}
            <div className={styles.studioCard}>
              <div className={styles.studioHeader}>
                <div className={styles.studioTitle}>
                  <MapPin size={18} color="#0284c7" />
                  Spatial Budget Distribution
                </div>

                <div style={{ display: 'flex', alignItems: 'center', gap: '0.45rem', flexWrap: 'wrap' }}>
                  {/* Basemap Switcher (Satellite vs Streets) */}
                  <div className={styles.shadingPillToggle}>
                    <button
                      type="button"
                      className={`${styles.shadingBtn} ${basemapType === 'satellite' ? styles.shadingBtnActive : ''}`}
                      onClick={() => setBasemapType('satellite')}
                      title="Photorealistic Satellite Aerial Imagery"
                    >
                      Satellite
                    </button>
                    <button
                      type="button"
                      className={`${styles.shadingBtn} ${basemapType === 'streets' ? styles.shadingBtnActive : ''}`}
                      onClick={() => setBasemapType('streets')}
                      title="Carto Street Basemap"
                    >
                      Streets
                    </button>
                  </div>

                  {/* Shading Metric Switcher (Cooling vs Budget) */}
                  <div className={styles.shadingPillToggle}>
                    <button
                      type="button"
                      className={`${styles.shadingBtn} ${mapShadingMode === 'cooling' ? styles.shadingBtnActive : ''}`}
                      onClick={() => setMapShadingMode('cooling')}
                    >
                      Cooling
                    </button>
                    <button
                      type="button"
                      className={`${styles.shadingBtn} ${mapShadingMode === 'budget' ? styles.shadingBtnActive : ''}`}
                      onClick={() => setMapShadingMode('budget')}
                    >
                      Budget
                    </button>
                  </div>
                </div>
              </div>

              <div className={styles.leafletWrapper}>
                <MapContainer
                  center={PUNE_CENTRE}
                  zoom={DEFAULT_ZOOM}
                  style={{ width: '100%', height: '100%' }}
                  zoomControl={false}
                >
                  {basemapType === 'satellite' ? (
                    <>
                      <TileLayer
                        url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
                        attribution="&copy; Esri &copy; Maxar Technologies"
                        maxZoom={19}
                      />
                      <TileLayer
                        url="https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}"
                        attribution=""
                        maxZoom={19}
                      />
                    </>
                  ) : (
                    <TileLayer
                      url="https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{r}.png"
                      attribution="&copy; OpenStreetMap contributors &copy; CARTO"
                    />
                  )}

                  <ZoomControl position="bottomright" />
                  <AutoFitWards data={geoJsonData} />

                  {geoJsonData && (
                    <GeoJSON
                      key={`ward-geojson-${basemapType}-${mapShadingMode}-${solution.summary.total_budget_allocated_cr}`}
                      data={geoJsonData}
                      style={getFeatureStyle}
                      onEachFeature={onEachWardFeature}
                    />
                  )}
                </MapContainer>

                <div className={styles.floatingMapLegend}>
                  <div style={{ fontWeight: 700, color: '#0f172a' }}>
                    {mapShadingMode === 'budget' ? 'Allocated Budget' : 'Thermal Cooling'}
                  </div>
                  <div
                    className={styles.legendGradientBar}
                    style={{
                      background:
                        mapShadingMode === 'budget'
                          ? 'linear-gradient(90deg, rgba(2,132,199,0.3) 0%, rgba(2,132,199,0.95) 100%)'
                          : 'linear-gradient(90deg, rgba(16,185,129,0.3) 0%, rgba(16,185,129,0.95) 100%)',
                    }}
                  />
                  <div style={{ display: 'flex', justifyContent: 'space-between', color: '#64748b' }}>
                    <span>0</span>
                    <span>{mapShadingMode === 'budget' ? `₹ ${maxBudget.toFixed(1)} Cr` : `-${maxCooling.toFixed(2)} °C`}</span>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '4px', marginTop: '2px' }}>
                    <div style={{ width: '8px', height: '8px', background: '#334155', borderRadius: '2px' }} />
                    <span style={{ color: '#64748b' }}>Unfunded Ward</span>
                  </div>
                </div>
              </div>
            </div>

            {/* Right: Live Bar Studio */}
            <div className={styles.studioCard}>
              <div className={styles.studioHeader}>
                <div className={styles.studioTitle}>
                  <BarChart3 size={18} color="#0284c7" />
                  Ward Investment Breakdown
                </div>
                <span style={{ fontSize: '0.74rem', color: '#64748b' }}>Click bar to inspect</span>
              </div>

              {/* Mix Summary Tags */}
              <div className={styles.mixPillGrid}>
                {Object.entries(solution.summary.intervention_mix_cr).map(([key, valCr]) => {
                  const cfg = INTERVENTION_CONFIG[key];
                  if (!cfg) return null;
                  return (
                    <div key={key} className={styles.mixPillTag}>
                      <span className={styles.colorGlowDot} style={{ background: cfg.color }} />
                      <span style={{ color: '#64748b' }}>{cfg.label}:</span>
                      <strong style={{ color: '#0f172a' }}>₹ {valCr.toFixed(2)} Cr</strong>
                    </div>
                  );
                })}
              </div>

              {/* Horizontal Stacked Bars */}
              <div className={styles.barListScroller}>
                {solution.ward_allocations.map((wa) => {
                  const isSelected = selectedWardDetail?.ward_id === wa.ward_id;
                  const total = wa.allocated_budget_cr;
                  return (
                    <div
                      key={wa.ward_id}
                      className={`${styles.barItemCard} ${isSelected ? styles.barItemCardSelected : ''}`}
                      onClick={() => setSelectedWardDetail(wa)}
                    >
                      <div className={styles.barMetaRow}>
                        <span style={{ color: '#0f172a' }}>
                          #{wa.priority_rank} {cleanWardName(wa.ward_name)}
                        </span>
                        <span>
                          ₹ {total.toFixed(2)} Cr{' '}
                          <span style={{ color: '#10b981', marginLeft: '6px' }}>(-{wa.cooling_achieved_c.toFixed(2)} °C)</span>
                        </span>
                      </div>
                      <div className={styles.trackBackground}>
                        {Object.entries(wa.investments).map(([iKey, inv]) => {
                          const cost = inv.cost_cr;
                          if (cost <= 0) return null;
                          const pct = (cost / total) * 100;
                          const cfg = INTERVENTION_CONFIG[iKey];
                          return (
                            <div
                              key={iKey}
                              className={styles.segmentFill}
                              style={{
                                width: `${pct}%`,
                                background: cfg?.color || '#0284c7',
                              }}
                              title={`${cfg?.label || iKey}: ₹${cost.toFixed(2)} Cr (${pct.toFixed(0)}%)`}
                            />
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          {/* ── 8. Bill of Quantities Table ── */}
          <div className={styles.tableContainerCard}>
            <div className={styles.studioHeader}>
              <div className={styles.studioTitle}>
                <Layers size={18} className={styles.titleIconGov} />
                Ward Investment Schedule & Quantities
              </div>
              <span className={styles.tableHeaderSub}>
                15 Wards · Sorted by {sortField.replace(/_/g, ' ')}
              </span>
            </div>

            <div className={styles.tableScroller}>
              <table className={styles.boqTable}>
                <thead>
                  <tr>
                    <th
                      onClick={() => {
                        setSortField('ward_name');
                        setSortAsc(!sortAsc);
                      }}
                    >
                      Ward <ArrowUpDown size={11} style={{ display: 'inline' }} />
                    </th>
                    <th
                      onClick={() => {
                        setSortField('priority_rank');
                        setSortAsc(!sortAsc);
                      }}
                    >
                      Rank <ArrowUpDown size={11} style={{ display: 'inline' }} />
                    </th>
                    <th
                      onClick={() => {
                        setSortField('allocated_budget_cr');
                        setSortAsc(!sortAsc);
                      }}
                    >
                      Budget (₹ Cr) <ArrowUpDown size={11} style={{ display: 'inline' }} />
                    </th>
                    <th
                      onClick={() => {
                        setSortField('cooling_achieved_c');
                        setSortAsc(!sortAsc);
                      }}
                    >
                      Cooling <ArrowUpDown size={11} style={{ display: 'inline' }} />
                    </th>
                    <th>LST Before → After</th>
                    <th
                      onClick={() => {
                        setSortField('person_degrees_relieved');
                        setSortAsc(!sortAsc);
                      }}
                    >
                      Person-Degrees <ArrowUpDown size={11} style={{ display: 'inline' }} />
                    </th>
                    {allocatedInterventionKeys.map((iKey) => (
                      <th key={iKey}>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                          <span
                            className={styles.chipDot}
                            style={{
                              background: INTERVENTION_CONFIG[iKey]?.color || '#0284c7',
                            }}
                          />
                          {INTERVENTION_CONFIG[iKey]?.label || iKey}
                        </span>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {sortedAllocations.map((w) => {
                    const isSelected = selectedWardDetail?.ward_id === w.ward_id;
                    const inv = w.investments;

                    return (
                      <tr
                        key={w.ward_id}
                        className={isSelected ? styles.rowSelected : ''}
                        onClick={() => setSelectedWardDetail(w)}
                        style={{ cursor: 'pointer' }}
                      >
                        <td>
                          <strong>{cleanWardName(w.ward_name)}</strong>
                        </td>
                        <td>
                          <span className={styles.quantityBadge}>#{w.priority_rank}</span>
                        </td>
                        <td style={{ fontWeight: 700, color: '#0284c7' }}>
                          ₹ {w.allocated_budget_cr.toFixed(2)} Cr
                        </td>
                        <td style={{ fontWeight: 700, color: '#10b981' }}>
                          -{w.cooling_achieved_c.toFixed(2)} °C
                        </td>
                        <td>
                          <span style={{ color: '#64748b' }}>{w.baseline_lst_c.toFixed(1)}°</span> →{' '}
                          <strong style={{ color: '#0f766e' }}>{w.post_intervention_lst_c.toFixed(1)}°C</strong>
                        </td>
                        <td>{formatIndianNumber(w.person_degrees_relieved)}</td>
                        {/* Dynamic Active Intervention Columns (Empty columns omitted) */}
                        {allocatedInterventionKeys.map((iKey) => {
                          const item = inv[iKey];
                          const cfg = INTERVENTION_CONFIG[iKey];
                          if (!item || item.cost_cr <= 0) {
                            return (
                              <td key={iKey}>
                                <span style={{ color: '#cbd5e1' }}>—</span>
                              </td>
                            );
                          }
                          const unitVal =
                            item.units_ha ??
                            item.units_10k_sqm ??
                            item.units_km ??
                            item.units_nodes ??
                            item.units_shelters ??
                            0;
                          const formattedUnit =
                            typeof unitVal === 'number' && Number.isInteger(unitVal)
                              ? unitVal
                              : typeof unitVal === 'number'
                              ? unitVal.toFixed(1)
                              : unitVal;

                          return (
                            <td key={iKey}>
                              <span>
                                <span className={styles.quantityBadge}>
                                  {formattedUnit} {cfg?.unitLabel}
                                </span>
                                <span className={styles.costSubBadge}>₹{item.cost_cr.toFixed(2)}Cr</span>
                              </span>
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
                {solution && (
                  <tfoot>
                    <tr className={styles.tableTotalRow}>
                      <td><strong>CITY TOTAL / AVG</strong></td>
                      <td><span className={styles.quantityBadge}>15 Wards</span></td>
                      <td style={{ fontWeight: 800, color: '#0284c7' }}>
                        ₹ {solution.summary.total_budget_allocated_cr.toFixed(2)} Cr
                      </td>
                      <td style={{ fontWeight: 800, color: '#10b981' }}>
                        -{solution.summary.city_average_cooling_c.toFixed(2)} °C
                      </td>
                      <td>
                        <span style={{ color: '#64748b' }}>
                          {(solution.ward_allocations.reduce((s, w) => s + (w.baseline_lst_c || 0), 0) / (solution.ward_allocations.length || 1)).toFixed(1)}°
                        </span> →{' '}
                        <strong style={{ color: '#0f766e' }}>
                          {(solution.ward_allocations.reduce((s, w) => s + (w.post_intervention_lst_c || 0), 0) / (solution.ward_allocations.length || 1)).toFixed(1)}°C
                        </strong>
                      </td>
                      <td style={{ fontWeight: 700 }}>
                        {formatIndianNumber(solution.summary.total_person_degrees_relieved)}
                      </td>
                      {allocatedInterventionKeys.map((iKey) => (
                        <td key={iKey} style={{ fontWeight: 700, color: '#0b3b60' }}>
                          ₹ {(solution.summary.intervention_mix_cr[iKey] || 0).toFixed(2)} Cr
                        </td>
                      ))}
                    </tr>
                  </tfoot>
                )}
              </table>
            </div>

            <div className={styles.modelDisclaimerNote}>
              <Info size={14} style={{ color: '#0284c7', flexShrink: 0, marginTop: '2px' }} />
              <div>
                <strong>Model-Based Projections:</strong> Cooling estimates and temperature reductions are simulated projections calculated from UrbanLensAI's trained Random Forest model (<code>urbanlens_rf_deploy_model.pkl</code>) and ward microclimate sensitivities, not guaranteed real-world outcomes.
              </div>
            </div>
          </div>
        </>
      )}

      {/* ── 9. Ward Detail Slide-Out Sheet ── */}
      {selectedWardDetail && (
        <div className={styles.drawerBackdrop} onClick={() => setSelectedWardDetail(null)}>
          <div className={styles.drawerSheet} onClick={(e) => e.stopPropagation()}>
            <div className={styles.drawerHeader}>
              <div>
                <h2 style={{ fontSize: '1.25rem', fontWeight: 800, color: '#0b3b60', margin: 0 }}>
                  {cleanWardName(selectedWardDetail.ward_name)}
                </h2>
                <div style={{ fontSize: '0.78rem', color: '#64748b', marginTop: '2px' }}>
                  <span style={{ fontWeight: 700, color: '#0b3b60' }}>Priority Rank #{selectedWardDetail.priority_rank}</span>
                  <span style={{ margin: '0 6px', color: '#cbd5e1' }}>•</span>
                  <span>PMC Administrative Zone</span>
                </div>
              </div>
              <button
                type="button"
                className={styles.closeDrawerBtn}
                onClick={() => setSelectedWardDetail(null)}
                aria-label="Close details"
              >
                <X size={18} />
              </button>
            </div>

            {/* Ward Metrics Bento */}
            <div className={styles.drawerBento}>
              <div className={styles.drawerMiniCard}>
                <div style={{ fontSize: '0.7rem', fontWeight: 700, color: '#64748b', textTransform: 'uppercase' }}>
                  Allocated Capital
                </div>
                <div style={{ fontSize: '1.3rem', fontWeight: 800, color: '#0284c7', marginTop: '2px' }}>
                  ₹ {selectedWardDetail.allocated_budget_cr.toFixed(2)} Cr
                </div>
              </div>
              <div className={styles.drawerMiniCard}>
                <div style={{ fontSize: '0.7rem', fontWeight: 700, color: '#64748b', textTransform: 'uppercase' }}>
                  Cooling Relief
                </div>
                <div style={{ fontSize: '1.3rem', fontWeight: 800, color: '#10b981', marginTop: '2px' }}>
                  -{selectedWardDetail.cooling_achieved_c.toFixed(2)} °C
                </div>
              </div>
              <div className={styles.drawerMiniCard}>
                <div style={{ fontSize: '0.7rem', fontWeight: 700, color: '#64748b', textTransform: 'uppercase' }}>
                  Baseline LST
                </div>
                <div style={{ fontSize: '1.2rem', fontWeight: 700, color: '#0f172a', marginTop: '2px' }}>
                  {selectedWardDetail.baseline_lst_c.toFixed(1)} °C
                </div>
              </div>
              <div className={styles.drawerMiniCard}>
                <div style={{ fontSize: '0.7rem', fontWeight: 700, color: '#64748b', textTransform: 'uppercase' }}>
                  Projected LST
                </div>
                <div style={{ fontSize: '1.2rem', fontWeight: 700, color: '#059669', marginTop: '2px' }}>
                  {selectedWardDetail.post_intervention_lst_c.toFixed(1)} °C
                </div>
              </div>
            </div>

            <div style={{ fontSize: '0.8rem', color: '#475569', lineHeight: 1.5 }}>
              Person-degrees relieved:{' '}
              <strong>{formatIndianNumber(selectedWardDetail.person_degrees_relieved)}</strong> (Vulnerable residents:{' '}
              <strong>{formatIndianNumber(selectedWardDetail.vulnerable_person_degrees_relieved)}</strong>)
            </div>

            {/* Bill of Materials & Physical Caps */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
              <h3 style={{ fontSize: '0.92rem', fontWeight: 700, color: '#0f172a', margin: 0 }}>
                Interventions & Capacity Utilization
              </h3>
              <p style={{ fontSize: '0.74rem', color: '#64748b', margin: 0 }}>
                Allocated budget versus maximum physical/data limit in this ward.
              </p>

              <div className={styles.bomStack}>
                {(() => {
                  const catWard = catalog?.wards.find((w) => w.ward_id === selectedWardDetail.ward_id || normalizeKey(w.ward_name) === normalizeKey(selectedWardDetail.ward_name));
                  const caps = catWard?.caps_cr || ({} as any);

                  return Object.entries(INTERVENTION_CONFIG).map(([iKey, cfg]) => {
                    const inv = selectedWardDetail.investments[iKey];
                    const costCr = inv?.cost_cr || 0;
                    const capCr = caps[iKey] || 0;
                    const capRatio = capCr > 0 ? Math.min(100, (costCr / capCr) * 100) : 0;

                    let unitsText = '0';
                    if (inv) {
                      const unitVal =
                        inv.units_ha ??
                        inv.units_10k_sqm ??
                        inv.units_km ??
                        inv.units_nodes ??
                        inv.units_shelters ??
                        0;
                      unitsText = `${unitVal} ${cfg.unitLabel}`;
                    }

                    return (
                      <div key={iKey} className={styles.bomCard}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <span style={{ fontWeight: 600, fontSize: '0.8rem', color: '#1e293b' }}>
                            <span className={styles.colorGlowDot} style={{ background: cfg.color, display: 'inline-block', marginRight: '6px' }} />
                            {cfg.label}
                          </span>
                          <span style={{ fontWeight: 700, fontSize: '0.8rem', color: costCr > 0 ? '#0284c7' : '#94a3b8' }}>
                            ₹ {costCr.toFixed(2)} Cr
                          </span>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.72rem', color: '#64748b' }}>
                          <span>Quantity: {unitsText}</span>
                          <span>Cap: ₹{capCr.toFixed(2)} Cr ({capRatio.toFixed(0)}% used)</span>
                        </div>
                        <div className={styles.bomProgressTrack}>
                          <div
                            className={styles.bomProgressBar}
                            style={{
                              width: `${capRatio}%`,
                              background: cfg.color,
                            }}
                          />
                        </div>
                      </div>
                    );
                  });
                })()}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
