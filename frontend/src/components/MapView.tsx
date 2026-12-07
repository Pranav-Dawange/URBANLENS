/**
 * src/components/MapView.tsx
 * ==========================
 * Interactive Leaflet map for UrbanLensAI — satellite basemap edition.
 *
 * Layout
 * ------
 *   ┌─────────────────────────────────────────────┬──────────┐
 *   │              Leaflet Map                    │ Info     │
 *   │  [satellite tiles]                          │ Panel    │
 *   │  [ward boundary outlines — always visible]  │ (right)  │
 *   │  [LST point layer — optional toggle]        │          │
 *   │                               [Legend]      │          │
 *   └─────────────────────────────────────────────┴──────────┘
 *
 * Features
 * --------
 * - ESRI World Imagery satellite tile layer (free, no API key)
 * - PMC ward boundary GeoJSON overlay (15 real wards, always shown)
 * - Ward hover → right-side info panel (LST, NDVI, NDBI, population, score)
 * - Optional LST point layer (inferno colour scale), toggled by button
 * - Gradient-bar legend (clean card design)
 * - Loading spinner / error state
 *
 * Notes
 * -----
 * leaflet/dist/leaflet.css MUST be imported in src/index.css.
 * GeoJSON data is fetched from GET /wards/geojson (backend enriches it with stats).
 */

import { useEffect, useCallback, useRef, useState } from 'react';
import {
  MapContainer,
  TileLayer,
  CircleMarker,
  GeoJSON,
  useMapEvents,
} from 'react-leaflet';
import type { LatLng, Layer, LeafletMouseEvent } from 'leaflet';
import { MapPinned } from 'lucide-react';
import { ICON_SIZES, ICON_STROKE, ICON_COLORS } from './IconSystem';
import { useApi } from '../hooks/useApi';
import { getMapData, getWardsGeoJson } from '../api/api';
import type { MapPoint, WardProperties } from '../api/api';
import styles from './MapView.module.css';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------
const PUNE_CENTRE: [number, number] = [18.5204, 73.8567];
const DEFAULT_ZOOM = 11;

// ESRI World Imagery — free satellite tile layer, no API key required
const ESRI_SATELLITE_URL =
  'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';
const ESRI_ATTRIBUTION =
  'Tiles &copy; Esri &mdash; Source: Esri, i-cubed, USDA, USGS, AEX, GeoEye, Getmapping, Aerogrid, IGN, IGP, UPR-EGP, and the GIS User Community';

// ---------------------------------------------------------------------------
// Inferno colour scale — matches the static matplotlib maps
// ---------------------------------------------------------------------------
const INFERNO_STOPS: Array<{ t: number; r: number; g: number; b: number }> = [
  { t: 0.000, r:   0, g:   0, b:   4 },
  { t: 0.143, r:  40, g:  11, b:  84 },
  { t: 0.286, r: 101, g:  21, b: 110 },
  { t: 0.429, r: 159, g:  42, b:  99 },
  { t: 0.571, r: 212, g:  72, b:  66 },
  { t: 0.714, r: 245, g: 125, b:  21 },
  { t: 0.857, r: 252, g: 193, b:  80 },
  { t: 1.000, r: 252, g: 255, b: 164 },
];

function infernoColor(t: number): string {
  const clamped = Math.max(0, Math.min(1, t));
  let lo = INFERNO_STOPS[0];
  let hi = INFERNO_STOPS[INFERNO_STOPS.length - 1];
  for (let i = 0; i < INFERNO_STOPS.length - 1; i++) {
    if (clamped >= INFERNO_STOPS[i].t && clamped <= INFERNO_STOPS[i + 1].t) {
      lo = INFERNO_STOPS[i];
      hi = INFERNO_STOPS[i + 1];
      break;
    }
  }
  const span = hi.t - lo.t;
  const f    = span < 1e-9 ? 0 : (clamped - lo.t) / span;
  return `rgb(${Math.round(lo.r + f * (hi.r - lo.r))},${Math.round(lo.g + f * (hi.g - lo.g))},${Math.round(lo.b + f * (hi.b - lo.b))})`;
}

