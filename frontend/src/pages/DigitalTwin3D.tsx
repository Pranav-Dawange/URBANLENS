/**
 * src/pages/DigitalTwin3D.tsx
 * ============================
 * CesiumJS-powered 3D Digital Twin viewer for Pune's building stock.
 *
 * Architecture
 * ------------
 * - Vanilla CesiumJS (v1.145) initialised inside a useEffect on a div ref.
 *   No resium — avoids React 19 compatibility issues and keeps Cesium lifecycle
 *   fully under our control.
 * - Buildings rendered as extruded polygons via Cesium Entity API.
 *   Height = 4 + ((lst - 29) / (48 - 29)) * 36 metres  (LST visual encoding).
 *   Color  = inferno scale, matching the 2D MapView identically.
 * - Click on a building → right-side info panel with building stats.
 * - Always-visible disclaimer banner explaining the height encoding.
 * - Legend overlay (gradient bar) bottom-left of the globe.
 *
 * Token: VITE_CESIUM_ION_TOKEN must be set in frontend/.env
 */

import { useEffect, useRef, useState } from 'react';
import {
  Ion,
  Viewer,
  Terrain,
  Cartesian3,
  Math as CesiumMath,
  Color,
  PolygonHierarchy,
  ScreenSpaceEventHandler,
  ScreenSpaceEventType,
  defined,
  HeightReference,
} from 'cesium';
import 'cesium/Build/CesiumUnminified/Widgets/widgets.css';

import { getBuildings3D } from '../api/api';
import type { BuildingProperties } from '../api/api';
import styles from './DigitalTwin3D.module.css';

// ─── LST constants ─────────────────────────────────────────────────────────────
const LST_MIN = 29;
const LST_MAX = 48;

function lstToHeight(lst: number): number {
  const t = Math.max(0, Math.min(1, (lst - LST_MIN) / (LST_MAX - LST_MIN)));
  return 4 + t * 36;
}

// ─── Inferno colour scale — identical to MapView.tsx ─────────────────────────
const INFERNO_STOPS = [
  { t: 0.000, r:   0, g:   0, b:   4 },
  { t: 0.143, r:  40, g:  11, b:  84 },
  { t: 0.286, r: 101, g:  21, b: 110 },
  { t: 0.429, r: 159, g:  42, b:  99 },
  { t: 0.571, r: 212, g:  72, b:  66 },
  { t: 0.714, r: 245, g: 125, b:  21 },
  { t: 0.857, r: 252, g: 193, b:  80 },
  { t: 1.000, r: 252, g: 255, b: 164 },
];

function infernoRgb01(t: number): [number, number, number] {
  const c = Math.max(0, Math.min(1, t));
  let lo = INFERNO_STOPS[0];
  let hi = INFERNO_STOPS[INFERNO_STOPS.length - 1];
  for (let i = 0; i < INFERNO_STOPS.length - 1; i++) {
    if (c >= INFERNO_STOPS[i].t && c <= INFERNO_STOPS[i + 1].t) {
      lo = INFERNO_STOPS[i]; hi = INFERNO_STOPS[i + 1]; break;
    }
  }
  const span = hi.t - lo.t;
  const f    = span < 1e-9 ? 0 : (c - lo.t) / span;
  return [
    (lo.r + f * (hi.r - lo.r)) / 255,
    (lo.g + f * (hi.g - lo.g)) / 255,
    (lo.b + f * (hi.b - lo.b)) / 255,
  ];
}

function lstToCesiumColor(lst: number, alpha = 0.88): Color {
  const t = Math.max(0, Math.min(1, (lst - LST_MIN) / (LST_MAX - LST_MIN)));
  const [r, g, b] = infernoRgb01(t);
  return new Color(r, g, b, alpha);
}

function lstToCssRgb(lst: number): string {
  const t = Math.max(0, Math.min(1, (lst - LST_MIN) / (LST_MAX - LST_MIN)));
  const [r, g, b] = infernoRgb01(t);
  return `rgb(${Math.round(r*255)},${Math.round(g*255)},${Math.round(b*255)})`;
}

