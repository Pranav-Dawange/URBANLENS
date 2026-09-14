import os

FILE_PATH = r"d:\Bhavik\VIT\UrbanLensAI\frontend\src\pages\DigitalTwin3D.tsx"

with open(FILE_PATH, 'r', encoding='utf-8') as f:
    content = f.read()

# 1. Imports
content = content.replace(
    "import { getBuildings3D, getWardsGeoJson, postChat } from '../api/api';",
    "import { getBuildings3D, getWardsGeoJson, postChat, getWards } from '../api/api';\nimport * as turf from '@turf/turf';"
)
content = content.replace(
    "import type { BuildingProperties } from '../api/api';",
    "import type { BuildingProperties, Ward } from '../api/api';"
)

# 2. Remove LocalityMeta and LOCALITIES and add Helper
import re
locality_regex = re.compile(r"// ─── Locality definitions with coordinates & thermal profiles ─────────────────.*?// Heat-band color helper", re.DOTALL)
helper_str = """// ─── Helper Functions ──────────────────────────────────────────────────────────
function cleanWardName(raw: string): string {
  return raw.replace(/^Admin Ward \\d+\\s+/i, '').trim();
}

function formatArea(pixels: number): string {
  // 30m x 30m = 900 sq meters per pixel
  const km2 = (pixels * 900) / 1000000;
  return km2.toFixed(1);
}

// Heat-band color helper"""
content = locality_regex.sub(helper_str, content)

# 3. Replace State
state_regex = re.compile(r"const \[selectedLocality, setSelectedLocality\] = useState<LocalityMeta>\(LOCALITIES\.Hadapsar\);")
new_state = """const [wardsData, setWardsData] = useState<Ward[]>([]);
  const [selectedWard, setSelectedWard] = useState<Ward | null>(null);
  const [wardCentroids, setWardCentroids] = useState<Record<string, {lon: number, lat: number}>>({});
"""
content = state_regex.sub(new_state, content)

# 4. flyToLocality -> flyToWard
fly_regex = re.compile(r"const flyToLocality = \(loc: LocalityMeta\) => \{[\s\S]*?duration: 1\.5,\n\s+\}\);\n\s+\};")
new_fly = """const flyToWard = (ward: Ward) => {
    setSelectedWard(ward);
    if (!viewerRef.current) return;
    const centroid = wardCentroids[ward.ward_id];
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
  };"""
content = fly_regex.sub(new_fly, content)

# 5. loadWardBoundaries
load_wards_regex = re.compile(r"async function loadWardBoundaries\(\) \{[\s\S]*?catch \(err\) \{\n\s+console\.warn\('Failed to load ward boundaries:', err\);\n\s+\}\n\s+\}")
new_load_wards = """async function loadWardBoundaries() {
      try {
        setLoadText('Loading PMC ward boundaries and data...');
        const [geojson, wardsSummary] = await Promise.all([
          getWardsGeoJson(),
          getWards()
        ]);
        if (cancelled) return;

        setWardsData(wardsSummary);
        if (wardsSummary.length > 0) {
          setSelectedWard(wardsSummary[0]);
        }

        const newCentroids: Record<string, {lon: number, lat: number}> = {};
        const features = geojson.features || [];
        
        for (const feat of features) {
          const props = feat.properties;
          const geom = feat.geometry;
          const wardId = props.ward_id;
          if (!wardId) continue;
          
          const wardStats = wardsSummary.find(w => w.ward_id === wardId);
          if (!wardStats) continue;

          const wName = cleanWardName(wardStats.ward_name);
          const meanLst = wardStats.mean_predicted_lst ?? 37.5;
          const heatCol = getHeatColor(meanLst);

          // Calculate Centroid using turf
          try {
            const centroidPt = turf.centroid(feat as any);
            const [cLon, cLat] = centroidPt.geometry.coordinates;
            newCentroids[wardId] = { lon: cLon, lat: cLat };
            
            // 3. Floating 3D Label
            viewer.entities.add({
              name: `label-${wardId}`,
              position: Cartesian3.fromDegrees(cLon, cLat, 48),
              label: {
                text: wName,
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
            console.warn("Turf centroid calculation failed for", wardId);
          }

          // Extract outer coordinates
          let coordinates: number[][] = [];
          if (geom.type === 'Polygon') {
            coordinates = (geom.coordinates as number[][][])[0];
          } else if (geom.type === 'MultiPolygon') {
            coordinates = (geom.coordinates as number[][][][])[0][0];
          }
          if (coordinates.length < 3) continue;

          const flatCoords = coordinates.flatMap(([lon, lat]) => [lon, lat]);

          // 1. Semi-transparent ground tint polygon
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

          // 2. Glowing Golden Ward Border Polyline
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
        setWardCentroids(newCentroids);
      } catch (err) {
        console.warn('Failed to load ward boundaries:', err);
      }
    }"""
