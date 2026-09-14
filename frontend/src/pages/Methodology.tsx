import React, { useState } from 'react';
import { BookOpen, ChevronDown, ChevronRight, Database, Cpu, Map, FlaskConical, AlertTriangle, CheckCircle } from 'lucide-react';
import styles from './Methodology.module.css';

// ── Collapsible Section ──────────────────────────────────────────────────────
function Section({ title, icon, children, defaultOpen = false }: {
  title: string;
  icon: React.ReactNode;
  children: React.ReactNode;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <div className={styles.section}>
      <button className={styles.sectionToggle} onClick={() => setOpen(v => !v)}>
        <span className={styles.sectionIcon}>{icon}</span>
        <span className={styles.sectionTitle}>{title}</span>
        {open ? <ChevronDown size={18} className={styles.chevron} /> : <ChevronRight size={18} className={styles.chevron} />}
      </button>
      {open && <div className={styles.sectionBody}>{children}</div>}
    </div>
  );
}

export default function Methodology() {
  return (
    <div className={styles.pageWrap}>
      <header className={styles.pageHeader}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', marginBottom: '0.75rem' }}>
          <BookOpen size={28} color="#3b82f6" />
          <h1>Methodology</h1>
        </div>
        <p>
          Technical documentation for the UrbanLensAI data pipeline, machine learning model, ward scoring, and digital twin data layers.
          All content is sourced from the actual project documentation in <code>docs/</code>.
        </p>
        <div className={styles.docBadgeRow}>
          <span className={styles.docBadge}>Dataset: Landsat-8 · SRTM · ESA CCI · WorldPop</span>
          <span className={styles.docBadge}>Location: Pune, India</span>
          <span className={styles.docBadge}>Doc version: 1.0</span>
          <span className={styles.docBadge}>Last verified: 2026-09-10</span>
        </div>
      </header>

      {/* ── SECTION 1: Dataset Overview ──────────────────────────────────── */}
      <Section title="1. Digital Twin Data Layer" icon={<Database size={18} />} defaultOpen={true}>
        <p>
          The dataset is a regular raster grid derived from 30 m-resolution satellite imagery.
          It is stored in <code>data/UrbanLensAI_Pune_Dataset_Benchmarked.csv</code> and contains <strong>555,939 rows</strong>, each representing a 30 m pixel over the Pune study area.
        </p>

        <h3>1.1 Spatial Specification</h3>
        <table className={styles.table}>
          <thead><tr><th>Property</th><th>Value</th></tr></thead>
          <tbody>
            <tr><td>Coordinate Reference System</td><td>WGS 84 / EPSG:4326</td></tr>
            <tr><td>Grid step (N-S)</td><td>~0.000269° (~29.91 m)</td></tr>
            <tr><td>Grid step (E-W)</td><td>~0.000269° (~28.36 m)</td></tr>
            <tr><td>Bounding Box Lat (S-N)</td><td>18.3856° N – 18.6214° N (~26.4 km)</td></tr>
            <tr><td>Bounding Box Lon (W-E)</td><td>73.7320° E – 74.0182° E (~31.9 km)</td></tr>
            <tr><td>Total populated pixels</td><td>555,939 (59.7% of full bounding box)</td></tr>
            <tr><td>Ward-covered pixels</td><td>~293,806 (~52.8% within 15 PMC ward polygons)</td></tr>
          </tbody>
        </table>

        <h3>1.2 Primary Data Layers</h3>
        <table className={styles.table}>
          <thead>
            <tr><th>Layer</th><th>Column</th><th>Range</th><th>Derivation</th></tr>
          </thead>
          <tbody>
            <tr><td>Land Surface Temperature</td><td><code>LST_C</code></td><td>26.35 – 48.77 °C</td><td>Landsat-8 Band 10 (TIRS), split-window algorithm</td></tr>
            <tr><td>Vegetation Index</td><td><code>NDVI</code></td><td>-0.456 – 0.856</td><td>(NIR − Red) / (NIR + Red); Bands 5, 4</td></tr>
            <tr><td>Built-up Index</td><td><code>NDBI</code></td><td>-0.465 – 0.415</td><td>(SWIR − NIR) / (SWIR + NIR); Bands 6, 5</td></tr>
            <tr><td>Water Index</td><td><code>NDWI</code></td><td>-0.771 – 0.650</td><td>(Green − NIR) / (Green + NIR); Bands 3, 5</td></tr>
            <tr><td>Elevation</td><td><code>Elevation</code></td><td>523 – 1,118 m</td><td>SRTM DEM, resampled to 30 m</td></tr>
            <tr><td>Slope</td><td><code>Slope</code></td><td>0 – 47.6°</td><td>Derived from SRTM elevation</td></tr>
            <tr><td>Population Density</td><td><code>Population_corrected</code></td><td>0.082 – 38.77 persons/cell</td><td>WorldPop, corrected by ÷12.922 to match PMC 3.65M</td></tr>
            <tr><td>Land Cover Class</td><td><code>LandCover</code></td><td>ESA CCI codes</td><td>ESA CCI 300 m, resampled to 30 m</td></tr>
          </tbody>
        </table>

        <h3>1.3 Land Cover Class Distribution</h3>
        <table className={styles.table}>
          <thead><tr><th>Code</th><th>Class</th><th>Pixel Count</th><th>Share</th></tr></thead>
          <tbody>
            <tr><td>10</td><td>Tree cover (forest)</td><td>94,006</td><td>16.9%</td></tr>
            <tr><td>20</td><td>Shrubland</td><td>79,575</td><td>14.3%</td></tr>
            <tr><td>30</td><td>Grassland</td><td>99,586</td><td>17.9%</td></tr>
            <tr><td>40</td><td>Cropland</td><td>60,931</td><td>11.0%</td></tr>
            <tr><td><strong>50</strong></td><td><strong>Built-up / Urban</strong></td><td><strong>209,698</strong></td><td><strong>37.7%</strong></td></tr>
            <tr><td>60</td><td>Bare / Sparse vegetation</td><td>9,581</td><td>1.7%</td></tr>
            <tr><td>80</td><td>Permanent water bodies</td><td>2,562</td><td>0.5%</td></tr>
          </tbody>
        </table>
        <p>The dominant class is <strong>Built-up (50) at 37.7%</strong>, consistent with Pune city's urban density.</p>
      </Section>

      {/* ── SECTION 2: ML Model ──────────────────────────────────────────── */}
      <Section title="2. Machine Learning Model" icon={<Cpu size={18} />}>
        <p>
          UrbanLensAI uses a <strong>Random Forest Regressor</strong> trained to predict Land Surface Temperature (LST) from the eight primary observation layers. The trained model is stored at <code>models/urbanlens_rf_deploy_model.pkl</code>.
        </p>

        <h3>2.1 Model Configuration</h3>
        <table className={styles.table}>
          <thead><tr><th>Hyperparameter</th><th>Value</th></tr></thead>
          <tbody>
            <tr><td>Algorithm</td><td>Random Forest Regressor (scikit-learn)</td></tr>
            <tr><td>n_estimators</td><td>100</td></tr>
            <tr><td>max_depth</td><td>15</td></tr>
            <tr><td>max_features</td><td>0.6</td></tr>
            <tr><td>min_samples_leaf</td><td>5</td></tr>
            <tr><td>random_state</td><td>42</td></tr>
          </tbody>
        </table>

        <h3>2.2 Model Performance (Spatial Block Cross-Validation)</h3>
        <table className={styles.table}>
          <thead><tr><th>Metric</th><th>Value</th></tr></thead>
          <tbody>
            <tr><td>R² (holdout test set)</td><td>≥ 0.85</td></tr>
            <tr><td>RMSE (test set only, n=114,485)</td><td><strong>1.607 °C</strong></td></tr>
            <tr><td>Mean error (test set)</td><td>−0.087 °C</td></tr>
            <tr><td>Within ±1 °C</td><td>49.5%</td></tr>
            <tr><td>Within ±2 °C</td><td>80.4%</td></tr>
            <tr><td>Evaluation split</td><td>Spatial block holdout: 35 of 175 blocks (20%, 15×15 grid)</td></tr>
          </tbody>
        </table>
        <div className={styles.callout}>
          <AlertTriangle size={16} />
          <span>The all-rows RMSE of 1.216 °C (train + test combined) is lower because the model naturally fits training data more closely. The correct headline figure is the <strong>test-set RMSE of 1.607 °C</strong>.</span>
        </div>

        <h3>2.3 SHAP Explainability</h3>
        <p>
          The model integrates <strong>SHAP TreeExplainer</strong> to decompose predictions into per-feature contributions (in °C). Each API call to <code>GET /explain/{'{location_id}'}</code> returns the top contributing features for that pixel, enabling the "Why is it hot?" analysis.
        </p>

        <h3>2.4 Predicted vs. Observed LST</h3>
        <table className={styles.table}>
          <thead><tr><th>Metric</th><th>Observed (actual_lst)</th><th>Predicted (predicted_lst)</th></tr></thead>
          <tbody>
            <tr><td>Min</td><td>26.35 °C</td><td>26.56 °C</td></tr>
            <tr><td>Max</td><td>48.77 °C</td><td>48.30 °C</td></tr>
            <tr><td>Mean</td><td>37.88 °C</td><td>37.90 °C</td></tr>
          </tbody>
        </table>
      </Section>

      {/* ── SECTION 3: Ward Methodology ──────────────────────────────────── */}
      <Section title="3. Ward-Level Heat Vulnerability Methodology" icon={<Map size={18} />}>
        <h3>3.1 Ward Boundary Data Source</h3>
        <table className={styles.table}>
          <thead><tr><th>Item</th><th>Detail</th></tr></thead>
          <tbody>
            <tr><td>Source</td><td>DataMeet Pune Wards (community-maintained open civic data)</td></tr>
            <tr><td>File</td><td><code>data/pune-admin-wards.geojson</code></td></tr>
            <tr><td>Format</td><td>GeoJSON FeatureCollection, WGS-84 (EPSG:4326)</td></tr>
            <tr><td>Ward count</td><td>15 PMC administrative wards</td></tr>
          </tbody>
        </table>

        <h3>3.2 Spatial Join Method</h3>
        <p>
          Each of the 555,939 pixel locations is assigned to the PMC ward whose polygon contains it using:
        </p>
        <pre className={styles.codeBlock}>{`gpd.sjoin(points_gdf, wards_gdf, how="left", predicate="within")`}</pre>
        <p>
          A pixel is assigned to a ward if and only if its centroid point falls strictly <em>within</em> the ward polygon. Points on boundary edges or outside the PMC area (&lt;1% of pixels) are excluded.
        </p>

        <h3>3.3 Environmental Heat-Vulnerability Priority Score</h3>
        <pre className={styles.codeBlock}>{`priority_score = 0.40 × norm(mean_predicted_lst)
              + 0.35 × norm(1 − mean_ndvi)
              + 0.25 × norm(mean_population)

where norm(x) = (x − min_x) / (max_x − min_x)  [across all 15 wards]`}</pre>
        <p><strong>Score range:</strong> [0, 1] — higher score = greater recommended priority for green-infrastructure investment.</p>

        <h3>3.4 Weight Rationale</h3>
        <table className={styles.table}>
          <thead><tr><th>Component</th><th>Weight</th><th>Reasoning</th></tr></thead>
          <tbody>
            <tr><td>mean_predicted_lst</td><td><strong>40%</strong></td><td>LST is the primary outcome being managed. Higher LST = more heat stress.</td></tr>
            <tr><td>1 − mean_ndvi (vegetation deficit)</td><td><strong>35%</strong></td><td>NDVI is the primary actionable lever. Low vegetation = most improvable through greening.</td></tr>
            <tr><td>mean_population</td><td><strong>25%</strong></td><td>Heat risk scales with the number of exposed people. Population amplifies public-health impact.</td></tr>
          </tbody>
        </table>

        <div className={styles.callout}>
          <AlertTriangle size={16} />
          <span>
            <strong>Limitation:</strong> The priority_score reflects <em>environmental heat and vegetation conditions only</em>. It does NOT account for road quality, infrastructure condition, economic deprivation, healthcare proximity, or social vulnerability indices.
          </span>
        </div>

        <h3>3.5 Spatial Coverage Limitation (~53%)</h3>
        <p>
          The dataset bounding box covers the Pune region including PCMC limits, cantonment areas, and rural fringes that are outside the 15 official PMC ward polygons.
          Only <strong>~293,806 of 555,939 pixels (~52.8%)</strong> fall within PMC ward boundaries.
          The remaining ~47.2% are available for point-level and hotspot analysis via <code>/predict</code> and <code>/hotspots</code>, but excluded from ward-level aggregation.
        </p>
      </Section>

      {/* ── SECTION 4: Dataset Benchmark ─────────────────────────────────── */}
      <Section title="4. Dataset Validation Benchmark" icon={<CheckCircle size={18} />}>
        <p>Validation performed against published reference ranges for Pune's geographic and climate context (<code>docs/dataset_benchmark_report.json</code>):</p>
        <table className={styles.table}>
          <thead><tr><th>Variable</th><th>Dataset Range</th><th>Reference Range</th><th>Status</th></tr></thead>
          <tbody>
            <tr>
              <td>LST (°C)</td><td>26.4 – 48.8 °C</td><td>20 – 55 °C</td>
              <td><span className={styles.passBadge}><CheckCircle size={14} /> PASS</span></td>
            </tr>
            <tr>
              <td>Elevation (m)</td><td>523 – 1,118 m</td><td>500 – 1,400 m</td>
              <td><span className={styles.passBadge}><CheckCircle size={14} /> PASS</span></td>
            </tr>
            <tr>
              <td>NDVI / NDBI / NDWI</td><td>Within [-1, 1]</td><td>Theoretical [-1, 1]</td>
              <td><span className={styles.passBadge}><CheckCircle size={14} /> PASS</span></td>
            </tr>
            <tr>
              <td>Population (corrected total)</td><td>3,650,000</td><td>PMC published: 3,650,000</td>
              <td><span className={styles.passBadge}><CheckCircle size={14} /> PASS</span></td>
            </tr>
          </tbody>
        </table>

        <h3>Population Correction (÷12.922)</h3>
        <p>
          Raw WorldPop raster, after resampling from 100 m to 30 m, inflated per-pixel values by ~12.9× (a known raster resampling artifact).
          The correction <code>Population_corrected = Population_raw / 12.922</code> was applied to reconcile the sum to the PMC published total of 3,650,000 persons.
          The spatial ranking pattern is preserved exactly (Pearson correlation = 1.0).
        </p>
      </Section>

      {/* ── SECTION 5: LST vs Air Temperature ───────────────────────────── */}
      <Section title="5. LST vs. Live Air Temperature" icon={<FlaskConical size={18} />}>
        <p>
          UrbanLensAI distinguishes between two fundamentally different temperature quantities that must never be merged or averaged:
        </p>
        <table className={styles.table}>
          <thead><tr><th>Property</th><th>Air Temperature (2m)</th><th>Land Surface Temperature</th></tr></thead>
          <tbody>
            <tr><td>Measurement layer</td><td>Ambient air in shade</td><td>Top of the ground surface</td></tr>
            <tr><td>Sensor type</td><td>Weather station (Open-Meteo API)</td><td>Thermal infrared satellite (Landsat-8)</td></tr>
            <tr><td>Typical daytime range (Pune, summer)</td><td>28–36 °C</td><td>38–55 °C</td></tr>
            <tr><td>Typical excess of LST over air temp</td><td>—</td><td>5–15 °C (built-up areas)</td></tr>
          </tbody>
        </table>
        <p>
          Over concrete, asphalt, and rooftops, the surface absorbs solar radiation and re-radiates it as heat, driving LST well above ambient air temperature.
          This phenomenon is the core <strong>Urban Heat Island (UHI)</strong> effect that UrbanLensAI is designed to map and explain.
        </p>
        <div className={styles.callout} style={{ background: '#eff6ff', borderColor: '#bfdbfe', color: '#1d4ed8' }}>
          <span>
            Example: A ward with <code>mean_predicted_lst</code> = 42 °C may have a co-located <code>live_air_temperature_c</code> of 32 °C.
            Both readings are correct — they measure different physical quantities.
          </span>
        </div>
      </Section>

      {/* ── SECTION 6: Reproducibility ──────────────────────────────────── */}
      <Section title="6. Reproducibility" icon={<Database size={18} />}>
        <h3>What IS Reproducible</h3>
        <table className={styles.table}>
          <thead><tr><th>Step</th><th>Script</th></tr></thead>
          <tbody>
            <tr><td>Load benchmarked CSV + feature engineering</td><td><code>database/populate_db.py (phase1)</code></td></tr>
            <tr><td>Spatial neighbourhood features (BallTree, k=16)</td><td><code>database/populate_db.py (phase2)</code></td></tr>
            <tr><td>RF model inference on full dataset</td><td><code>database/populate_db.py (phase3)</code></td></tr>
            <tr><td>Full Supabase population</td><td><code>python database/populate_db.py --force</code></td></tr>
            <tr><td>Rebuild ward-level summary table</td><td><code>python database/build_ward_summary.py</code></td></tr>
            <tr><td>Validate database integrity (18 checks)</td><td><code>python database/validate_db.py --strict</code></td></tr>
          </tbody>
        </table>

        <h3>Known Reproducibility Gap</h3>
        <div className={styles.callout}>
          <AlertTriangle size={16} />
          <span>
            <strong>No Google Earth Engine export script exists in this repository.</strong> The raw CSV (<code>UrbanLensAI_Pune_Dataset_Benchmarked.csv</code>) is the authoritative starting artifact. The GEE script, exact Landsat-8 collection ID, cloud cover threshold, compositing window, WorldPop asset path, ESA CCI asset version, and acquisition date range are not documented. This is a known gap. Contact the original data acquisition team for these details before claiming full end-to-end reproducibility.
          </span>
        </div>
      </Section>
    </div>
  );
}