// ─── Landcover labels ──────────────────────────────────────────────────────────
const LC: Record<number, string> = {
  10:'Tree cover', 20:'Shrubland', 30:'Grassland', 40:'Cropland',
  50:'Built-up', 60:'Bare/sparse', 70:'Snow/ice', 80:'Water',
  90:'Wetland', 95:'Mangrove', 100:'Moss/lichen',
};

// ─── Building info panel ──────────────────────────────────────────────────────
function BuildingPanel({
  props,
  onClose,
}: {
  props: BuildingProperties | null;
  onClose: () => void;
}) {
  if (!props) {
    return (
      <div className={styles.infoPanel}>
        <div className={styles.infoPanelEmpty}>
          <span className={styles.infoPanelEmptyIcon}>🏙️</span>
          <p>Click a building to inspect its urban heat profile</p>
        </div>
      </div>
    );
  }

  const lst       = props.predicted_lst ?? 35;
  const lstColor  = lstToCssRgb(lst);
  const height    = lstToHeight(lst);
  const pct       = Math.round(((lst - LST_MIN) / (LST_MAX - LST_MIN)) * 100);
  const lcLabel   = props.landcover != null ? (LC[props.landcover] ?? `Class ${props.landcover}`) : '—';

  const row = (label: string, val: string) => (
    <div className={styles.infoStat} key={label}>
      <span className={styles.infoStatLabel}>{label}</span>
      <span className={styles.infoStatValue}>{val}</span>
    </div>
  );

  return (
    <div className={styles.infoPanel}>
      {/* sticky header */}
      <div className={styles.infoPanelHeader}>
        <div>
          <h2 className={styles.infoPanelTitle}>
            {props.name || props.building || 'Building'}
          </h2>
          <span className={styles.infoPanelSubtitle}>OSM {props.osm_id}</span>
        </div>
        <div style={{ display:'flex', flexDirection:'column', alignItems:'flex-end', gap:4 }}>
          <span className={styles.infoPanelBadge}>{props.building ?? 'building'}</span>
          <button className={styles.closeBtn} onClick={onClose}>×</button>
        </div>
      </div>

      {/* LST highlight */}
      <div className={styles.lstHighlight} style={{ borderColor: lstColor }}>
        <div className={styles.lstHighlightLabel}>Predicted Surface Temp</div>
        <div className={styles.lstHighlightValue} style={{ color: lstColor }}>
          {lst.toFixed(1)}°C
        </div>
        <div className={styles.lstHighlightSub}>
          Visual height: {height.toFixed(0)} m (LST encoding only)
        </div>
        <div className={styles.lstBar}>
          <div
            className={styles.lstBarFill}
            style={{
              background: `linear-gradient(to right, #000004, #6b0f6e, #cf3759, #f4a74a, #fcffa4)`,
              width: '100%',
            }}
          />
          <div className={styles.lstBarMarker} style={{ left: `${pct}%`, background: lstColor }} />
        </div>
        <div className={styles.lstBarLabels}>
          <span>{LST_MIN}°C</span><span>{LST_MAX}°C</span>
        </div>
      </div>

      {/* Stats */}
      <div className={styles.infoStats}>
        {row('NDVI (vegetation)',    props.ndvi  != null ? props.ndvi.toFixed(3)  : '—')}
        {row('NDBI (built-up)',      props.ndbi  != null ? props.ndbi.toFixed(3)  : '—')}
        {row('Population density',  props.population != null ? `${props.population.toFixed(0)} /km²` : '—')}
        {row('Land cover',          lcLabel)}
        {row('Dist. to grid point', props.dist_to_grid_m != null ? `${props.dist_to_grid_m.toFixed(0)} m` : '—')}
      </div>
    </div>
  );
}