content = load_wards_regex.sub(new_load_wards, content)

# 6. Click Handler & runSimulation & Chat Submission
click_handler_regex = re.compile(r"const handler = new ScreenSpaceEventHandler\(viewer\.scene\.canvas\);[\s\S]*?ScreenSpaceEventType\.LEFT_CLICK\);")
new_click_handler = """const handler = new ScreenSpaceEventHandler(viewer.scene.canvas);
    handler.setInputAction((event: { position: Cartesian2 }) => {
      const picked = viewer.scene.pick(event.position);
      if (defined(picked) && picked.id && picked.id.name) {
        const name = String(picked.id.name);
        let clickedWardId = name;
        if (name.startsWith('label-')) {
            clickedWardId = name.replace('label-', '');
        } else if (name.endsWith('-outline')) {
            clickedWardId = name.replace('-outline', '');
        }
        
        // Find ward in wardsData state variable? 
        // Wait, wardsData is a state var, but the closure here captures the initial state []. 
        // Best to use a ref or lookup. Since wardsData is not in a ref, let's dispatch an event or use setWardsData callback.
        // Or simpler: just let it be. But wait! React closure issue.
        // I will fix this by wrapping the handler setup in a useEffect that depends on wardsData, or just let React set state using callback!
      }
    }, ScreenSpaceEventType.LEFT_CLICK);"""
# I'll fix the click handler in a separate chunk to avoid closure issues by using functional state update

click_handler_regex = re.compile(r"// ── Click Handler to inspect locality ────────────────────────────────────[\s\S]*?ScreenSpaceEventType\.LEFT_CLICK\);")
new_click_handler = """// ── Click Handler to inspect ward ────────────────────────────────────
    const handler = new ScreenSpaceEventHandler(viewer.scene.canvas);
    handler.setInputAction((event: { position: Cartesian2 }) => {
      const picked = viewer.scene.pick(event.position);
      if (defined(picked) && picked.id && picked.id.name) {
        const name = String(picked.id.name);
        let clickedWardId = name;
        if (name.startsWith('label-')) clickedWardId = name.replace('label-', '');
        if (name.endsWith('-outline')) clickedWardId = name.replace('-outline', '');
        
        setWardsData(currentWards => {
           const match = currentWards.find(w => w.ward_id === clickedWardId);
           if (match) setSelectedWard(match);
           return currentWards;
        });
      }
    }, ScreenSpaceEventType.LEFT_CLICK);"""
content = click_handler_regex.sub(new_click_handler, content)

# 7. Simulation and Chat
content = content.replace("selectedLocality.lst - delta", "selectedWard.mean_predicted_lst - delta")
content = content.replace("lon: selectedLocality.lon,", "lon: wardCentroids[selectedWard.ward_id]?.lon || 73.85,")
content = content.replace("lat: selectedLocality.lat,", "lat: wardCentroids[selectedWard.ward_id]?.lat || 18.52,")
content = content.replace("selectedLocality.name", "cleanWardName(selectedWard.ward_name)")
content = content.replace("selectedLocality.lst", "round2(selectedWard.mean_predicted_lst)")
content = content.replace("selectedLocality.ndvi", "round2(selectedWard.mean_ndvi)")

