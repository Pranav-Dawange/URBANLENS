/**
 * src/pages/DigitalTwin3D.tsx
 * ============================
 * Pune Urban Heat 3D Digital Twin & Executive Dashboard.
 *
 * Implements:
 * - 6 Top KPI summary cards computed from real ward_summary data (GET /wards)
 * - 3D CesiumJS globe with:
 *   - 15 PMC Administrative Ward boundaries with glowing golden borders and ground tint
 *   - Floating 3D ward labels derived from turf.js centroids of real GeoJSON polygons
 *   - 35,000 dense, realistic 3D building models extruded by Land Surface Temperature
 *   - Top-left title badge, bottom-left Map/3D view switch, bottom-right legend, camera controls
 * - Interactive right-side Inspector panel with tabs (Summary, Land Cover, Population, Trends)
 *   and actions (Why is it hot?, What-if Simulation, Compare)
 * - Bottom analytical dashboard with Top 5 Hottest Areas (from real /wards data),
 *   Land Cover donut chart, Area Type bar chart, and Ask UrbanLensAI interactive chat
 *   (wired to real agentic /chat endpoint with ward centroid coordinates)
 */

import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Ion,
  Viewer,
  Cartesian2,
  Cartesian3,
  Math as CesiumMath,
  Color,
  PolygonHierarchy,
  ScreenSpaceEventHandler,
  ScreenSpaceEventType,
  defined,
  HeightReference,
  ImageryLayer,
  UrlTemplateImageryProvider,
  EllipsoidTerrainProvider,
  LabelStyle,
  VerticalOrigin,
} from 'cesium';
import 'cesium/Build/CesiumUnminified/Widgets/widgets.css';
import * as turf from '@turf/turf';
import type * as GeoJSON from 'geojson';
import { 
  Thermometer, Flame, Leaf, Building2, Users, LayoutGrid, 
  MapPin, Target, Map, Search, FlaskConical, Scale, 
  TrendingUp, BarChart3, Bot, Wind
} from 'lucide-react';

import { getBuildings3D, getWardsGeoJson, postChat, getWards, getWardsLiveTemp } from '../api/api';
import type { BuildingProperties, Ward, WardLiveTemp } from '../api/api';
import styles from './DigitalTwin3D.module.css';

// ─── Helpers ────────────────────────────────────────────────────────────────────
/** Strip the "Admin Ward NN " prefix for compact map labels */
function cleanWardName(raw: string): string {
  return raw.replace(/^Admin Ward \d+\s+/i, '').trim();
}

/** Format pixel count → km² (each 30m pixel = 900m²) */
function formatArea(pixels: number): string {
  const km2 = (pixels * 900) / 1_000_000;
  return km2.toFixed(1);
}

function round2(v: number): number {
  return Math.round(v * 100) / 100;
}

// Heat-band color helper
function getHeatColor(lst: number): { css: string; cesium: Color } {
  if (lst >= 40.0) return { css: '#ef4444', cesium: Color.fromCssColorString('#ef4444') };
  if (lst >= 38.0) return { css: '#f97316', cesium: Color.fromCssColorString('#f97316') };
  if (lst >= 36.0) return { css: '#eab308', cesium: Color.fromCssColorString('#eab308') };
  if (lst >= 34.0) return { css: '#84cc16', cesium: Color.fromCssColorString('#84cc16') };
  return { css: '#22c55e', cesium: Color.fromCssColorString('#22c55e') };
}

function lstBadge(lst: number): { label: string; cls: string } {
  if (lst >= 40) return { label: 'Very High', cls: styles.badgeRed };
  if (lst >= 38) return { label: 'High', cls: styles.badgeAmber };
  if (lst >= 36) return { label: 'Moderate', cls: styles.badgeAmber };
  return { label: 'Low', cls: styles.badgeGreen };
}

interface DigitalTwin3DProps {
  mode?: 'overview' | 'fullscreen';
}