// ─── Legend ────────────────────────────────────────────────────────────────────
function Legend3D() {
  const stops = INFERNO_STOPS.map(s => `rgb(${s.r},${s.g},${s.b}) ${(s.t*100).toFixed(0)}%`).join(', ');
  return (
    <div className={styles.legend}>
      <div className={styles.legendTitle}>LST → Height</div>
      <div className={styles.legendBody}>
        <div className={styles.legendGradientBar} style={{ background: `linear-gradient(to top, ${stops})` }} />
        <div className={styles.legendTicks}>
          <span className={styles.legendTick}>{LST_MAX}°C / 40 m</span>
          <span className={styles.legendTick}>{Math.round((LST_MIN+LST_MAX)/2)}°C / 22 m</span>
          <span className={styles.legendTick}>{LST_MIN}°C / 4 m</span>
        </div>
      </div>
      <div className={styles.legendFooter}>Hotter = Taller + Redder</div>
    </div>
  );
}

// ─── Main component ────────────────────────────────────────────────────────────
type LoadStage = 'connecting' | 'parsing' | 'rendering' | 'done';

export default function DigitalTwin3D() {
  const containerRef   = useRef<HTMLDivElement>(null);
  const viewerRef      = useRef<Viewer | null>(null);
  // Map entityId → BuildingProperties for click lookup
  const entityMapRef   = useRef<Map<string, BuildingProperties>>(new Map());

  const [stage, setStage]         = useState<LoadStage>('connecting');
  const [rendered, setRendered]   = useState(0);
  const [total, setTotal]         = useState(0);
  const [loading, setLoading]     = useState(true);
  const [error, setError]         = useState<string | null>(null);
  const [selected, setSelected]   = useState<BuildingProperties | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;
    let cancelled = false;

    // ── Ion token ─────────────────────────────────────────────────────────────
    const token = import.meta.env.VITE_CESIUM_ION_TOKEN as string | undefined;
    if (token) Ion.defaultAccessToken = token;

    // ── Viewer ────────────────────────────────────────────────────────────────
    const viewer = new Viewer(containerRef.current, {
      terrain:              Terrain.fromWorldTerrain(),
      baseLayerPicker:      false,
      navigationHelpButton: false,
      geocoder:             false,
      homeButton:           false,
      sceneModePicker:      false,
      animation:            false,
      timeline:             false,
      fullscreenButton:     false,
      infoBox:              false,   // use our own panel
      selectionIndicator:   false,
      shadows:              false,   // perf
      shouldAnimate:        false,
    });
    viewerRef.current = viewer;

    // Nicer atmosphere
    viewer.scene.skyAtmosphere.show = true;
    viewer.scene.globe.enableLighting = false;

    // ── Initial camera: over Pune at 40° tilt ──────────────────────────────
    viewer.camera.setView({
      destination: Cartesian3.fromDegrees(73.8567, 18.46, 14000),
      orientation: {
        heading: CesiumMath.toRadians(5),
        pitch:   CesiumMath.toRadians(-38),
        roll:    0,
      },
    });

    // ── Click handler ──────────────────────────────────────────────────────
    const handler = new ScreenSpaceEventHandler(viewer.scene.canvas);
    handler.setInputAction((event: { position: Cartesian3 }) => {
      const picked = viewer.scene.pick(event.position as unknown as Cartesian3);
      if (defined(picked) && picked.id && (picked.id as { id?: string }).id) {
        const entityId = (picked.id as { id: string }).id;
        const props = entityMapRef.current.get(entityId);
        if (props) { setSelected(props); return; }
      }
      setSelected(null);
    }, ScreenSpaceEventType.LEFT_CLICK);

    // ── Fetch + render buildings ───────────────────────────────────────────
    async function load() {
      try {
        setStage('connecting');
        const data = await getBuildings3D(30_000);
        if (cancelled) return;

        const features = data.features;
        setTotal(features.length);
        setStage('parsing');

        // Batch rendering in 500-feature slices to keep UI responsive
        setStage('rendering');
        const BATCH = 500;
        let count = 0;

        for (let i = 0; i < features.length; i += BATCH) {
          if (cancelled) return;
          const slice = features.slice(i, i + BATCH);

          for (const feat of slice) {
            const props = feat.properties;
            const geom  = feat.geometry;

            let outerRing: number[][] | null = null;
            if (geom.type === 'Polygon') {
              outerRing = (geom.coordinates as number[][][])[0];
            } else if (geom.type === 'MultiPolygon') {
              outerRing = (geom.coordinates as number[][][][])[0][0];
            }
            if (!outerRing || outerRing.length < 3) continue;

            const lst    = props.predicted_lst ?? 35;
            const height = lstToHeight(lst);
            const color  = lstToCesiumColor(lst);
            const id     = `b-${props.osm_id}-${i}`;

            entityMapRef.current.set(id, props);

            viewer.entities.add({
              id,
              polygon: {
                hierarchy:               new PolygonHierarchy(
                  Cartesian3.fromDegreesArray(outerRing.flatMap(([lon, lat]) => [lon, lat]))
                ),
                extrudedHeight:          height,
                height:                  0,
                material:                color,
                outline:                 false,
                heightReference:         HeightReference.CLAMP_TO_GROUND,
                extrudedHeightReference: HeightReference.RELATIVE_TO_GROUND,
              },
            });
            count++;
          }

          setRendered(count);
          // Yield to browser between batches
          await new Promise<void>(r => setTimeout(r, 0));
        }

        if (!cancelled) { setStage('done'); setLoading(false); }
      } catch (e: unknown) {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : String(e));
          setLoading(false);
        }
      }
    }

    load();

    return () => {
      cancelled = true;
      handler.destroy();
      if (!viewer.isDestroyed()) viewer.destroy();
    };
  }, []); // mount-once

  const stageLabel: Record<LoadStage, string> = {
    connecting: 'Connecting to backend…',
    parsing:    'Parsing building footprints…',
    rendering:  `Rendering buildings… (${rendered.toLocaleString()} / ${total.toLocaleString()})`,
    done:       '',
  };

  return (
    <div className={styles.pageWrap}>

      {/* ── Disclaimer banner — ALWAYS VISIBLE, full-width ───────────────── */}
      <div className={styles.disclaimer} role="note" aria-label="Height encoding notice">
        <span className={styles.disclaimerIcon}>⚠️</span>
        <span>
          <strong>Building heights are illustrative</strong> — they represent{' '}
          <strong>predicted surface temperature</strong> (taller = hotter), not real building
          heights, which were <em>unavailable in our data source</em>.
        </span>
      </div>

      {/* ── Viewer row ────────────────────────────────────────────────────── */}
      <div className={styles.viewerRow}>

        {/* Cesium globe */}
        <div className={styles.cesiumWrap}>
          <div ref={containerRef} className={styles.cesiumContainer} />

          {/* Loading overlay */}
          {loading && !error && (
            <div className={styles.loadOverlay}>
              <div className={styles.spinner} />
              <p className={styles.loadText}>{stageLabel[stage]}</p>
              <p className={styles.loadSub}>
                {stage === 'rendering'
                  ? `${Math.round((rendered / Math.max(total, 1)) * 100)}% complete`
                  : 'First load: ~15–30 s to parse 30,000 building polygons'}
              </p>
            </div>
          )}

          {/* Error overlay */}
          {error && (
            <div className={styles.errorOverlay}>
              <span className={styles.errorIcon}>⚠</span>
              <p className={styles.errorText}>{error}</p>
              <button className={styles.retryBtn} onClick={() => window.location.reload()}>
                Retry
              </button>
            </div>
          )}

          {/* Count badge */}
          {!loading && !error && (
            <div className={styles.countBadge}>
              🏢 {rendered.toLocaleString()} buildings · Pune, India
            </div>
          )}

          {/* Legend */}
          {!loading && !error && <Legend3D />}
        </div>

        {/* Info panel */}
        <BuildingPanel props={selected} onClose={() => setSelected(null)} />
      </div>
    </div>
  );
}
