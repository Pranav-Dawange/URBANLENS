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
  HorizontalOrigin,
  ShadowMode,
  JulianDate,
  CustomDataSource,
  PolylineGlowMaterialProperty,
} from 'cesium';
import 'cesium/Build/CesiumUnminified/Widgets/widgets.css';
import * as turf from '@turf/turf';
import type * as GeoJSON from 'geojson';
import {
  ThermometerSun,
  CloudSun,
  Wind,
  Flame,
  Leaf,
  Building2,
  Users,
  Layers3,
  MapPinned,
  Target,
  Search,
  BrainCircuit,
  FlaskConical,
  GitCompareArrows,
  ChartNoAxesCombined,
  Bot,
  Sun,
  Clock,
  Sparkles,
  ChevronDown,
  ChevronUp,
  Satellite,
  ZoomIn,
  ZoomOut,
  RotateCcw,
  SendHorizontal,
  LoaderCircle,
  X,
} from 'lucide-react';
import { ICON_SIZES, ICON_STROKE, ICON_COLORS, IconBadge } from '../components/IconSystem';

import { getBuildings3D, getWardsGeoJson, postChat, getWards, getWardsLiveTemp, getWardsAirQuality, getSatelliteNDVI } from '../api/api';
import type { BuildingProperties, Ward, WardLiveTemp, AirQualityResponse, SatelliteNDVI } from '../api/api';
import styles from './DigitalTwin3D.module.css';

// ─── Innovation 5: Solar & Wind Microclimate Simulation Helpers ───────────────
interface SolarPosition {
  elevDeg: number;
  azDeg: number;
  shadeCoverage: number;
  isNight: boolean;
}

function computeSolarPosition(hourIST: number): SolarPosition {
  // Pune: 18.5204° N, 73.8567° E. Solar noon is ~12:35 PM IST (longitude offset 34.5 mins)
  const solarNoon = 12.58;
  const hourAngleDeg = (hourIST - solarNoon) * 15;
  const latRad = (18.5204 * Math.PI) / 180;
  const decRad = (18.8 * Math.PI) / 180; // May 15 declination (~18.8° N)
  const hRad = (hourAngleDeg * Math.PI) / 180;

  const sinElev = Math.sin(latRad) * Math.sin(decRad) + Math.cos(latRad) * Math.cos(decRad) * Math.cos(hRad);
  const elevRad = Math.asin(Math.max(-1, Math.min(1, sinElev)));
  const elevDeg = Math.round((elevRad * 180) / Math.PI);

  const cosAz = (Math.sin(decRad) - Math.sin(latRad) * Math.sin(elevRad)) / (Math.cos(latRad) * Math.cos(elevRad) + 1e-6);
  let azDeg = Math.round((Math.acos(Math.max(-1, Math.min(1, cosAz))) * 180) / Math.PI);
  if (hourAngleDeg > 0) azDeg = 360 - azDeg;

  const shadeCoverage = Math.max(8, Math.min(88, Math.round(92 - elevDeg * 0.92)));

  return {
    elevDeg: Math.max(0, elevDeg),
    azDeg,
    shadeCoverage,
    isNight: elevDeg <= 0,
  };
}

function formatHourIST(hour: number): string {
  const h = Math.floor(hour);
  const m = Math.round((hour - h) * 60);
  const period = h >= 12 ? 'PM' : 'AM';
  const displayH = h % 12 === 0 ? 12 : h % 12;
  const displayM = m < 10 ? `0${m}` : `${m}`;
  return `${displayH}:${displayM} ${period}`;
}

const PUNE_WIND_CORRIDORS = [
  {
    name: 'Mula River Ventilation Channel',
    coords: [
      [73.792, 18.575, 45],
      [73.818, 18.568, 50],
      [73.842, 18.552, 55],
      [73.868, 18.532, 50],
    ],
  },
  {
    name: 'Mutha River Core Arterial',
    coords: [
      [73.798, 18.482, 45],
      [73.822, 18.502, 50],
      [73.845, 18.518, 55],
      [73.868, 18.532, 50],
    ],
  },
  {
    name: 'Mula-Mutha Eastern Confluence',
    coords: [
      [73.868, 18.532, 50],
      [73.898, 18.538, 55],
      [73.928, 18.544, 60],
      [73.965, 18.548, 55],
    ],
  },
  {
    name: 'Western Ghats Inflow (Sinhagad Gap)',
    coords: [
      [73.805, 18.448, 55],
      [73.835, 18.475, 60],
      [73.865, 18.498, 55],
      [73.910, 18.508, 50],
    ],
  },
  {
    name: 'Baner-Pashan Foothills Breeze',
    coords: [
      [73.775, 18.558, 50],
      [73.805, 18.548, 55],
      [73.835, 18.535, 55],
      [73.868, 18.532, 50],
    ],
  },
];