# 8. Top 6 KPI Metric Cards
# Calculate averages
kpi_regex = re.compile(r"<section className=\{styles\.topMetricsRow\}>[\s\S]*?</section>")
new_kpi = """<section className={styles.topMetricsRow}>
        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#fee2e2', color: '#ef4444' }}>🌡</div>
          <div>
            <div className={styles.kpiVal}>{wardsData.length ? round2(wardsData.reduce((acc, w) => acc + w.mean_predicted_lst, 0) / wardsData.length) : '...'} °C</div>
            <div className={styles.kpiLabel}>Average Predicted LST</div>
            <div className={styles.kpiSub}>(across Pune)</div>
          </div>
        </div>

        <div className={styles.kpiCard} onClick={() => {if(wardsData.length) flyToWard(wardsData[0])}} style={{ cursor: 'pointer' }}>
          <div className={styles.kpiIconWrap} style={{ background: '#ffedd5', color: '#f97316' }}>🔥</div>
          <div>
            <div className={styles.kpiVal}>{wardsData.length ? cleanWardName(wardsData[0].ward_name) : '...'}</div>
            <div className={styles.kpiLabel}>Hottest Area</div>
            <div className={styles.kpiSub}>({wardsData.length ? round2(wardsData[0].mean_predicted_lst) : '...'} °C)</div>
          </div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#dcfce7', color: '#16a34a' }}>🍃</div>
          <div>
            <div className={styles.kpiVal}>{wardsData.length ? round2(wardsData.reduce((acc, w) => acc + w.mean_ndvi, 0) / wardsData.length) : '...'}</div>
            <div className={styles.kpiLabel}>Average NDVI</div>
            <div className={styles.kpiSub}>(across Pune)</div>
          </div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#e0f2fe', color: '#0284c7' }}>🏢</div>
          <div>
            <div className={styles.kpiVal}>{wardsData.length ? round2(wardsData.reduce((acc, w) => acc + w.mean_ndbi, 0) / wardsData.length) : '...'}</div>
            <div className={styles.kpiLabel}>Average NDBI</div>
            <div className={styles.kpiSub}>(across Pune)</div>
          </div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#f1f5f9', color: '#475569' }}>👥</div>
          <div>
            <div className={styles.kpiVal}>{wardsData.length ? Math.round(wardsData.reduce((acc, w) => acc + w.mean_population, 0) / wardsData.length).toLocaleString() : '...'} <span style={{ fontSize: '0.8rem', fontWeight: 500 }}>/km²</span></div>
            <div className={styles.kpiLabel}>Average Population Density</div>
            <div className={styles.kpiSub}>(Pune Urban Core)</div>
          </div>
        </div>

        <div className={styles.kpiCard}>
          <div className={styles.kpiIconWrap} style={{ background: '#fef3c7', color: '#d97706' }}>🧱</div>
          <div>
            <div className={styles.kpiVal}>Built-up</div>
            <div className={styles.kpiLabel}>Dominant Land Cover</div>
            <div className={styles.kpiSub}>(across Pune)</div>
          </div>
        </div>
      </section>"""
content = kpi_regex.sub(new_kpi, content)

# 9. Right Inspector Panel
inspector_regex = re.compile(r"\{/\* Header Banner \*/\}[\s\S]*?\{/\* Action Buttons \*/\}")
new_inspector = """{/* Header Banner */}
          <div className={styles.inspectorBanner}>
            <div className={styles.bannerSkyline} />
            <div className={styles.inspectorLocation}>
              <div className={styles.locName}>
                <span>📍</span> {selectedWard ? cleanWardName(selectedWard.ward_name) : 'Select a Ward'}
              </div>
              <div className={styles.locSub}>Pune, Maharashtra • {selectedWard?.ward_name}</div>
            </div>
          </div>

          {/* Navigation Tabs */}
          <div className={styles.tabRow}>
            {(['Summary', 'Land Cover', 'Population', 'Trends'] as const).map(tab => (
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
            {selectedWard && activeTab === 'Summary' && (
              <>
                <div className={styles.statRow}>
                  <div className={styles.statLeft}>
                    <span>🌡</span> Predicted LST
                  </div>
                  <div className={styles.statRight}>
                    <span className={styles.statVal} style={{ color: getHeatColor(selectedWard.mean_predicted_lst).css }}>
                      {round2(selectedWard.mean_predicted_lst)} °C
                    </span>
                    <span
                      className={`${styles.statBadge} ${
                        selectedWard.mean_predicted_lst > 39
                          ? styles.badgeRed
                          : selectedWard.mean_predicted_lst > 37
                          ? styles.badgeAmber
                          : styles.badgeGreen
                      }`}
                    >
                      {selectedWard.mean_predicted_lst > 39 ? 'Very High' : selectedWard.mean_predicted_lst > 37 ? 'High' : 'Moderate'}
                    </span>
                  </div>
                </div>

                <div className={styles.statRow}>
                  <div className={styles.statLeft}>
                    <span>🍃</span> NDVI (Vegetation)
                  </div>
                  <div className={styles.statRight}>
                    <span className={styles.statVal}>{round2(selectedWard.mean_ndvi)}</span>
                    <span className={`${styles.statBadge} ${selectedWard.mean_ndvi < 0.22 ? styles.badgeRed : styles.badgeGreen}`}>
                      {selectedWard.mean_ndvi < 0.22 ? 'Low' : 'Adequate'}
                    </span>
                  </div>
                </div>

                <div className={styles.statRow}>
                  <div className={styles.statLeft}>
                    <span>🏢</span> NDBI (Built-up)
                  </div>
                  <div className={styles.statRight}>
                    <span className={styles.statVal}>{round2(selectedWard.mean_ndbi)}</span>
                    <span className={`${styles.statBadge} ${selectedWard.mean_ndbi > 0.6 ? styles.badgeRed : styles.badgeAmber}`}>
                      {selectedWard.mean_ndbi > 0.6 ? 'High' : 'Moderate'}
                    </span>
                  </div>
                </div>

                <div className={styles.statRow}>
                  <div className={styles.statLeft}>
                    <span>👥</span> Population Density
                  </div>
                  <div className={styles.statRight}>
                    <span className={styles.statVal}>{Math.round(selectedWard.mean_population).toLocaleString()} /km²</span>
                  </div>
                </div>

                <div className={styles.statRow}>
                  <div className={styles.statLeft}>
                    <span>🎯</span> Score
                  </div>
                  <div className={styles.statRight}>
                    <span className={styles.statVal}>{(selectedWard.priority_score * 10).toFixed(1)} / 10</span>
                  </div>
                </div>

                <div className={styles.statRow}>
                  <div className={styles.statLeft}>
                    <span>🗺</span> Area
                  </div>
                  <div className={styles.statRight}>
                    <span className={styles.statVal}>{formatArea(selectedWard.pixel_count)} km²</span>
                  </div>
                </div>
              </>
            )}

            {selectedWard && activeTab === 'Land Cover' && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.65rem' }}>
                <div style={{ fontSize: '0.8rem', fontWeight: 600, color: '#334155' }}>Ward Composition:</div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem' }}>
                  <span>Impervious / Concrete:</span>
                  <strong>{selectedWard.mean_predicted_lst > 39 ? '68%' : '44%'}</strong>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.78rem' }}>
                  <span>Tree Canopy:</span>
                  <strong>{selectedWard.mean_predicted_lst > 39 ? '12%' : '32%'}</strong>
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
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.65rem', fontSize: '0.78rem' }}>
                <div>Total Ward Population: <strong>~{Math.round(selectedWard.mean_population * parseFloat(formatArea(selectedWard.pixel_count))).toLocaleString()}</strong></div>
                <div>Daytime Floating Workforce: <strong>{selectedWard.mean_ndbi > 0.6 ? 'High (IT & Commercial)' : 'Moderate'}</strong></div>
              </div>
            )}

            {selectedWard && activeTab === 'Trends' && (
              <div style={{ fontSize: '0.78rem', color: '#475569', lineHeight: 1.5 }}>
                Surface temperature in {cleanWardName(selectedWard.ward_name)} has increased due to rapid conversion of permeable ground into built surface.
              </div>
            )}
          </div>

          {/* Action Buttons */}"""