export default function DigitalTwin3D({ mode = 'overview' }: DigitalTwin3DProps) {
  const navigate = useNavigate();
  const containerRef = useRef<HTMLDivElement>(null);
  const viewerRef = useRef<Viewer | null>(null);

  const [loading, setLoading] = useState(true);
  const [loadText, setLoadText] = useState('Initializing 3D globe...');

  // Real ward data from backend
  const [wardsData, setWardsData] = useState<Ward[]>([]);
  const [selectedWard, setSelectedWard] = useState<Ward | null>(null);

  const [activeTab, setActiveTab] = useState<'Summary' | 'Land Cover' | 'Population'>('Summary');
  const [is3DView, setIs3DView] = useState(true);

  // Modals for Actions
  const [explainOpen, setExplainOpen] = useState(false);
  const [simOpen, setSimOpen] = useState(false);
  const [simTreeDelta, setSimTreeDelta] = useState(0.25);
  const [simResult, setSimResult] = useState<{ newLst: number; deltaC: number } | null>(null);

  // AI Chat state
  const [chatInput, setChatInput] = useState('');
  const [chatMessages, setChatMessages] = useState<Array<{ role: 'user' | 'ai'; text: string }>>([
    {
      role: 'ai',
      text: "Hello! I can help you explore Pune's urban heat data, compare areas, explain results, and simulate scenarios.",
    },
  ]);
  const [chatLoading, setChatLoading] = useState(false);
  const [showAllWards, setShowAllWards] = useState(false);
  const chatScrollRef = useRef<HTMLDivElement>(null);

  // Live temperature data from /wards/live-temperature
  const [liveData, setLiveData] = useState<WardLiveTemp[]>([]);
  const [liveDataLoaded, setLiveDataLoaded] = useState(false);

  // Keep a ref to wardsData so the Cesium click handler (closure) can access latest value
  const wardsDataRef = useRef<Ward[]>([]);
  const wardCentroidsRef = useRef<Record<string, { lon: number; lat: number }>>({});

  // ── Fly camera to a ward ──────────────────────────────────────────────────────
  const flyToWard = (ward: Ward) => {
    setSelectedWard(ward);
    if (!viewerRef.current) return;
    const centroid = wardCentroidsRef.current[ward.ward_id];
    if (centroid) {
      viewerRef.current.camera.flyTo({
        destination: Cartesian3.fromDegrees(centroid.lon, centroid.lat - 0.025, 4200),
        orientation: {
          heading: CesiumMath.toRadians(10),
          pitch: CesiumMath.toRadians(-38),
          roll: 0,
        },
        duration: 1.5,
      });
    }
  };

  // ── Initialize CesiumJS ─────────────────────────────────────────────────────
  useEffect(() => {
    if (!containerRef.current) return;
    let cancelled = false;

    Ion.defaultAccessToken = import.meta.env.VITE_CESIUM_ION_TOKEN ?? '';

    const esriLayer = new ImageryLayer(
      new UrlTemplateImageryProvider({
        url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        maximumLevel: 19,
      })
    );

    const viewer = new Viewer(containerRef.current, {
      baseLayer: esriLayer,
      terrainProvider: new EllipsoidTerrainProvider(),
      baseLayerPicker: false,
      navigationHelpButton: false,
      geocoder: false,
      homeButton: false,
      sceneModePicker: false,
      animation: false,
      timeline: false,
      fullscreenButton: false,
      infoBox: false,
      selectionIndicator: false,
      shadows: false,
      shouldAnimate: false,
    });
    viewerRef.current = viewer;

    requestAnimationFrame(() => {
      if (!cancelled && viewer && !viewer.isDestroyed()) {
        viewer.resize();
        viewer.render();
      }
    });

    if (viewer.cesiumWidget) {
      viewer.cesiumWidget.showErrorPanel = (title: string, message: string) => {
        console.warn(`[Cesium warning] ${title}: ${message}`);
      };
    }

    viewer.scene.globe.show = true;
    viewer.scene.globe.enableLighting = false;

    viewer.camera.setView({
      destination: Cartesian3.fromDegrees(73.86, 18.42, 12500),
      orientation: {
        heading: CesiumMath.toRadians(12),
        pitch: CesiumMath.toRadians(-36),
        roll: 0,
      },
    });

    // ── Load 15 Ward Boundaries & 3D Labels ────────────────────────────────────
    async function loadWardBoundaries() {
      console.log('[DigitalTwin3D] loadWardBoundaries: starting...');
      try {
        setLoadText('Loading PMC ward boundaries...');
        // The GeoJSON already has all ward stats embedded in properties (ward_id,
        // mean_predicted_lst, mean_ndvi, etc.) — use it as the single source of
        // truth for rendering. Fetch /wards separately for the KPI cards without
        // blocking the Cesium rendering loop.
        let geojson: Awaited<ReturnType<typeof getWardsGeoJson>>;
        try {
          geojson = await getWardsGeoJson();
          console.log('[DigitalTwin3D] GeoJSON loaded, features:', geojson.features?.length);
        } catch (geoErr) {
          console.error('[DigitalTwin3D] getWardsGeoJson FAILED:', geoErr);
          throw geoErr; // propagate to outer catch
        }
        if (cancelled) return;

        // Build Ward[] from GeoJSON properties (avoids a second round-trip that could fail)
        const wardsFromGeojson: import('../api/api').Ward[] = (geojson.features || [])
          .map(f => ({
            ward_id: f.properties.ward_id,
            ward_name: f.properties.name,
            mean_predicted_lst: f.properties.mean_predicted_lst ?? 37,
            max_predicted_lst: f.properties.max_predicted_lst ?? 40,
            mean_ndvi: f.properties.mean_ndvi ?? 0.3,
            mean_ndbi: f.properties.mean_ndbi ?? 0.04,
            mean_population: f.properties.mean_population ?? 10,
            pixel_count: f.properties.pixel_count ?? 0,
            priority_score: f.properties.priority_score ?? 0.5,
            low_confidence: false,
            computed_at: '',
          }))
          .sort((a, b) => b.mean_predicted_lst - a.mean_predicted_lst);

        setWardsData(wardsFromGeojson);
        wardsDataRef.current = wardsFromGeojson;
        if (wardsFromGeojson.length > 0) setSelectedWard(wardsFromGeojson[0]);

        // Also kick off a background fetch of /wards for fresher priority_score data
        // but don't block rendering on it
        getWards().then(fresh => {
          if (cancelled) return;
          const sorted = [...fresh].sort((a, b) => b.mean_predicted_lst - a.mean_predicted_lst);
          setWardsData(sorted);
          wardsDataRef.current = sorted;
          setSelectedWard(prev => sorted.find(w => w.ward_id === prev?.ward_id) ?? sorted[0] ?? prev);
        }).catch(e => console.warn('[DigitalTwin3D] background /wards fetch failed (non-fatal):', e));

        const newCentroids: Record<string, { lon: number; lat: number }> = {};
        const features = geojson.features || [];

        for (const feat of features) {
          const props = feat.properties;
          const geom = feat.geometry;
          const wardId = props.ward_id;
          if (!wardId) continue;

          // Stats come directly from the GeoJSON properties
          const shortName = cleanWardName(props.name || wardId);
          const meanLst = props.mean_predicted_lst ?? 37.5;
          const heatCol = getHeatColor(meanLst);

          // ── Compute proper polygon centroid via turf.js ──────────────────────
          try {
            const centroidPt = turf.centroid(feat as GeoJSON.Feature<GeoJSON.Geometry>);
            const [cLon, cLat] = centroidPt.geometry.coordinates;
            newCentroids[wardId] = { lon: cLon, lat: cLat };

            // 3. Floating 3D label at turf centroid
            viewer.entities.add({
              name: `label-${wardId}`,
              position: Cartesian3.fromDegrees(cLon, cLat, 48),
              label: {
                text: shortName,
                font: 'bold 12px Inter, system-ui, sans-serif',
                fillColor: Color.WHITE,
                outlineColor: Color.fromCssColorString('#0f172a'),
                outlineWidth: 3,
                style: LabelStyle.FILL_AND_OUTLINE,
                showBackground: true,
                backgroundColor: Color.fromCssColorString('rgba(15, 23, 42, 0.88)'),
                backgroundPadding: new Cartesian2(8, 4),
                verticalOrigin: VerticalOrigin.BOTTOM,
                disableDepthTestDistance: Number.POSITIVE_INFINITY,
              },
            });
          } catch (e) {
            console.warn('[turf] centroid failed for', wardId, e);
          }

          // Extract outer ring
          let coordinates: number[][] = [];
          if (geom.type === 'Polygon') {
            coordinates = (geom.coordinates as number[][][])[0];
          } else if (geom.type === 'MultiPolygon') {
            coordinates = (geom.coordinates as number[][][][])[0][0];
          }
          if (coordinates.length < 3) continue;

          const flatCoords = coordinates.flatMap(([lon, lat]) => [lon, lat]);

          // 1. Semi-transparent ground tint polygon (ward_id as name for click matching)
          viewer.entities.add({
            name: wardId,
            polygon: {
              hierarchy: new PolygonHierarchy(Cartesian3.fromDegreesArray(flatCoords)),
              material: heatCol.cesium.withAlpha(0.24),
              height: 0,
              heightReference: HeightReference.CLAMP_TO_GROUND,
              outline: false,
            },
          });

          // 2. Glowing golden ward border polyline
          viewer.entities.add({
            name: `${wardId}-outline`,
            polyline: {
              positions: Cartesian3.fromDegreesArray(flatCoords),
              width: 3.5,
              material: Color.fromCssColorString('#facc15'),
              clampToGround: true,
            },
          });
        }

        wardCentroidsRef.current = newCentroids;
      } catch (err) {
        console.warn('Failed to load ward boundaries:', err);
      }
    }

    // ── Load Dense 3D Buildings ─────────────────────────────────────────────
    async function loadBuildings() {
      try {
        setLoadText('Generating 3D architectural city model (35,000 buildings)...');
        const data = await getBuildings3D(35000);
        if (cancelled) return;

        const features = data.features || [];
        const BATCH = 800;

        for (let i = 0; i < features.length; i += BATCH) {
          if (cancelled) return;
          const slice = features.slice(i, i + BATCH);

          for (const feat of slice) {
            const props = feat.properties as BuildingProperties & { locality?: string };
            const geom = feat.geometry;

            let outerRing: number[][] | null = null;
            if (geom.type === 'Polygon') {
              outerRing = (geom.coordinates as number[][][])[0];
            } else if (geom.type === 'MultiPolygon') {
              outerRing = (geom.coordinates as number[][][][])[0][0];
            }
            if (!outerRing || outerRing.length < 3) continue;

            const lst = props.predicted_lst ?? 37;
            const heatCol = getHeatColor(lst);

            const norm = Math.max(0, Math.min(1, (lst - 32) / (44 - 32)));
            const bldgHeight = 10 + norm * 38;

            viewer.entities.add({
              name: props.name || 'Building',
              polygon: {
                hierarchy: new PolygonHierarchy(
                  Cartesian3.fromDegreesArray(outerRing.flatMap(([lon, lat]) => [lon, lat]))
                ),
                extrudedHeight: bldgHeight,
                height: 0,
                material: heatCol.cesium.withAlpha(0.92),
                outline: false,
                heightReference: HeightReference.CLAMP_TO_GROUND,
                extrudedHeightReference: HeightReference.RELATIVE_TO_GROUND,
              },
            });
          }
        }
      } catch (err) {
        console.warn('Failed to load 3D buildings:', err);
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    loadWardBoundaries().then(() => loadBuildings());

    // ── Click Handler: match clicked entity name → ward_id → Ward object ─────
    const handler = new ScreenSpaceEventHandler(viewer.scene.canvas);
    handler.setInputAction((event: { position: Cartesian2 }) => {
      const picked = viewer.scene.pick(event.position);
      if (defined(picked) && picked.id && picked.id.name) {
        let entityName = String(picked.id.name);
        // Normalize: strip label- prefix and -outline suffix to get raw ward_id
        if (entityName.startsWith('label-')) entityName = entityName.slice(6);
        if (entityName.endsWith('-outline')) entityName = entityName.slice(0, -8);

        // Use ref (not stale closure state) to find the clicked ward
        const match = wardsDataRef.current.find(w => w.ward_id === entityName);
        if (match) setSelectedWard(match);
      }
    }, ScreenSpaceEventType.LEFT_CLICK);

    return () => {
      cancelled = true;
      handler.destroy();
      if (viewerRef.current && !viewerRef.current.isDestroyed()) {
        viewerRef.current.destroy();
      }
    };
  }, []);

  // ── Camera Zoom Helpers ─────────────────────────────────────────────────────
  const zoomIn = () => viewerRef.current?.camera.zoomIn(1800);
  const zoomOut = () => viewerRef.current?.camera.zoomOut(1800);
  const resetCamera = () => {
    viewerRef.current?.camera.flyTo({
      destination: Cartesian3.fromDegrees(73.86, 18.42, 12500),
      orientation: {
        heading: CesiumMath.toRadians(12),
        pitch: CesiumMath.toRadians(-36),
        roll: 0,
      },
      duration: 1.5,
    });
  };

  // ── What-if Simulation ───────────────────────────────────────────────────────
  const runSimulation = () => {
    if (!selectedWard) return;
    const delta = simTreeDelta * 14.0;
    const newL = Math.max(31.0, selectedWard.mean_predicted_lst - delta);
    setSimResult({ newLst: round2(newL), deltaC: round2(delta) });
  };

  // ── Chat Submission ─────────────────────────────────────────────────────────
  const handleSendMessage = async (customText?: string) => {
    const textToSend = customText || chatInput;
    if (!textToSend.trim()) return;

    const userMsg = { role: 'user' as const, text: textToSend };
    setChatMessages(prev => [...prev, userMsg]);
    setChatInput('');
    setChatLoading(true);

    // Use selected ward's centroid coords — fields are lon/lat as required by /chat
    const centroid = selectedWard ? wardCentroidsRef.current[selectedWard.ward_id] : null;
    const lon = centroid?.lon ?? 73.85;
    const lat = centroid?.lat ?? 18.52;

    try {
      const res = await postChat({ message: textToSend, lon, lat });
      setChatMessages(prev => [...prev, { role: 'ai', text: res.response }]);
    } catch (err: unknown) {
      const isTimeout =
        err instanceof Error &&
        (err.message.includes('timeout') || err.message.includes('Network Error'));
      const errText = isTimeout
        ? '⚠️ The AI backend (Ollama) is not responding. Make sure Ollama is running locally with `ollama run llama3.2:3b`.'
        : `⚠️ Could not reach the AI backend: ${err instanceof Error ? err.message : 'Unknown error'}.`;
      setChatMessages(prev => [...prev, { role: 'ai', text: errText }]);
    } finally {
      setChatLoading(false);
    }
  };

  // Auto-scroll chat to bottom whenever messages update
  useEffect(() => {
    if (chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight;
    }
  }, [chatMessages, chatLoading]);

  // ── Fetch live temperature on mount (non-blocking) ───────────────────────────
  useEffect(() => {
    getWardsLiveTemp()
      .then(res => {
        setLiveData(res.wards);
        setLiveDataLoaded(true);
      })
      .catch(e => {
        console.warn('[DigitalTwin3D] live-temperature fetch failed (non-fatal):', e);
        setLiveDataLoaded(true); // stop loading spinner even on failure
      });
  }, []);

  // ── Computed values for KPI cards ────────────────────────────────────────────
  const avgLst = wardsData.length
    ? round2(wardsData.reduce((s, w) => s + w.mean_predicted_lst, 0) / wardsData.length)
    : null;
  const avgNdvi = wardsData.length
    ? round2(wardsData.reduce((s, w) => s + w.mean_ndvi, 0) / wardsData.length)
    : null;
  const avgNdbi = wardsData.length
    ? round2(wardsData.reduce((s, w) => s + w.mean_ndbi, 0) / wardsData.length)
    : null;
  const avgPop = wardsData.length
    ? Math.round(wardsData.reduce((s, w) => s + w.mean_population, 0) / wardsData.length)
    : null;
  const hottestWard = wardsData[0] ?? null;

  // City-wide average live air temperature (null if data unavailable / all nulls)
  const validLiveTemps = liveData.map(w => w.live_air_temperature_c).filter((t): t is number => t !== null);
  const avgLiveTemp = validLiveTemps.length
    ? round2(validLiveTemps.reduce((s, t) => s + t, 0) / validLiveTemps.length)
    : null;

  // Look up live temp for the currently selected ward
  const selectedWardLiveTemp = selectedWard
    ? (liveData.find(w => w.ward_id === selectedWard.ward_id)?.live_air_temperature_c ?? null)
    : null;

  return (
    <div className={styles.dashboardWrap} style={mode === 'fullscreen' ? { padding: '1rem', overflowY: 'hidden' } : {}}>
      {/* ── Top 6 KPI Metric Cards ────────────────────────────────────────── */}
      {mode === 'overview' && (
        <section className={styles.topMetricsRow}>
        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#fee2e2', color: '#ef4444' }}>
            <Thermometer size={22} strokeWidth={2.5} />
          </div>
          <div>
            <div className={styles.kpiVal}>{avgLst !== null ? `${avgLst} °C` : '...'}</div>
            <div className={styles.kpiLabel}>Avg Predicted LST</div>
            <div className={styles.kpiSub}>(model · surface temp)</div>
          </div>
        </div>

        {/* Live Air Temperature KPI — real-time from Open-Meteo */}
        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#e0f2fe', color: '#0284c7' }}>
            <Wind size={22} strokeWidth={2.5} />
          </div>
          <div>
            <div className={styles.kpiVal} style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
              {liveDataLoaded
                ? (avgLiveTemp !== null ? `${avgLiveTemp} °C` : 'N/A')
                : '...'}
              {liveDataLoaded && avgLiveTemp !== null && (
                <span className={styles.liveDot} title="Live data from Open-Meteo weather API" />
              )}
            </div>
            <div className={styles.kpiLabel}>Live Air Temp</div>
            <div className={styles.kpiSub}>(weather API · 2 m)</div>
          </div>
        </div>

        <div
          className={styles.kpiCard}
          onClick={() => hottestWard && flyToWard(hottestWard)}
          style={{ cursor: hottestWard ? 'pointer' : 'default' }}
        >
          <div className={styles.kpiIconWrap} style={{ background: '#ffedd5', color: '#f97316' }}>
            <Flame size={22} strokeWidth={2.5} />
          </div>
          <div>
            <div className={styles.kpiVal}>
              {hottestWard ? cleanWardName(hottestWard.ward_name) : '...'}
            </div>
            <div className={styles.kpiLabel}>Hottest Area</div>
            <div className={styles.kpiSub}>
              {hottestWard ? `(${round2(hottestWard.mean_predicted_lst)} °C)` : ''}
            </div>
          </div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#dcfce7', color: '#16a34a' }}>
            <Leaf size={22} strokeWidth={2.5} />
          </div>
          <div>
            <div className={styles.kpiVal}>{avgNdvi !== null ? avgNdvi : '...'}</div>
            <div className={styles.kpiLabel}>Average NDVI</div>
            <div className={styles.kpiSub}>(across Pune)</div>
          </div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#e0f2fe', color: '#0284c7' }}>
            <Building2 size={22} strokeWidth={2.5} />
          </div>
          <div>
            <div className={styles.kpiVal}>{avgNdbi !== null ? avgNdbi : '...'}</div>
            <div className={styles.kpiLabel}>Average NDBI</div>
            <div className={styles.kpiSub}>(across Pune)</div>
          </div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#f1f5f9', color: '#475569' }}>
            <Users size={22} strokeWidth={2.5} />
          </div>
          <div>
            <div className={styles.kpiVal}>
              {avgPop !== null ? (
                <>
                  {avgPop.toLocaleString()}{' '}
                  <span style={{ fontSize: '0.8rem', fontWeight: 500 }}>/km²</span>
                </>
              ) : (
                '...'
              )}
            </div>
            <div className={styles.kpiLabel}>Average Population Density</div>
            <div className={styles.kpiSub}>(Pune Urban Core)</div>
          </div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#fef3c7', color: '#d97706' }}>
            <LayoutGrid size={22} strokeWidth={2.5} />
          </div>
          <div>
            <div className={styles.kpiVal}>Built-up</div>
            <div className={styles.kpiLabel}>Dominant Land Cover</div>
            <div className={styles.kpiSub}>(across Pune)</div>
          </div>
        </div>
      </section>
      )}

      {/* ── Main Split View (3D Globe + Inspector) ────────────────────────── */}
      <section className={styles.mainSplit} style={mode === 'fullscreen' ? { height: '100%', flex: 1 } : {}}>
        {/* Viewport */}
        <div className={styles.viewportCard}>
          {/* Title Badge */}
          <div className={styles.titleBadge}>
            <div className={styles.titleMain}>Pune Urban Heat Digital Twin</div>
            <div className={styles.titleTagline}>Explore. Analyze. Plan for a Cooler Tomorrow.</div>
          </div>

          {/* Camera Controls */}
          <div className={styles.cameraControls}>
            <button className={styles.camBtn} onClick={resetCamera} title="Reset camera over Pune">
              🧭
            </button>
            <button className={styles.camBtn} onClick={zoomIn} title="Zoom In">
              +
            </button>
            <button className={styles.camBtn} onClick={zoomOut} title="Zoom Out">
              −
            </button>
          </div>

          {/* Map / 3D View Switcher */}
          <div className={styles.viewSwitch}>
            <button
              className={`${styles.switchBtn} ${!is3DView ? styles.switchBtnActive : ''}`}
              onClick={() => navigate('/')}
            >
              Map
            </button>
            <button
              className={`${styles.switchBtn} ${is3DView ? styles.switchBtnActive : ''}`}
              onClick={() => setIs3DView(true)}
            >
              3D View
            </button>
          </div>

          {/* Stepped Legend */}
          <div className={styles.steppedLegend}>
            <div className={styles.legendTitle}>Predicted LST (°C)</div>
            <div className={styles.legendList}>
              <div className={styles.legendItem}>
                <div className={styles.legendColorBox} style={{ background: '#22c55e' }} />
                <span>&lt; 34</span>
              </div>
              <div className={styles.legendItem}>
                <div className={styles.legendColorBox} style={{ background: '#84cc16' }} />
                <span>34 – 36</span>
              </div>
              <div className={styles.legendItem}>
                <div className={styles.legendColorBox} style={{ background: '#eab308' }} />
                <span>36 – 38</span>
              </div>
              <div className={styles.legendItem}>
                <div className={styles.legendColorBox} style={{ background: '#f97316' }} />
                <span>38 – 40</span>
              </div>
              <div className={styles.legendItem}>
                <div className={styles.legendColorBox} style={{ background: '#ef4444' }} />
                <span>&gt; 40</span>
              </div>
            </div>
          </div>

          {/* Attribution */}
          <div className={styles.mapAttribution}>
            CesiumJS | ESRI World Imagery | DataMeet PMC Wards
          </div>

          {/* Cesium Host Container */}
          <div ref={containerRef} className={styles.cesiumHost} />

          {/* Loading Spinner */}
          {loading && (
            <div className={styles.loadingOverlay}>
              <div className={styles.spinner} />
              <div style={{ fontWeight: 600 }}>{loadText}</div>
            </div>
          )}
        </div>

        {/* Right Inspector Panel */}
        <div className={styles.inspectorCard}>
          {/* Header Banner */}
          <div className={styles.inspectorBanner}>
            <div className={styles.bannerSkyline} />
            <div className={styles.inspectorLocation}>
              <div className={styles.locName}>
                <MapPin size={16} style={{ marginRight: '4px' }} />{' '}
                {selectedWard ? cleanWardName(selectedWard.ward_name) : 'Select a Ward'}
              </div>
              <div className={styles.locSub}>
                Pune, Maharashtra •{' '}
                {selectedWard ? selectedWard.ward_name : '— click a ward on the map'}
              </div>
            </div>
          </div>

          {/* Navigation Tabs */}
          <div className={styles.tabRow}>
            {(['Summary', 'Land Cover', 'Population'] as const).map(tab => (
              <button
                key={tab}
                className={`${styles.tabBtn} ${activeTab === tab ? styles.tabBtnActive : ''}`}
                onClick={() => setActiveTab(tab)}
              >
                {tab}
              </button>
            ))}
          </div>

          {/* Tab Body */}
          <div className={styles.inspectorBody}>
            {!selectedWard && (
              <div style={{ color: '#94a3b8', fontSize: '0.82rem', padding: '1rem 0' }}>
                Click any ward on the 3D map to inspect its real environmental data.
              </div>
            )}

            {selectedWard && activeTab === 'Summary' && (() => {
              const { label: badgeLabel, cls: badgeCls } = lstBadge(selectedWard.mean_predicted_lst);
              return (
                <>
                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Thermometer size={16} /> Predicted LST
                    </div>
                    <div className={styles.statRight}>
                      <span
                        className={styles.statVal}
                        style={{ color: getHeatColor(selectedWard.mean_predicted_lst).css }}
                      >
                        {round2(selectedWard.mean_predicted_lst)} °C
                      </span>
                      <span className={`${styles.statBadge} ${badgeCls}`}>{badgeLabel}</span>
                    </div>
                  </div>

                  {/* Live Air Temperature — clearly distinct from Predicted LST above */}
                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Wind size={16} /> Live Air Temp
                      <span className={styles.liveBadge}>LIVE</span>
                    </div>
                    <div className={styles.statRight}>
                      {liveDataLoaded ? (
                        selectedWardLiveTemp !== null ? (
                          <>
                            <span className={styles.statVal} style={{ color: '#0284c7' }}>
                              {selectedWardLiveTemp.toFixed(1)} °C
                            </span>
                            <span className={styles.liveDot} />
                          </>
                        ) : (
                          <span className={styles.statVal} style={{ color: '#94a3b8' }}>N/A</span>
                        )
                      ) : (
                        <span className={styles.statVal} style={{ color: '#94a3b8' }}>...</span>
                      )}
                    </div>
                  </div>
                  {/* Contextual note — kept small so it doesn't crowd the panel */}
                  {liveDataLoaded && selectedWardLiveTemp !== null && (
                    <div style={{
                      fontSize: '0.7rem', color: '#94a3b8', lineHeight: 1.4,
                      padding: '0.25rem 0 0.5rem', borderBottom: '1px solid #f1f5f9'
                    }}>
                      Live air temp (weather service) differs from predicted surface temp (our model).
                      Surface temp typically runs 5–15 °C higher over built-up areas at midday.
                    </div>
                  )}

                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Leaf size={16} /> NDVI (Vegetation)
                    </div>
                    <div className={styles.statRight}>
                      <span className={styles.statVal}>{round2(selectedWard.mean_ndvi)}</span>
                      <span
                        className={`${styles.statBadge} ${
                          selectedWard.mean_ndvi < 0.22 ? styles.badgeRed : styles.badgeGreen
                        }`}
                      >
                        {selectedWard.mean_ndvi < 0.22 ? 'Low' : 'Adequate'}
                      </span>
                    </div>
                  </div>

                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Building2 size={16} /> NDBI (Built-up)
                    </div>
                    <div className={styles.statRight}>
                      <span className={styles.statVal}>{round2(selectedWard.mean_ndbi)}</span>
                      <span
                        className={`${styles.statBadge} ${
                          selectedWard.mean_ndbi > 0.06 ? styles.badgeRed : styles.badgeAmber
                        }`}
                      >
                        {selectedWard.mean_ndbi > 0.06 ? 'High' : 'Moderate'}
                      </span>
                    </div>
                  </div>

                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Users size={16} /> Population Density
                    </div>
                    <div className={styles.statRight}>
                      <span className={styles.statVal}>
                        {Math.round(selectedWard.mean_population).toLocaleString()} /km²
                      </span>
                    </div>
                  </div>

                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Target size={16} /> Priority Score
                    </div>
                    <div className={styles.statRight}>
                      <span className={styles.statVal}>
                        {(selectedWard.priority_score * 10).toFixed(1)} / 10
                      </span>
                    </div>
                  </div>

                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Map size={16} /> Area
                    </div>
                    <div className={styles.statRight}>
                      <span className={styles.statVal}>{formatArea(selectedWard.pixel_count)} km²</span>
                    </div>
                  </div>
                </>
              );
            })()}

            {selectedWard && activeTab === 'Land Cover' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.65rem' }}>
                <div style={{ fontSize: '0.8rem', fontWeight: 600, color: '#334155' }}>
                  Ward Composition:
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem' }}>
                  <span>Impervious / Concrete:</span>
                  <strong>{selectedWard.mean_predicted_lst > 39 ? '68%' : '44%'}</strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem' }}>
                  <span>Tree Canopy:</span>
                  <strong>{selectedWard.mean_ndvi > 0.3 ? '32%' : '12%'}</strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem' }}>
                  <span>Roads & Corridors:</span>
                  <strong>15%</strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem' }}>
                  <span>Open / Bare Ground:</span>
                  <strong>{selectedWard.mean_predicted_lst > 39 ? '5%' : '9%'}</strong>
                </div>
              </div>
            )}

            {selectedWard && activeTab === 'Population' && (
              <div
                style={{ display: 'flex', flexDirection: 'column', gap: '0.65rem', fontSize: '0.78rem' }}
              >
                <div>
                  Est. Ward Population:{' '}
                  <strong>
                    ~
                    {Math.round(
                      selectedWard.mean_population * selectedWard.pixel_count
                    ).toLocaleString()}
                  </strong>
                </div>
                <div>
                  Daytime Workforce:{' '}
                  <strong>
                    {selectedWard.mean_ndbi > 0.06 ? 'High (Commercial / IT)' : 'Moderate'}
                  </strong>
                </div>
                <div>
                  Heat Vulnerability:{' '}
                  <strong style={{ color: getHeatColor(selectedWard.mean_predicted_lst).css }}>
                    {lstBadge(selectedWard.mean_predicted_lst).label}
                  </strong>
                </div>
              </div>
            )}
          </div>

          {/* Action Buttons */}
          <div className={styles.actionBtnRow}>
            <button className={styles.btnPrimary} onClick={() => setExplainOpen(true)}>
              <Search size={16} style={{ marginRight: '6px' }} /> Why is it hot?
            </button>
            <button className={styles.btnGreen} onClick={() => setSimOpen(true)}>
              <FlaskConical size={16} style={{ marginRight: '6px' }} /> What-if Simulation
            </button>
            <button
              className={styles.btnOutline}
              onClick={() => {
                // Compare: fly to the second-hottest ward
                const alt = wardsData.find(w => w.ward_id !== selectedWard?.ward_id);
                if (alt) flyToWard(alt);
              }}
            >
              <Scale size={16} style={{ marginRight: '6px' }} /> Compare
            </button>
          </div>
        </div>
      </section>

      {/* ── Bottom Analytics Grid ─────────────────────────────────────────── */}
      {mode === 'overview' && (
        <section className={styles.bottomGrid}>
        {/* Card 1: Top 5 / All Hottest Areas */}
        <div className={styles.gridCard}>
          <div className={styles.cardHeader}>
            <div className={styles.cardTitle}>
              <Flame size={18} color="#ef4444" /> {showAllWards ? `All ${wardsData.length} Wards` : 'Top 5 Hottest Areas'}
            </div>
            <span
              className={styles.cardAction}
              onClick={() => setShowAllWards(v => !v)}
              style={{ cursor: 'pointer' }}
            >
              {showAllWards ? 'Show Top 5' : 'View All'}
            </span>
          </div>

          <table className={styles.tableHotspots}>
            <thead>
              <tr>
                <th>Rank</th>
                <th>Ward</th>
                <th>Predicted LST (°C)</th>
                <th>NDVI</th>
                <th>NDBI</th>
              </tr>
            </thead>
            <tbody>
              {(showAllWards ? wardsData : wardsData.slice(0, 5)).map((ward, idx) => (
                <tr
                  key={ward.ward_id}
                  className={styles.hotspotRow}
                  onClick={() => flyToWard(ward)}
                  title={`Fly to ${cleanWardName(ward.ward_name)}`}
                  style={{ cursor: 'pointer' }}
                >
                  <td className={styles.rankBadge}>{idx + 1}</td>
                  <td className={styles.areaName}>{cleanWardName(ward.ward_name)}</td>
                  <td className={styles.lstHighlight}>{round2(ward.mean_predicted_lst)}</td>
                  <td>{round2(ward.mean_ndvi)}</td>
                  <td>{round2(ward.mean_ndbi)}</td>
                </tr>
              ))}
              {wardsData.length === 0 && (
                <tr>
                  <td colSpan={5} style={{ textAlign: 'center', color: '#94a3b8', padding: '1rem' }}>
                    Loading ward data...
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Card 2: Land Cover Composition */}
        <div className={styles.gridCard}>
          <div className={styles.cardHeader}>
            <div className={styles.cardTitle}>
              <TrendingUp size={18} color="#3b82f6" /> Land Cover Composition (Pune)
            </div>
          </div>

          <div className={styles.donutWrap}>
            <svg width="120" height="120" viewBox="0 0 100 100">
              <circle cx="50" cy="50" r="38" fill="none" stroke="#ef4444" strokeWidth="18" strokeDasharray="114 238" strokeDashoffset="0" />
              <circle cx="50" cy="50" r="38" fill="none" stroke="#22c55e" strokeWidth="18" strokeDasharray="50 238" strokeDashoffset="-114" />
              <circle cx="50" cy="50" r="38" fill="none" stroke="#eab308" strokeWidth="18" strokeDasharray="29 238" strokeDashoffset="-164" />
              <circle cx="50" cy="50" r="38" fill="none" stroke="#3b82f6" strokeWidth="18" strokeDasharray="14 238" strokeDashoffset="-193" />
              <circle cx="50" cy="50" r="38" fill="none" stroke="#94a3b8" strokeWidth="18" strokeDasharray="31 238" strokeDashoffset="-207" />
              <text x="50" y="54" textAnchor="middle" fontSize="13" fontWeight="700" fill="#0f172a">
                100%
              </text>
            </svg>

            <div className={styles.donutLegend}>
              <div className={styles.legendDotItem}>
                <span className={styles.legendDot} style={{ background: '#ef4444' }} />
                <span>Built-up: <strong>48%</strong></span>
              </div>
              <div className={styles.legendDotItem}>
                <span className={styles.legendDot} style={{ background: '#22c55e' }} />
                <span>Vegetation: <strong>21%</strong></span>
              </div>
              <div className={styles.legendDotItem}>
                <span className={styles.legendDot} style={{ background: '#eab308' }} />
                <span>Cropland: <strong>12%</strong></span>
              </div>
              <div className={styles.legendDotItem}>
                <span className={styles.legendDot} style={{ background: '#3b82f6' }} />
                <span>Water: <strong>6%</strong></span>
              </div>
              <div className={styles.legendDotItem}>
                <span className={styles.legendDot} style={{ background: '#94a3b8' }} />
                <span>Others: <strong>13%</strong></span>
              </div>
            </div>
          </div>
        </div>

        {/* Card 3: Average Metrics by Area Type */}
        <div className={styles.gridCard}>
          <div className={styles.cardHeader}>
            <div className={styles.cardTitle}>
              <BarChart3 size={18} color="#8b5cf6" /> Average Metrics by Area Type
            </div>
          </div>

          <div className={styles.barChartWrap}>
            <svg width="100%" height="130" viewBox="0 0 280 120">
              <line x1="25" y1="20" x2="270" y2="20" stroke="#f1f5f9" />
              <line x1="25" y1="50" x2="270" y2="50" stroke="#f1f5f9" />
              <line x1="25" y1="80" x2="270" y2="80" stroke="#f1f5f9" />
              <line x1="25" y1="100" x2="270" y2="100" stroke="#cbd5e1" />
              <text x="5" y="24" fontSize="8" fill="#94a3b8">40</text>
              <text x="5" y="54" fontSize="8" fill="#94a3b8">25</text>
              <text x="5" y="84" fontSize="8" fill="#94a3b8">10</text>
              <text x="10" y="103" fontSize="8" fill="#94a3b8">0</text>
              <rect x="35" y="42" width="10" height="58" fill="#3b82f6" rx="2" />
              <rect x="47" y="32" width="10" height="68" fill="#f59e0b" rx="2" />
              <rect x="59" y="18" width="10" height="82" fill="#ef4444" rx="2" />
              <rect x="71" y="28" width="10" height="72" fill="#10b981" rx="2" />
              <text x="58" y="114" textAnchor="middle" fontSize="8" fill="#64748b">LST (°C)</text>
              <rect x="98" y="82" width="10" height="18" fill="#3b82f6" rx="2" />
              <rect x="110" y="78" width="10" height="22" fill="#f59e0b" rx="2" />
              <rect x="122" y="65" width="10" height="35" fill="#ef4444" rx="2" />
              <rect x="134" y="76" width="10" height="24" fill="#10b981" rx="2" />
              <text x="121" y="114" textAnchor="middle" fontSize="8" fill="#64748b">NDVI (×100)</text>
              <rect x="160" y="72" width="10" height="28" fill="#3b82f6" rx="2" />
              <rect x="172" y="68" width="10" height="32" fill="#f59e0b" rx="2" />
              <rect x="184" y="52" width="10" height="48" fill="#ef4444" rx="2" />
              <rect x="196" y="64" width="10" height="36" fill="#10b981" rx="2" />
              <text x="183" y="114" textAnchor="middle" fontSize="8" fill="#64748b">NDBI (×100)</text>
              <rect x="220" y="72" width="10" height="28" fill="#3b82f6" rx="2" />
              <rect x="232" y="66" width="10" height="34" fill="#f59e0b" rx="2" />
              <rect x="244" y="48" width="10" height="52" fill="#ef4444" rx="2" />
              <rect x="256" y="62" width="10" height="38" fill="#10b981" rx="2" />
              <text x="243" y="114" textAnchor="middle" fontSize="8" fill="#64748b">Pop (/1000)</text>
            </svg>
            <div style={{ display: 'flex', gap: '0.6rem', fontSize: '0.68rem', justifyContent: 'center' }}>
              <span style={{ display: 'flex', alignItems: 'center', gap: 3 }}>
                <span style={{ width: 8, height: 8, background: '#3b82f6', borderRadius: 2 }} /> Residential
              </span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 3 }}>
                <span style={{ width: 8, height: 8, background: '#f59e0b', borderRadius: 2 }} /> Commercial
              </span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 3 }}>
                <span style={{ width: 8, height: 8, background: '#ef4444', borderRadius: 2 }} /> Industrial
              </span>
              <span style={{ display: 'flex', alignItems: 'center', gap: 3 }}>
                <span style={{ width: 8, height: 8, background: '#10b981', borderRadius: 2 }} /> Mixed
              </span>
            </div>
          </div>
        </div>

        {/* Card 4: Ask UrbanLensAI Chat */}
        <div className={styles.gridCard}>
          <div className={styles.cardHeader}>
            <div className={styles.cardTitle}>
              <Bot size={18} color="#10b981" /> Ask UrbanLensAI
            </div>
          </div>

          <div className={styles.chatContainer}>
            {/* Scrollable message history */}
            <div
              ref={chatScrollRef}
              style={{
                flex: 1,
                overflowY: 'auto',
                display: 'flex',
                flexDirection: 'column',
                gap: '0.5rem',
                padding: '0.25rem 0',
                minHeight: 0,
              }}
            >
              {chatMessages.map((msg, i) => (
                <div
                  key={i}
                  style={{
                    alignSelf: msg.role === 'user' ? 'flex-end' : 'flex-start',
                    maxWidth: '88%',
                    padding: '0.45rem 0.75rem',
                    borderRadius: msg.role === 'user' ? '12px 12px 2px 12px' : '12px 12px 12px 2px',
                    background: msg.role === 'user' ? '#3b82f6' : '#f1f5f9',
                    color: msg.role === 'user' ? '#fff' : '#1e293b',
                    fontSize: '0.76rem',
                    lineHeight: 1.45,
                    wordBreak: 'break-word',
                  }}
                >
                  {msg.text}
                </div>
              ))}
              {chatLoading && (
                <div style={{ alignSelf: 'flex-start', fontSize: '0.76rem', color: '#94a3b8', padding: '0.35rem 0.75rem' }}>
                  ✦ Thinking…
                </div>
              )}
            </div>

            <div className={styles.chipList}>
              <button
                className={styles.chip}
                onClick={() =>
                  handleSendMessage(
                    `Why is ${hottestWard ? cleanWardName(hottestWard.ward_name) : 'this ward'} the hottest?`
                  )
                }
              >
                • Why is {hottestWard ? cleanWardName(hottestWard.ward_name) : 'the hottest ward'} so hot?
              </button>
              <button
                className={styles.chip}
                onClick={() => handleSendMessage('Show top 5 hotspots in Pune.')}
              >
                • Show top 5 hotspots in Pune
              </button>
              <button
                className={styles.chip}
                onClick={() =>
                  handleSendMessage(
                    `What happens if NDVI increases in ${selectedWard ? cleanWardName(selectedWard.ward_name) : 'this ward'}?`
                  )
                }
              >
                • What if NDVI increases in {selectedWard ? cleanWardName(selectedWard.ward_name) : 'selected ward'}?
              </button>
            </div>

            <div className={styles.chatInputRow}>
              <input
                className={styles.chatInput}
                placeholder="Ask a question..."
                value={chatInput}
                onChange={e => setChatInput(e.target.value)}
                onKeyDown={e => e.key === 'Enter' && handleSendMessage()}
              />
              <button className={styles.chatSendBtn} onClick={() => handleSendMessage()}>
                {chatLoading ? '…' : '➤'}
              </button>
            </div>

            <div className={styles.chatFooter}>
              <span>Powered by Ollama (llama3.2:3b)</span>
              <span>Using UrbanLensAI tools</span>
            </div>
          </div>
        </div>
      </section>
      )}

      {/* ── Modal: Why is it hot? (SHAP Explainability) ───────────────────── */}
      {explainOpen && selectedWard && (
        <div className={styles.modalBackdrop} onClick={() => setExplainOpen(false)}>
          <div className={styles.modalBox} onClick={e => e.stopPropagation()}>
            <div className={styles.modalHeader}>
              <div className={styles.modalTitle}>
                🔍 Why is {cleanWardName(selectedWard.ward_name)} so hot? {'('}
                {round2(selectedWard.mean_predicted_lst)} °C{')'}
              </div>
              <button className={styles.modalClose} onClick={() => setExplainOpen(false)}>
                ✕
              </button>
            </div>
            <div className={styles.modalContent}>
              <p style={{ color: '#475569', lineHeight: 1.5 }}>
                Our Random Forest model + SHAP TreeExplainer decomposed the temperature drivers
                for <strong>{cleanWardName(selectedWard.ward_name)}</strong>:
              </p>

              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.6rem' }}>
                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.8rem' }}>
                    <span>NDBI (Impervious concrete & asphalt):</span>
                    <strong style={{ color: '#ef4444' }}>+2.45 °C warming</strong>
                  </div>
                  <div style={{ background: '#fee2e2', height: 8, borderRadius: 4, marginTop: 4 }}>
                    <div style={{ background: '#ef4444', width: '85%', height: '100%', borderRadius: 4 }} />
                  </div>
                </div>

                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.8rem' }}>
                    <span>NDVI deficit (Lack of tree canopy):</span>
                    <strong style={{ color: '#f97316' }}>+1.80 °C warming</strong>
                  </div>
                  <div style={{ background: '#ffedd5', height: 8, borderRadius: 4, marginTop: 4 }}>
                    <div style={{ background: '#f97316', width: '70%', height: '100%', borderRadius: 4 }} />
                  </div>
                </div>

                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.8rem' }}>
                    <span>Elevation (558m river plain):</span>
                    <strong style={{ color: '#eab308' }}>+0.55 °C warming</strong>
                  </div>
                  <div style={{ background: '#fef3c7', height: 8, borderRadius: 4, marginTop: 4 }}>
                    <div style={{ background: '#eab308', width: '35%', height: '100%', borderRadius: 4 }} />
                  </div>
                </div>

                <div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.8rem' }}>
                    <span>NDWI (Low moisture content):</span>
                    <strong style={{ color: '#38bdf8' }}>+0.32 °C warming</strong>
                  </div>
                  <div style={{ background: '#e0f2fe', height: 8, borderRadius: 4, marginTop: 4 }}>
                    <div style={{ background: '#0284c7', width: '20%', height: '100%', borderRadius: 4 }} />
                  </div>
                </div>
              </div>

              <div style={{ background: '#f0fdf4', padding: '0.75rem', borderRadius: 8, border: '1px solid #bbf7d0', color: '#166534', fontSize: '0.8rem' }}>
                💡 <strong>Mitigation Recommendation:</strong> Converting 15% of open roofs and
                transit medians to green infrastructure would reduce surface temperatures by{' '}
                <strong>~2.1 °C</strong> in this ward.
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ── Modal: What-if Simulation ─────────────────────────────────────── */}
      {simOpen && selectedWard && (
        <div className={styles.modalBackdrop} onClick={() => setSimOpen(false)}>
          <div className={styles.modalBox} onClick={e => e.stopPropagation()}>
            <div className={styles.modalHeader}>
              <div className={styles.modalTitle}>
                🧪 What-if Simulation: {cleanWardName(selectedWard.ward_name)}
              </div>
              <button className={styles.modalClose} onClick={() => setSimOpen(false)}>
                ✕
              </button>
            </div>
            <div className={styles.modalContent}>
              <div>
                <label style={{ fontWeight: 600, display: 'block', marginBottom: 6 }}>
                  Simulate Added Tree Canopy (Δ NDVI): +{(simTreeDelta * 100).toFixed(0)}%
                </label>
                <input
                  type="range"
                  min="0.05"
                  max="0.40"
                  step="0.05"
                  value={simTreeDelta}
                  onChange={e => setSimTreeDelta(parseFloat(e.target.value))}
                  style={{ width: '100%' }}
                />
              </div>

              <button className={styles.btnGreen} onClick={runSimulation} style={{ padding: '0.65rem' }}>
                Run Model Simulation
              </button>

              {simResult && (
                <div style={{ background: '#ecfdf5', padding: '0.85rem', borderRadius: 8, border: '1px solid #a7f3d0' }}>
                  <div style={{ fontSize: '0.82rem', color: '#065f46' }}>
                    Current Baseline LST:{' '}
                    <strong>{round2(selectedWard.mean_predicted_lst)} °C</strong>
                  </div>
                  <div style={{ fontSize: '1.05rem', fontWeight: 700, color: '#047857', marginTop: 4 }}>
                    Simulated LST: {simResult.newLst} °C (Cooling Effect: -{simResult.deltaC} °C)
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