// ---------------------------------------------------------------------------
// Gradient legend — a clean card with a continuous gradient bar
// ---------------------------------------------------------------------------
interface LegendProps {
  lstMin: number;
  lstMax: number;
  lstMean: number;
  count: number;
  showPoints: boolean;
}

function LegendOverlay({ lstMin, lstMax, lstMean, count, showPoints }: LegendProps) {
  // Build CSS gradient stops from inferno scale
  const stops = INFERNO_STOPS.map(
    (s) => `rgb(${s.r},${s.g},${s.b}) ${(s.t * 100).toFixed(0)}%`
  ).join(', ');
  const gradient = `linear-gradient(to top, ${stops})`;

  const ticks = [lstMin, (lstMin + lstMax) / 2, lstMax];

  return (
    <div className={styles.legend}>
      <div className={styles.legendHeader}>
        <span className={styles.legendTitle}>LST (°C)</span>
        {!showPoints && (
          <span className={styles.legendHidden}>points hidden</span>
        )}
      </div>
      <div className={styles.legendBody}>
        <div className={styles.legendGradientBar} style={{ background: gradient }} />
        <div className={styles.legendTicks}>
          {ticks.slice().reverse().map((v, i) => (
            <span key={i} className={styles.legendTick}>{v.toFixed(1)}</span>
          ))}
        </div>
      </div>
      <div className={styles.legendFooter}>
        <span>Mean: {lstMean.toFixed(1)}°</span>
        <span>{count.toLocaleString()} pts</span>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Right-side info panel — shows ward stats on hover, click details on point
// ---------------------------------------------------------------------------
interface WardInfo {
  name: string;
  lst: number | null;
  ndvi: number | null;
  ndbi: number | null;
  population: number | null;
  priority: number | null;
  pixelCount: number | null;
}

function InfoPanel({ ward }: { ward: WardInfo | null }) {
  if (!ward) {
    return (
      <div className={styles.infoPanel}>
        <div className={styles.infoPanelEmpty}>
          <span className={styles.infoPanelEmptyIcon}>
            <MapPinned size={ICON_SIZES.empty} strokeWidth={ICON_STROKE} color={ICON_COLORS.cyan} />
          </span>
          <p>Hover over a ward boundary to see its heat profile</p>
        </div>
      </div>
    );
  }

  const priorityPct = ward.priority !== null ? Math.round(ward.priority * 100) : null;
  const priorityColor =
    ward.priority === null ? '#5a8fa8' :
    ward.priority >= 0.7 ? '#ff4d4d' :
    ward.priority >= 0.4 ? '#f4a74a' : '#4caf81';

  const stat = (label: string, value: string | null, unit = '') => (
    <div className={styles.infoStat}>
      <span className={styles.infoStatLabel}>{label}</span>
      <span className={styles.infoStatValue}>
        {value !== null ? `${value}${unit}` : '—'}
      </span>
    </div>
  );

  return (
    <div className={styles.infoPanel}>
      <div className={styles.infoPanelHeader}>
        <h2 className={styles.infoPanelTitle}>{ward.name}</h2>
        <span className={styles.infoPanelBadge}>Ward</span>
      </div>

      {priorityPct !== null && (
        <div className={styles.priorityBar}>
          <div className={styles.priorityBarLabel}>
            <span>Heat Vulnerability</span>
            <span style={{ color: priorityColor }}>{priorityPct}%</span>
          </div>
          <div className={styles.priorityBarTrack}>
            <div
              className={styles.priorityBarFill}
              style={{ width: `${priorityPct}%`, background: priorityColor }}
            />
          </div>
        </div>
      )}

      <div className={styles.infoStats}>
        {stat('LST (predicted)', ward.lst !== null ? ward.lst.toFixed(1) : null, '°C')}
        {stat('NDVI (vegetation)', ward.ndvi !== null ? ward.ndvi.toFixed(3) : null)}
        {stat('NDBI (built-up)', ward.ndbi !== null ? ward.ndbi.toFixed(3) : null)}
        {stat('Population density', ward.population !== null ? ward.population.toFixed(0) : null, '/km²')}
        {stat('Pixels sampled', ward.pixelCount !== null ? ward.pixelCount.toLocaleString() : null)}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Ward GeoJSON layer with hover interaction
// ---------------------------------------------------------------------------
interface WardLayerProps {
  geojsonData: GeoJSON.FeatureCollection<GeoJSON.Geometry, WardProperties>;
  onHover: (ward: WardInfo | null) => void;
}

function WardLayer({ geojsonData, onHover }: WardLayerProps) {
  const defaultStyle = {
    color: '#60d0ff',
    weight: 1.5,
    fillOpacity: 0.07,
    fillColor: '#60d0ff',
  };
  const hoverStyle = {
    color: '#ffffff',
    weight: 2.5,
    fillOpacity: 0.18,
    fillColor: '#60d0ff',
  };

  const onEachFeature = useCallback(
    (feature: GeoJSON.Feature<GeoJSON.Geometry, WardProperties>, layer: Layer) => {
      const props = feature.properties as WardProperties;

      layer.on({
        mouseover(e: LeafletMouseEvent) {
          (e.target as unknown as { setStyle: (s: object) => void }).setStyle(hoverStyle);
          onHover({
            name: props.name || 'Unknown Ward',
            lst: props.mean_predicted_lst,
            ndvi: props.mean_ndvi,
            ndbi: props.mean_ndbi,
            population: props.mean_population,
            priority: props.priority_score,
            pixelCount: props.pixel_count,
          });
        },
        mouseout(e: LeafletMouseEvent) {
          (e.target as unknown as { setStyle: (s: object) => void }).setStyle(defaultStyle);
          onHover(null);
        },
        click(e: LeafletMouseEvent) {
          (e.target as unknown as { setStyle: (s: object) => void }).setStyle(hoverStyle);
          onHover({
            name: props.name || 'Unknown Ward',
            lst: props.mean_predicted_lst,
            ndvi: props.mean_ndvi,
            ndbi: props.mean_ndbi,
            population: props.mean_population,
            priority: props.priority_score,
            pixelCount: props.pixel_count,
          });
        },
      });
    },
    [onHover] // eslint-disable-line react-hooks/exhaustive-deps
  );

  return (
    <GeoJSON
      key="ward-boundaries"
      data={geojsonData}
      style={defaultStyle}
      onEachFeature={onEachFeature}
    />
  );
}

// ---------------------------------------------------------------------------
// Map click logger (kept for future detail panel integration)
// ---------------------------------------------------------------------------
function ClickLogger() {
  useMapEvents({
    click(e: { latlng: LatLng }) {
      const { lat, lng } = e.latlng;
      console.log(
        `[MapView] Map clicked → lat=${lat.toFixed(6)}, lon=${lng.toFixed(6)}`,
      );
    },
  });
  return null;
}

// ---------------------------------------------------------------------------
// Main MapView component
// ---------------------------------------------------------------------------
export default function MapView() {
  // Data fetching
  const fetchMapData   = useCallback(() => getMapData(11_000), []);
  const fetchWardGeoJson = useCallback(() => getWardsGeoJson(), []);

  const { data: mapData, loading: mapLoading, error: mapError, execute: execMap } = useApi(fetchMapData);
  const { data: wardGeoJson, loading: wardLoading, execute: execWards } = useApi(fetchWardGeoJson);

  // UI state
  const [showPoints, setShowPoints]   = useState(true);
  const [hoveredWard, setHoveredWard] = useState<WardInfo | null>(null);

  const fetchedRef = useRef(false);
  useEffect(() => {
    if (!fetchedRef.current) {
      fetchedRef.current = true;
      execMap();
      execWards();
    }
  }, [execMap, execWards]);

  const loading = mapLoading && !mapData;

  // Loading state
  if (loading && !wardGeoJson) {
    return (
      <div className={styles.statusWrap}>
        <div className={styles.spinner} aria-label="Loading map data" />
        <p className={styles.statusText}>
          Loading satellite map &amp; LST data…
          <br />
          <span className={styles.statusSub}>~11,000 points · first load may take 5-10 s</span>
        </p>
      </div>
    );
  }

  // Error state (map data critical, ward GeoJSON gracefully degrades)
  if (mapError && !mapData) {
    return (
      <div className={styles.errorBanner} role="alert">
        <span className={styles.errorIcon}>&#9888;</span>
        <div>
          <strong>Failed to load map data</strong>
          <p className={styles.errorDetail}>{mapError}</p>
          <button className={styles.retryBtn} onClick={() => execMap()}>
            Retry
          </button>
        </div>
      </div>
    );
  }

  // Determine LST range for colour mapping
  const points  = (mapData?.points as MapPoint[]) ?? [];
  const lstMin  = mapData?.lst_min  ?? 20;
  const lstMax  = mapData?.lst_max  ?? 45;
  const lstMean = mapData?.lst_mean ?? 32;
  const lstRange = lstMax - lstMin || 1;
  const count   = mapData?.count ?? 0;

  return (
    <div className={styles.mapWrap}>
      {/* ── Leaflet Map ─────────────────────────────────────────────────── */}
      <div className={styles.mapContainer}>
        <MapContainer
          center={PUNE_CENTRE}
          zoom={DEFAULT_ZOOM}
          className={styles.leafletMap}
          preferCanvas={true}
        >
          {/* Satellite base layer */}
          <TileLayer
            attribution={ESRI_ATTRIBUTION}
            url={ESRI_SATELLITE_URL}
            maxZoom={19}
          />

          {/* Ward boundary outlines — always rendered */}
          {wardGeoJson && (
            <WardLayer
              geojsonData={wardGeoJson}
              onHover={setHoveredWard}
            />
          )}

          {/* LST point layer — toggleable */}
          {showPoints && points.map((pt) => {
            const t     = (pt.lst - lstMin) / lstRange;
            const color = infernoColor(t);
            return (
              <CircleMarker
                key={pt.location_id}
                center={[pt.lat, pt.lon]}
                radius={2.5}
                pathOptions={{
                  color:       color,
                  fillColor:   color,
                  fillOpacity: 0.80,
                  weight:      0,
                }}
              />
            );
          })}

          <ClickLogger />
        </MapContainer>

        {/* Toggle button */}
        <button
          id="lst-points-toggle"
          className={`${styles.toggleBtn} ${showPoints ? styles.toggleBtnActive : ''}`}
          onClick={() => setShowPoints((v) => !v)}
          title={showPoints ? 'Hide LST points' : 'Show LST points'}
        >
          <span className={styles.toggleBtnIcon}>⬤</span>
          <span>LST Points {showPoints ? 'ON' : 'OFF'}</span>
        </button>

        {/* Loading shimmer while ward outlines load */}
        {wardLoading && (
          <div className={styles.wardLoadingBadge}>Loading ward data…</div>
        )}

        {/* Legend — bottom left */}
        {mapData && (
          <LegendOverlay
            lstMin={lstMin}
            lstMax={lstMax}
            lstMean={lstMean}
            count={count}
            showPoints={showPoints}
          />
        )}
      </div>

      {/* ── Right info panel ────────────────────────────────────────────── */}
      <InfoPanel ward={hoveredWard} />
    </div>
  );
}