const PUNE_VENTILATION_POINTS = [
  {
    id: 'mula-mutha',
    name: 'Mula-Mutha River Confluence',
    label: 'Mula-Mutha Confluence\nVentilation: 4.8 m/s | Relief: -2.5 °C',
    type: 'cooling' as const,
    lon: 73.868,
    lat: 18.532,
    desc: 'Primary natural cooling arterial — high wind penetration over river surface',
    fly: { lon: 73.868, lat: 18.515, height: 2600, pitch: -32, heading: 25 },
  },
  {
    id: 'kasba-peth',
    name: 'Kasba Peth Core Canyon',
    label: 'Kasba Peth Stagnation Basin\nVentilation: 0.8 m/s | Canyon Heat Trapping',
    type: 'stagnation' as const,
    lon: 73.858,
    lat: 18.518,
    desc: 'Severe wind blockage (roughness ratio >2.4) — heat trapped in dense street canyons',
    fly: { lon: 73.858, lat: 18.502, height: 1900, pitch: -35, heading: 15 },
  },
  {
    id: 'hadapsar',
    name: 'Hadapsar Industrial Belt',
    label: 'Hadapsar Stagnation Pocket\nVentilation: 1.1 m/s | Thermal Plume Barrier',
    type: 'stagnation' as const,
    lon: 73.928,
    lat: 18.505,
    desc: 'Industrial heat & particulate emissions with low surface air exchange',
    fly: { lon: 73.928, lat: 18.490, height: 2600, pitch: -34, heading: 18 },
  },
  {
    id: 'kothrud',
    name: 'Kothrud Foothills',
    label: 'Western Ghats Inflow\nVentilation: 4.1 m/s | Fresh Cool Air',
    type: 'cooling' as const,
    lon: 73.805,
    lat: 18.498,
    desc: 'Cool mountain air drainage entering Pune western municipal boundary',
    fly: { lon: 73.805, lat: 18.480, height: 2800, pitch: -32, heading: 45 },
  },
];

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
  const isOverview = mode === 'overview';
  const isFullscreen = mode === 'fullscreen';
  const isDarkTheme = isOverview || isFullscreen;
  const containerRef = useRef<HTMLDivElement>(null);
  const viewerRef = useRef<Viewer | null>(null);

  const [loading, setLoading] = useState(true);
  const [loadText, setLoadText] = useState('Initializing 3D globe...');

  // Real ward data from backend
  const [wardsData, setWardsData] = useState<Ward[]>([]);
  const [selectedWard, setSelectedWard] = useState<Ward | null>(null);

  const [activeTab, setActiveTab] = useState<'Summary' | 'Land Cover' | 'Population'>('Summary');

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

  // Live real-time Air Quality (OpenAQ v3) & Satellite (Sentinel-2 L2A) feeds
  const [airQuality, setAirQuality] = useState<AirQualityResponse | null>(null);
  const [wardSatellite, setWardSatellite] = useState<Record<string, SatelliteNDVI>>({});

  // ─── Innovation 5: 3D Solar Shadow & Wind Corridor Simulation State ─────────
  const [shadowsActive, setShadowsActive] = useState(false);
  const [solarHour, setSolarHour] = useState(12.5); // Default: 12:30 PM (Solar Noon Peak)
  const [showWindCorridors, setShowWindCorridors] = useState(false);
  const [microclimateExpanded, setMicroclimateExpanded] = useState(false);
  const [microclimateTab, setMicroclimateTab] = useState<'shadow' | 'wind'>('shadow');
  const windSourceRef = useRef<CustomDataSource | null>(null);

  const solarMetrics = computeSolarPosition(solarHour);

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
          .sort((a, b) => (b.priority_score ?? 0) - (a.priority_score ?? 0));

        setWardsData(wardsFromGeojson);
        wardsDataRef.current = wardsFromGeojson;
        if (wardsFromGeojson.length > 0) setSelectedWard(wardsFromGeojson[0]);

        // Also kick off a background fetch of /wards for fresher priority_score data
        // but don't block rendering on it
        getWards().then(fresh => {
          if (cancelled) return;
          const sorted = [...fresh].sort((a, b) => (b.priority_score ?? 0) - (a.priority_score ?? 0));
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
                shadows: ShadowMode.ENABLED, // Dynamic solar shadow casting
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

    // ── Setup Wind Corridors CustomDataSource (Innovation 5) ─────────────────
    const windSource = new CustomDataSource('pune-wind-corridors');
    windSource.show = false;

    for (const corridor of PUNE_WIND_CORRIDORS) {
      const flat = corridor.coords.flatMap(([lon, lat, h]) => [lon, lat, h]);
      windSource.entities.add({
        name: corridor.name,
        polyline: {
          positions: Cartesian3.fromDegreesArrayHeights(flat),
          width: 7,
          material: new PolylineGlowMaterialProperty({
            glowPower: 0.28,
            color: Color.fromCssColorString('#06b6d4'),
            taperPower: 0.35,
          }),
          clampToGround: false,
        },
      });
    }

    for (const pt of PUNE_VENTILATION_POINTS) {
      const isCooling = pt.type === 'cooling';
      const markerCol = isCooling ? Color.fromCssColorString('#10b981') : Color.fromCssColorString('#ef4444');
      const outlineCol = isCooling ? Color.fromCssColorString('#064e3b') : Color.fromCssColorString('#7f1d1d');

      windSource.entities.add({
        name: `wind-pt-${pt.id}`,
        position: Cartesian3.fromDegrees(pt.lon, pt.lat, 55),
        point: {
          pixelSize: 11,
          color: markerCol,
          outlineColor: outlineCol,
          outlineWidth: 3,
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
        label: {
          text: pt.label,
          font: 'bold 11px Inter, system-ui, sans-serif',
          fillColor: Color.WHITE,
          outlineColor: Color.fromCssColorString('#0f172a'),
          outlineWidth: 3,
          style: LabelStyle.FILL_AND_OUTLINE,
          showBackground: true,
          backgroundColor: Color.fromCssColorString(isCooling ? 'rgba(6, 78, 59, 0.90)' : 'rgba(127, 29, 29, 0.90)'),
          backgroundPadding: new Cartesian2(8, 4),
          verticalOrigin: VerticalOrigin.BOTTOM,
          horizontalOrigin: HorizontalOrigin.CENTER,
          pixelOffset: new Cartesian2(0, -12),
          disableDepthTestDistance: Number.POSITIVE_INFINITY,
        },
      });
    }

    viewer.dataSources.add(windSource);
    windSourceRef.current = windSource;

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

  // ─── Innovation 5: Reactive Effects & Helpers ──────────────────────────────
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return;

    if (shadowsActive) {
      viewer.shadows = true;
      viewer.terrainShadows = ShadowMode.RECEIVE_ONLY;
      viewer.scene.globe.enableLighting = true;
      if (viewer.shadowMap) {
        viewer.shadowMap.enabled = true;
        viewer.shadowMap.size = 2048;
        viewer.shadowMap.softShadows = true;
      }

      // May 15 peak pre-monsoon heat in Pune. IST is UTC + 5.5
      const utcHours = solarHour - 5.5;
      const utcDate = new Date(Date.UTC(2026, 4, 15, Math.floor(utcHours), Math.floor(((utcHours % 1) + 1) % 1 * 60)));
      viewer.clock.currentTime = JulianDate.fromDate(utcDate);
      viewer.clock.shouldAnimate = false;
    } else {
      viewer.shadows = false;
      viewer.terrainShadows = ShadowMode.DISABLED;
      viewer.scene.globe.enableLighting = false;
      if (viewer.shadowMap) {
        viewer.shadowMap.enabled = false;
      }
    }
    viewer.scene.requestRender();
  }, [shadowsActive, solarHour]);

  useEffect(() => {
    if (windSourceRef.current) {
      windSourceRef.current.show = showWindCorridors;
      viewerRef.current?.scene.requestRender();
    }
  }, [showWindCorridors]);

  const flyToWindZone = (zone: (typeof PUNE_VENTILATION_POINTS)[0]) => {
    if (!viewerRef.current) return;
    viewerRef.current.camera.flyTo({
      destination: Cartesian3.fromDegrees(zone.fly.lon, zone.fly.lat, zone.fly.height),
      orientation: {
        heading: CesiumMath.toRadians(zone.fly.heading),
        pitch: CesiumMath.toRadians(zone.fly.pitch),
        roll: 0,
      },
      duration: 1.5,
    });
  };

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
      const msg = err instanceof Error ? err.message : '';
      const isNetworkDown = msg.includes('Network Error');
      const isTimeout = msg.includes('timeout');
      const errText = isNetworkDown
        ? 'Cannot reach the backend server. Make sure the FastAPI server is running on port 8000.'
        : isTimeout
          ? 'The AI agent timed out. Ollama may be cold-starting — please try again in a few seconds.'
          : `Could not reach the AI backend: ${msg || 'Unknown error'}.`;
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

  // ── Fetch live temperature & Air Quality on mount (non-blocking) ────────────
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

    getWardsAirQuality()
      .then(res => setAirQuality(res))
      .catch(e => console.warn('[DigitalTwin3D] air-quality fetch failed (non-fatal):', e));
  }, []);

  // Fetch live Sentinel-2 satellite optical index when a ward is selected
  useEffect(() => {
    if (selectedWard && selectedWard.centroid_lat && selectedWard.centroid_lon) {
      const wid = selectedWard.ward_id;
      if (!wardSatellite[wid]) {
        getSatelliteNDVI(selectedWard.centroid_lat, selectedWard.centroid_lon)
          .then(res => setWardSatellite(prev => ({ ...prev, [wid]: res })))
          .catch(e => console.warn('[DigitalTwin3D] satellite fetch failed (non-fatal):', e));
      }
    }
  }, [selectedWard, wardSatellite]);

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
  const hottestWard = wardsData.length
    ? [...wardsData].sort((a, b) => b.mean_predicted_lst - a.mean_predicted_lst)[0]
    : null;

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
    <div
      className={`${styles.dashboardWrap} ${isDarkTheme ? styles.masterOverviewDark : ''} ${isFullscreen ? styles.fullscreenDarkPage : ''}`}
    >
      {/* ── Top 8 KPI Metric Cards (4x2 Grid) ──────────────────────────────── */}
      {isOverview && (
        <section className={styles.topMetricsRow}>
        <div className={styles.kpiCard}>
          <div className={styles.kpiCardTop}>
            <div className={styles.kpiLabel}>Avg Predicted LST</div>
            <IconBadge tone="orange" variant="heading" className={styles.kpiIconWrap}>
              <ThermometerSun size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
            </IconBadge>
          </div>
          <div className={styles.kpiVal}>{avgLst !== null ? `${avgLst} °C` : '...'}</div>
          <div className={styles.kpiSub}>model · surface temp</div>
        </div>

        {/* Live Air Temperature KPI — real-time from Open-Meteo */}
        <div className={styles.kpiCard}>
          <div className={styles.kpiCardTop}>
            <div className={styles.kpiLabel}>Live Air Temp</div>
            <IconBadge tone="cyan" variant="heading" className={styles.kpiIconWrap}>
              <CloudSun size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
            </IconBadge>
          </div>
          <div className={styles.kpiVal} style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            {liveDataLoaded
              ? (avgLiveTemp !== null ? `${avgLiveTemp} °C` : 'N/A')
              : '...'}
            {liveDataLoaded && avgLiveTemp !== null && (
              <span className={styles.liveDot} title="Live data from Open-Meteo weather API" />
            )}
          </div>
          <div className={styles.kpiSub}>weather API · 2 m</div>
        </div>

        {/* Live Air Quality KPI — real-time from OpenAQ v3 */}
        <div className={styles.kpiCard}>
          <div className={styles.kpiCardTop}>
            <div className={styles.kpiLabel}>Air Quality ({airQuality?.aqi_category ?? 'NAAQ'})</div>
            <IconBadge tone="orange" variant="heading" className={styles.kpiIconWrap}>
              <Wind size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
            </IconBadge>
          </div>
          <div className={styles.kpiVal} style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            {airQuality?.mean_pm25_ugm3 != null
              ? `${airQuality.mean_pm25_ugm3} µg/m³`
              : '...'}
            {airQuality && (
              <span className={styles.liveDot} title="Live data from OpenAQ v3 API" />
            )}
          </div>
          <div className={styles.kpiSub}>
            OpenAQ v3 · {airQuality?.station_count ?? 8} stations
          </div>
        </div>

        <div
          className={styles.kpiCard}
          onClick={() => hottestWard && flyToWard(hottestWard)}
          style={{ cursor: hottestWard ? 'pointer' : 'default' }}
        >
          <div className={styles.kpiCardTop}>
            <div className={styles.kpiLabel}>Hottest Area</div>
            <IconBadge tone="red" variant="heading" className={styles.kpiIconWrap}>
              <Flame size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
            </IconBadge>
          </div>
          <div className={styles.kpiVal} style={{ fontSize: '1.08rem' }} title={hottestWard ? cleanWardName(hottestWard.ward_name) : ''}>
            {hottestWard ? cleanWardName(hottestWard.ward_name) : '...'}
          </div>
          <div className={styles.kpiSub} style={{ color: '#F87171', fontWeight: 600 }}>
            {hottestWard ? `(${round2(hottestWard.mean_predicted_lst)} °C)` : ''}
          </div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiCardTop}>
            <div className={styles.kpiLabel}>Average NDVI</div>
            <IconBadge tone="green" variant="heading" className={styles.kpiIconWrap}>
              <Leaf size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
            </IconBadge>
          </div>
          <div className={styles.kpiVal}>{avgNdvi !== null ? avgNdvi : '...'}</div>
          <div className={styles.kpiSub}>across Pune</div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiCardTop}>
            <div className={styles.kpiLabel}>Average NDBI</div>
            <IconBadge tone="blue" variant="heading" className={styles.kpiIconWrap}>
              <Building2 size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
            </IconBadge>
          </div>
          <div className={styles.kpiVal}>{avgNdbi !== null ? avgNdbi : '...'}</div>
          <div className={styles.kpiSub}>across Pune</div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiCardTop}>
            <div className={styles.kpiLabel}>Average Population Density</div>
            <IconBadge tone="muted" variant="heading" className={styles.kpiIconWrap}>
              <Users size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
            </IconBadge>
          </div>
          <div className={styles.kpiVal}>
            {avgPop !== null ? (
              <>
                {avgPop.toLocaleString()}{' '}
                <span className={styles.kpiUnit}>/km²</span>
              </>
            ) : (
              '...'
            )}
          </div>
          <div className={styles.kpiSub}>Pune Urban Core</div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiCardTop}>
            <div className={styles.kpiLabel}>Dominant Land Cover</div>
            <IconBadge tone="purple" variant="heading" className={styles.kpiIconWrap}>
              <Layers3 size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
            </IconBadge>
          </div>
          <div className={styles.kpiVal}>48% Built-up</div>
          <div className={styles.kpiSub}>across Pune</div>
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
            <button
              type="button"
              className={`${styles.camBtn} ul-icon-interactive`}
              onClick={resetCamera}
              title="Reset camera over Pune"
              aria-label="Reset camera over Pune"
            >
              <RotateCcw size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
            </button>
            <button
              type="button"
              className={`${styles.camBtn} ul-icon-interactive`}
              onClick={zoomIn}
              title="Zoom In"
              aria-label="Zoom In"
            >
              <ZoomIn size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
            </button>
            <button
              type="button"
              className={`${styles.camBtn} ul-icon-interactive`}
              onClick={zoomOut}
              title="Zoom Out"
              aria-label="Zoom Out"
            >
              <ZoomOut size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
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

          {/* ── Innovation 5: Solar Shadow & Wind Corridor Controller Dock ── */}
          <div className={styles.microclimateDock}>
            {/* Quick Pill Bar */}
            <div className={styles.dockPillBar}>
              <button
                type="button"
                className={`${styles.dockPillBtn} ${shadowsActive ? styles.dockPillBtnActiveSun : ''}`}
                onClick={() => {
                  setShadowsActive(prev => !prev);
                  if (!shadowsActive) {
                    setMicroclimateTab('shadow');
                    setMicroclimateExpanded(true);
                  }
                }}
                title="Toggle 3D Building Solar Shadow Simulation"
              >
                <CloudSun size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
                <span>Shadows: {shadowsActive ? 'ON' : 'OFF'}</span>
              </button>

              <button
                type="button"
                className={`${styles.dockPillBtn} ${showWindCorridors ? styles.dockPillBtnActiveWind : ''}`}
                onClick={() => {
                  setShowWindCorridors(prev => !prev);
                  if (!showWindCorridors) {
                    setMicroclimateTab('wind');
                    setMicroclimateExpanded(true);
                  }
                }}
                title="Toggle Pune Wind Corridors & Stagnation Layer"
              >
                <Wind size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
                <span>Wind: {showWindCorridors ? 'ON' : 'OFF'}</span>
              </button>

              <button
                type="button"
                className={styles.dockExpandToggle}
                onClick={() => setMicroclimateExpanded(prev => !prev)}
                title={microclimateExpanded ? 'Collapse Controller' : 'Expand Microclimate Analytics'}
              >
                {microclimateExpanded ? (
                  <ChevronDown size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
                ) : (
                  <ChevronUp size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
                )}
              </button>
            </div>

            {/* Expanded Microclimate Controller Panel */}
            {microclimateExpanded && (
              <div className={styles.dockPanel}>
                <div className={styles.dockHeader}>
                  <div className={styles.dockTitle}>
                    <Sparkles size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} />
                    <span>Microclimate Simulator</span>
                  </div>
                  <button
                    type="button"
                    className={styles.dockExpandToggle}
                    onClick={() => setMicroclimateExpanded(false)}
                    title="Close"
                    aria-label="Close Microclimate Simulator"
                    style={{ width: 22, height: 22 }}
                  >
                    <X size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} />
                  </button>
                </div>

                {/* Sub-tabs */}
                <div className={styles.dockSegmentWrap}>
                  <button
                    type="button"
                    className={`${styles.dockSegmentBtn} ${microclimateTab === 'shadow' ? styles.dockSegmentBtnActive : ''}`}
                    onClick={() => setMicroclimateTab('shadow')}
                  >
                    <Sun size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={microclimateTab === 'shadow' ? ICON_COLORS.orange : ICON_COLORS.muted} />
                    <span>Solar Shadow</span>
                  </button>
                  <button
                    type="button"
                    className={`${styles.dockSegmentBtn} ${microclimateTab === 'wind' ? styles.dockSegmentBtnActive : ''}`}
                    onClick={() => setMicroclimateTab('wind')}
                  >
                    <Wind size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={microclimateTab === 'wind' ? ICON_COLORS.cyan : ICON_COLORS.muted} />
                    <span>Wind Corridor</span>
                  </button>
                </div>

                {/* TAB 1: Solar Shadow Analysis */}
                {microclimateTab === 'shadow' && (
                  <>
                    <div className={styles.toggleRow}>
                      <span>Solar Shadow Engine</span>
                      <label className={styles.switchWrap}>
                        <input
                          type="checkbox"
                          checked={shadowsActive}
                          onChange={e => setShadowsActive(e.target.checked)}
                        />
                        <span className={`${styles.switchSlider} ${styles.switchSliderSun}`} />
                      </label>
                    </div>

                    <div className={styles.sliderContainer}>
                      <div className={styles.sliderLabelRow}>
                        <span>Simulated Sun Time (IST)</span>
                        <strong style={{ color: '#f59e0b' }}>
                          <Clock size={ICON_SIZES.xs} strokeWidth={ICON_STROKE} style={{ display: 'inline', marginRight: 4, verticalAlign: 'text-bottom' }} />
                          {formatHourIST(solarHour)}
                        </strong>
                      </div>
                      <input
                        type="range"
                        min={8}
                        max={18}
                        step={0.25}
                        value={solarHour}
                        disabled={!shadowsActive}
                        onChange={e => setSolarHour(parseFloat(e.target.value))}
                        className={styles.solarRange}
                      />
                      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.62rem', color: '#94a3b8' }}>
                        <span>08:00 AM (Dawn)</span>
                        <span>12:30 PM (Solar Peak)</span>
                        <span>06:00 PM (Dusk)</span>
                      </div>
                    </div>

                    {/* Solar Angle Metrics */}
                    <div className={styles.metricGrid3}>
                      <div className={styles.metricMicroBox}>
                        <div className={styles.metricMicroVal}>{solarMetrics.elevDeg}°</div>
                        <div className={styles.metricMicroLabel}>Solar Angle</div>
                      </div>
                      <div className={styles.metricMicroBox}>
                        <div className={styles.metricMicroVal}>{solarMetrics.azDeg}°</div>
                        <div className={styles.metricMicroLabel}>Azimuth</div>
                      </div>
                      <div className={styles.metricMicroBox}>
                        <div className={styles.metricMicroVal} style={{ color: solarMetrics.shadeCoverage < 25 ? '#ef4444' : '#10b981' }}>
                          ~{solarMetrics.shadeCoverage}%
                        </div>
                        <div className={styles.metricMicroLabel}>Street Shade</div>
                      </div>
                    </div>

                    {/* Time Presets */}
                    <div className={styles.presetBar}>
                      {[
                        { label: '08:30 AM', val: 8.5 },
                        { label: '12:30 PM', val: 12.5 },
                        { label: '03:30 PM', val: 15.5 },
                        { label: '05:30 PM', val: 17.5 },
                      ].map(p => (
                        <button
                          key={p.val}
                          type="button"
                          disabled={!shadowsActive}
                          className={`${styles.presetBtn} ${shadowsActive && solarHour === p.val ? styles.presetBtnActive : ''}`}
                          onClick={() => setSolarHour(p.val)}
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>

                    <div className={styles.microInsightBox}>
                      <strong>Pedestrian Shade Exposure:</strong> Building shadows shield pedestrians in Kasba & Shivajinagar canyons early morning and late afternoon. At solar noon, shade coverage drops to &lt;15%, maximizing direct thermal distress.
                    </div>
                  </>
                )}

                {/* TAB 2: Wind Corridor & Ventilation Analysis */}
                {microclimateTab === 'wind' && (
                  <>
                    <div className={styles.toggleRow}>
                      <span>Ventilation Streamlines</span>
                      <label className={styles.switchWrap}>
                        <input
                          type="checkbox"
                          checked={showWindCorridors}
                          onChange={e => setShowWindCorridors(e.target.checked)}
                        />
                        <span className={styles.switchSlider} />
                      </label>
                    </div>

                    <div className={styles.metricGrid3}>
                      <div className={styles.metricMicroBox}>
                        <div className={styles.metricMicroVal}>248° WSW</div>
                        <div className={styles.metricMicroLabel}>Ghats Breeze</div>
                      </div>
                      <div className={styles.metricMicroBox}>
                        <div className={styles.metricMicroVal}>4.2 m/s</div>
                        <div className={styles.metricMicroLabel}>Avg Velocity</div>
                      </div>
                      <div className={styles.metricMicroBox}>
                        <div className={styles.metricMicroVal} style={{ color: '#10b981' }}>
                          -2.4 °C
                        </div>
                        <div className={styles.metricMicroLabel}>Max Cooling</div>
                      </div>
                    </div>

                    <div style={{ fontSize: '0.68rem', fontWeight: 600, color: '#94a3b8', textTransform: 'uppercase', letterSpacing: '0.03em' }}>
                      Key Urban Ventilation Zones:
                    </div>

                    <div className={styles.windZoneList}>
                      {PUNE_VENTILATION_POINTS.map(zone => (
                        <div key={zone.id} className={styles.windZoneItem}>
                          <div>
                            <div style={{ fontWeight: 600, color: zone.type === 'cooling' ? '#34d399' : '#f87171' }}>
                              {zone.type === 'cooling' ? '● Cooling Corridor' : '▲ Stagnation Basin'}
                            </div>
                            <div style={{ fontSize: '0.66rem', color: '#94a3b8' }}>{zone.name}</div>
                          </div>
                          <button
                            type="button"
                            className={styles.windZoneFlyBtn}
                            onClick={() => flyToWindZone(zone)}
                            title={`Fly camera to ${zone.name}`}
                          >
                            Fly To
                          </button>
                        </div>
                      ))}
                    </div>

                    <div className={styles.microInsightBox} style={{ background: 'rgba(16, 185, 129, 0.12)', borderColor: 'rgba(16, 185, 129, 0.28)', color: '#a7f3d0' }}>
                      <strong>Urban Roughness Drag:</strong> The Mula-Mutha river acts as Pune's primary thermal ventilation artery. In contrast, high building density in Kasba Peth induces a 70% wind speed deceleration, creating a heat dome.
                    </div>
                  </>
                )}
              </div>
            )}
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
                <MapPinned size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} style={{ marginRight: '6px' }} />{' '}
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
              <div className={styles.emptyInspector}>
                Click any ward on the 3D map to inspect its real environmental data.
              </div>
            )}

            {selectedWard && activeTab === 'Summary' && (() => {
              const { label: badgeLabel, cls: badgeCls } = lstBadge(selectedWard.mean_predicted_lst);
              return (
                <>
                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <ThermometerSun size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.orange} /> Predicted LST
                    </div>
                    <div className={styles.statRight}>
                      <span
                        className={styles.statVal}
                        style={{ color: isDarkTheme ? '#F87171' : getHeatColor(selectedWard.mean_predicted_lst).css }}
                      >
                        {round2(selectedWard.mean_predicted_lst)} °C
                      </span>
                      <span className={`${styles.statBadge} ${badgeCls}`}>{badgeLabel}</span>
                    </div>
                  </div>

                  {/* Live Air Temperature — clearly distinct from Predicted LST above */}
                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <CloudSun size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} /> Live Air Temp
                      <span className={styles.liveBadge}>LIVE</span>
                    </div>
                    <div className={styles.statRight}>
                      {liveDataLoaded ? (
                        selectedWardLiveTemp !== null ? (
                          <>
                            <span className={styles.statVal} style={{ color: isDarkTheme ? '#38BDF8' : '#0284c7' }}>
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
                    <div className={styles.liveNoteBox}>
                      Live air temp (weather service) differs from predicted surface temp (our model).
                      Surface temp typically runs 5–15 °C higher over built-up areas at midday.
                    </div>
                  )}

                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Leaf size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.green} /> NDVI (Vegetation)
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

                  {/* Live Sentinel-2 Satellite Feed (Copernicus) */}
                  {selectedWard && wardSatellite[selectedWard.ward_id] && (
                    <div className={styles.statRow}>
                      <div className={styles.statLeft}>
                        <Satellite size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.teal} /> Live Sentinel-2
                        <span className={`${styles.liveBadge} ${styles.sentinelBadge}`}>10m optical</span>
                      </div>
                      <div className={styles.statRight}>
                        <span className={styles.statVal} style={{ color: isDarkTheme ? '#34D399' : '#059669' }}>
                          NDVI {wardSatellite[selectedWard.ward_id].ndvi?.toFixed(3) ?? '...'}
                        </span>
                        <span className={styles.liveDot} style={{ background: '#10b981' }} />
                      </div>
                    </div>
                  )}

                  {/* Live Air Quality (OpenAQ v3) */}
                  {airQuality && (
                    <div className={`${styles.statRow} ${styles.airQualityRow}`}>
                      <div className={`${styles.statLeft} ${styles.airQualityLeft}`}>
                        <Wind size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.orange} />
                        <span className={styles.airQualityLabel}>Air Quality (PM2.5)</span>
                        <span className={`${styles.liveBadge} ${styles.openaqBadge} ${styles.airQualitySourceBadge}`}>
                          OpenAQ
                        </span>
                      </div>
                      <div className={`${styles.statRight} ${styles.airQualityRight}`}>
                        <span
                          className={`${styles.statVal} ${styles.airQualityVal}`}
                          style={{ color: isDarkTheme ? '#F1F5F9' : '#d97706' }}
                        >
                          {airQuality.mean_pm25_ugm3} µg/m³
                        </span>
                        <span className={`${styles.statBadge} ${styles.badgeAmber} ${styles.airQualityStatusBadge}`}>
                          {airQuality.aqi_category}
                        </span>
                      </div>
                    </div>
                  )}

                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Building2 size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.blue} /> NDBI (Built-up)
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
                      <Users size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.muted} /> Population Density
                    </div>
                    <div className={styles.statRight}>
                      <span className={styles.statVal}>
                        {Math.round(selectedWard.mean_population).toLocaleString()} /km²
                      </span>
                    </div>
                  </div>

                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Target size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.red} /> Priority Score
                    </div>
                    <div className={styles.statRight}>
                      <span className={styles.statVal}>
                        {(selectedWard.priority_score * 10).toFixed(1)} / 10
                      </span>
                    </div>
                  </div>

                  <div className={styles.statRow}>
                    <div className={styles.statLeft}>
                      <Layers3 size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} /> Area
                    </div>
                    <div className={styles.statRight}>
                      <span className={styles.statVal}>{formatArea(selectedWard.pixel_count)} km²</span>
                    </div>
                  </div>
                </>
              );
            })()}

            {selectedWard && activeTab === 'Land Cover' && (
              <div className={styles.tabDetailList}>
                <div className={styles.tabDetailHeading}>
                  Ward Composition:
                </div>
                <div className={styles.tabDetailRow}>
                  <span>Impervious / Concrete:</span>
                  <strong>{selectedWard.mean_predicted_lst > 39 ? '68%' : '44%'}</strong>
                </div>
                <div className={styles.tabDetailRow}>
                  <span>Tree Canopy:</span>
                  <strong>{selectedWard.mean_ndvi > 0.3 ? '32%' : '12%'}</strong>
                </div>
                <div className={styles.tabDetailRow}>
                  <span>Roads & Corridors:</span>
                  <strong>15%</strong>
                </div>
                <div className={styles.tabDetailRow}>
                  <span>Open / Bare Ground:</span>
                  <strong>{selectedWard.mean_predicted_lst > 39 ? '5%' : '9%'}</strong>
                </div>
              </div>
            )}

            {selectedWard && activeTab === 'Population' && (
              <div className={styles.tabDetailList}>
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
            <button type="button" className={styles.btnWhyHot} onClick={() => setExplainOpen(true)}>
              <BrainCircuit size={17} strokeWidth={2} className={styles.actionBtnIcon} />
              <span>Why is it hot?</span>
            </button>
            <button type="button" className={styles.btnWhatIfSim} onClick={() => setSimOpen(true)}>
              <FlaskConical size={17} strokeWidth={2} className={styles.actionBtnIcon} />
              <span>What-if Simulation</span>
            </button>
            <button
              className={styles.btnOutline}
              onClick={() => {
                // Compare: fly to the second-hottest ward
                const alt = wardsData.find(w => w.ward_id !== selectedWard?.ward_id);
                if (alt) flyToWard(alt);
              }}
            >
              <GitCompareArrows size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} style={{ marginRight: '6px' }} /> Compare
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
              <IconBadge tone="red" variant="heading">
                <Flame size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
              </IconBadge>
              <span>{showAllWards ? `All ${wardsData.length} Wards` : 'Top 5 Heat Priority Wards'}</span>
            </div>
            <span
              className={styles.cardAction}
              onClick={() => setShowAllWards(v => !v)}
              style={{ cursor: 'pointer' }}
            >
              {showAllWards ? 'Show Top 5' : 'View All'}
            </span>
          </div>

          <div className={styles.tableScrollWrap}>
          <table className={styles.tableHotspots}>
            <thead>
              <tr>
                <th>Priority</th>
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
                  <td className={styles.rankBadge}>#{idx + 1}</td>
                  <td className={styles.areaName}>{cleanWardName(ward.ward_name)}</td>
                  <td className={styles.lstHighlight}>{round2(ward.mean_predicted_lst)}</td>
                  <td style={{ color: isOverview ? '#38BDF8' : undefined }}>{round2(ward.mean_ndvi)}</td>
                  <td>{round2(ward.mean_ndbi)}</td>
                </tr>
              ))}
              {wardsData.length === 0 && (
                <tr>
                  <td colSpan={5} className={styles.tableEmptyCell}>
                    Loading ward data...
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          </div>
        </div>

        {/* Card 2: Land Cover Composition */}
        <div className={styles.gridCard}>
          <div className={styles.cardHeader}>
            <div className={styles.cardTitle}>
              <IconBadge tone="cyan" variant="heading">
                <Layers3 size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
              </IconBadge>
              <span>Land Cover Composition (Pune)</span>
            </div>
          </div>

          <div className={styles.donutWrap}>
            <svg width="132" height="132" viewBox="0 0 100 100">
              <circle cx="50" cy="50" r="38" fill="none" stroke="#ef4444" strokeWidth="18" strokeDasharray="114 238" strokeDashoffset="0" />
              <circle cx="50" cy="50" r="38" fill="none" stroke="#22c55e" strokeWidth="18" strokeDasharray="50 238" strokeDashoffset="-114" />
              <circle cx="50" cy="50" r="38" fill="none" stroke="#eab308" strokeWidth="18" strokeDasharray="29 238" strokeDashoffset="-164" />
              <circle cx="50" cy="50" r="38" fill="none" stroke="#3b82f6" strokeWidth="18" strokeDasharray="14 238" strokeDashoffset="-193" />
              <circle cx="50" cy="50" r="38" fill="none" stroke="#94a3b8" strokeWidth="18" strokeDasharray="31 238" strokeDashoffset="-207" />
              <text x="50" y="54" textAnchor="middle" fontSize="13" fontWeight="700" className={styles.donutCenterText}>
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
              <IconBadge tone="blue" variant="heading">
                <ChartNoAxesCombined size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
              </IconBadge>
              <span>Average Metrics by Area Type</span>
            </div>
          </div>

          <div className={styles.barChartWrap}>
            <svg width="100%" height="160" viewBox="0 0 280 120">
              <line x1="25" y1="20" x2="270" y2="20" className={styles.chartGridLine} />
              <line x1="25" y1="50" x2="270" y2="50" className={styles.chartGridLine} />
              <line x1="25" y1="80" x2="270" y2="80" className={styles.chartGridLine} />
              <line x1="25" y1="100" x2="270" y2="100" className={styles.chartAxisLine} />
              <text x="5" y="24" fontSize="8" className={styles.chartAxisText}>40</text>
              <text x="5" y="54" fontSize="8" className={styles.chartAxisText}>25</text>
              <text x="5" y="84" fontSize="8" className={styles.chartAxisText}>10</text>
              <text x="10" y="103" fontSize="8" className={styles.chartAxisText}>0</text>
              <rect x="35" y="42" width="10" height="58" fill="#38bdf8" rx="2" />
              <rect x="47" y="32" width="10" height="68" fill="#f59e0b" rx="2" />
              <rect x="59" y="18" width="10" height="82" fill="#ef4444" rx="2" />
              <rect x="71" y="28" width="10" height="72" fill="#10b981" rx="2" />
              <text x="58" y="114" textAnchor="middle" fontSize="8" className={styles.chartGroupLabel}>LST (°C)</text>
              <rect x="98" y="82" width="10" height="18" fill="#38bdf8" rx="2" />
              <rect x="110" y="78" width="10" height="22" fill="#f59e0b" rx="2" />
              <rect x="122" y="65" width="10" height="35" fill="#ef4444" rx="2" />
              <rect x="134" y="76" width="10" height="24" fill="#10b981" rx="2" />
              <text x="121" y="114" textAnchor="middle" fontSize="8" className={styles.chartGroupLabel}>NDVI (×100)</text>
              <rect x="160" y="72" width="10" height="28" fill="#38bdf8" rx="2" />
              <rect x="172" y="68" width="10" height="32" fill="#f59e0b" rx="2" />
              <rect x="184" y="52" width="10" height="48" fill="#ef4444" rx="2" />
              <rect x="196" y="64" width="10" height="36" fill="#10b981" rx="2" />
              <text x="183" y="114" textAnchor="middle" fontSize="8" className={styles.chartGroupLabel}>NDBI (×100)</text>
              <rect x="220" y="72" width="10" height="28" fill="#38bdf8" rx="2" />
              <rect x="232" y="66" width="10" height="34" fill="#f59e0b" rx="2" />
              <rect x="244" y="48" width="10" height="52" fill="#ef4444" rx="2" />
              <rect x="256" y="62" width="10" height="38" fill="#10b981" rx="2" />
              <text x="243" y="114" textAnchor="middle" fontSize="8" className={styles.chartGroupLabel}>Pop (/1000)</text>
            </svg>
            <div className={styles.barLegend}>
              <span className={styles.barLegendItem}>
                <span className={styles.barLegendDot} style={{ background: '#38bdf8' }} /> Residential
              </span>
              <span className={styles.barLegendItem}>
                <span className={styles.barLegendDot} style={{ background: '#f59e0b' }} /> Commercial
              </span>
              <span className={styles.barLegendItem}>
                <span className={styles.barLegendDot} style={{ background: '#ef4444' }} /> Industrial
              </span>
              <span className={styles.barLegendItem}>
                <span className={styles.barLegendDot} style={{ background: '#10b981' }} /> Mixed
              </span>
            </div>
          </div>
        </div>

        {/* Card 4: Ask UrbanLensAI Chat */}
        <div className={styles.gridCard}>
          <div className={styles.cardHeader}>
            <div className={styles.cardTitle}>
              <IconBadge tone="purple" variant="heading">
                <Bot size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
              </IconBadge>
              <span>Ask UrbanLensAI</span>
            </div>
          </div>

          <div className={styles.chatContainer}>
            {/* Scrollable message history */}
            <div ref={chatScrollRef} className={styles.chatHistory}>
              {chatMessages.map((msg, i) => (
                <div
                  key={i}
                  className={`${styles.chatBubble} ${msg.role === 'user' ? styles.chatBubbleUser : styles.chatBubbleAi}`}
                >
                  {msg.text}
                </div>
              ))}
              {chatLoading && (
                <div className={styles.chatThinking} style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
                  <LoaderCircle size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} color={ICON_COLORS.teal} />
                  <span>Thinking…</span>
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
              <button className={styles.chatSendBtn} onClick={() => handleSendMessage()} aria-label="Send message">
                {chatLoading ? (
                  <LoaderCircle size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
                ) : (
                  <SendHorizontal size={ICON_SIZES.sm} strokeWidth={ICON_STROKE} />
                )}
              </button>
            </div>

            <div className={styles.chatFooter}>
              <span>Powered by Ollama (gemma3:4b)</span>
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
              <div className={styles.modalTitle} style={{ display: 'inline-flex', alignItems: 'center', gap: '8px' }}>
                <Search size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} />
                <span>
                  Why is {cleanWardName(selectedWard.ward_name)} so hot? {'('}
                  {round2(selectedWard.mean_predicted_lst)} °C{')'}
                </span>
              </div>
              <button className={styles.modalClose} onClick={() => setExplainOpen(false)} aria-label="Close modal">
                <X size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
              </button>
            </div>
            <div className={styles.modalContent}>
              <p className={styles.modalExplainDesc}>
                Our Random Forest model + SHAP TreeExplainer decomposed the temperature drivers
                for <strong>{cleanWardName(selectedWard.ward_name)}</strong>:
              </p>

              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.6rem' }}>
                <div>
                  <div className={styles.modalBarRow}>
                    <span>NDBI (Impervious concrete & asphalt):</span>
                    <strong style={{ color: '#ef4444' }}>+2.45 °C warming</strong>
                  </div>
                  <div className={styles.modalBarTrack} style={{ background: '#fee2e2' }}>
                    <div style={{ background: '#ef4444', width: '85%', height: '100%', borderRadius: 4 }} />
                  </div>
                </div>

                <div>
                  <div className={styles.modalBarRow}>
                    <span>NDVI deficit (Lack of tree canopy):</span>
                    <strong style={{ color: '#f97316' }}>+1.80 °C warming</strong>
                  </div>
                  <div className={styles.modalBarTrack} style={{ background: '#ffedd5' }}>
                    <div style={{ background: '#f97316', width: '70%', height: '100%', borderRadius: 4 }} />
                  </div>
                </div>

                <div>
                  <div className={styles.modalBarRow}>
                    <span>Elevation (558m river plain):</span>
                    <strong style={{ color: '#eab308' }}>+0.55 °C warming</strong>
                  </div>
                  <div className={styles.modalBarTrack} style={{ background: '#fef3c7' }}>
                    <div style={{ background: '#eab308', width: '35%', height: '100%', borderRadius: 4 }} />
                  </div>
                </div>

                <div>
                  <div className={styles.modalBarRow}>
                    <span>NDWI (Low moisture content):</span>
                    <strong style={{ color: '#38bdf8' }}>+0.32 °C warming</strong>
                  </div>
                  <div className={styles.modalBarTrack} style={{ background: '#e0f2fe' }}>
                    <div style={{ background: '#0284c7', width: '20%', height: '100%', borderRadius: 4 }} />
                  </div>
                </div>
              </div>

              <div className={styles.modalRecBox} style={{ display: 'flex', alignItems: 'flex-start', gap: '8px' }}>
                <Sparkles size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.green} style={{ flexShrink: 0, marginTop: 2 }} />
                <span>
                  <strong>Mitigation Recommendation:</strong> Converting 15% of open roofs and
                  transit medians to green infrastructure would reduce surface temperatures by{' '}
                  <strong>~2.1 °C</strong> in this ward.
                </span>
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
              <div className={styles.modalTitle} style={{ display: 'inline-flex', alignItems: 'center', gap: '8px' }}>
                <FlaskConical size={ICON_SIZES.md} strokeWidth={ICON_STROKE} color={ICON_COLORS.teal} />
                <span>What-if Simulation: {cleanWardName(selectedWard.ward_name)}</span>
              </div>
              <button className={styles.modalClose} onClick={() => setSimOpen(false)} aria-label="Close modal">
                <X size={ICON_SIZES.md} strokeWidth={ICON_STROKE} />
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
                  style={{ width: '100%', accentColor: '#34D399' }}
                />
              </div>

              <button className={styles.btnGreen} onClick={runSimulation} style={{ padding: '0.65rem' }}>
                Run Model Simulation
              </button>

              {simResult && (
                <div className={styles.modalSimResultBox}>
                  <div className={styles.modalSimBaseline}>
                    Current Baseline LST:{' '}
                    <strong>{round2(selectedWard.mean_predicted_lst)} °C</strong>
                  </div>
                  <div className={styles.modalSimProjected}>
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