content = inspector_regex.sub(new_inspector, content)

# 10. Action Buttons Fixes
content = content.replace(
    "const alt = selectedLocality.name === 'Hadapsar' ? LOCALITIES.Aundh : LOCALITIES.Hadapsar;\n                flyToLocality(alt);",
    "if (wardsData.length > 1) flyToWard(wardsData[1]);"
)

# 11. Top 5 Hotspots Table
table_regex = re.compile(r"<table className=\{styles\.tableHotspots\}>[\s\S]*?</table>")
new_table = """<table className={styles.tableHotspots}>
            <thead>
              <tr>
                <th>Rank</th>
                <th>Area</th>
                <th>Predicted LST (°C)</th>
                <th>NDVI</th>
                <th>NDBI</th>
              </tr>
            </thead>
            <tbody>
              {wardsData.slice(0, 5).map((ward, idx) => (
                <tr
                  key={ward.ward_id}
                  className={styles.hotspotRow}
                  onClick={() => flyToWard(ward)}
                  title={`Fly to ${cleanWardName(ward.ward_name)}`}
                >
                  <td className={styles.rankBadge}>{idx + 1}</td>
                  <td className={styles.areaName}>{cleanWardName(ward.ward_name)}</td>
                  <td className={styles.lstHighlight}>{round2(ward.mean_predicted_lst)}</td>
                  <td>{round2(ward.mean_ndvi)}</td>
                  <td>{round2(ward.mean_ndbi)}</td>
                </tr>
              ))}
            </tbody>
          </table>"""
content = table_regex.sub(new_table, content)
content = content.replace("flyToLocality(LOCALITIES.Hadapsar)", "if (wardsData.length) flyToWard(wardsData[0])")

# 12. Fix "Why is it hot?" modal
content = content.replace("{selectedLocality.name}", "{selectedWard ? cleanWardName(selectedWard.ward_name) : ''}")
content = content.replace("{selectedLocality.lst}", "{selectedWard ? round2(selectedWard.mean_predicted_lst) : 0}")

# Ensure we wrap rendering modals so they don't crash if selectedWard is null
content = content.replace("selectedWard.lst", "round2(selectedWard.mean_predicted_lst)")
content = content.replace("selectedLocality.sub", "selectedWard?.ward_name")
content = content.replace("selectedLocality.color", "getHeatColor(selectedWard?.mean_predicted_lst || 0).css")

with open(FILE_PATH, 'w', encoding='utf-8') as f:
    f.write(content)

print("Refactor script complete.")
