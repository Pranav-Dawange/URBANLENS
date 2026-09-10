# Digital Twin Data Layer — UrbanLensAI (Pune Urban Heat Island)

**Document version:** 1.0  
**Dataset file:** `data/UrbanLensAI_Pune_Dataset_Benchmarked.csv`  
**Benchmark report:** `docs/dataset_benchmark_report.json`  
**Schema files:** `database/schema.sql` (SQLite), `database/schema_postgres.sql` (PostgreSQL/Supabase)  
**Last verified:** 2026-09-10

---

## 1. Spatial Specification

### 1.1 Grid Resolution

The dataset is a regular raster grid derived from 30 m-resolution satellite imagery. The coordinate spacing was computed directly from the unique latitude and longitude values in the benchmarked CSV:

| Axis | Step (degrees) | Step (metres, at 18.52° N) |
|------|---------------|---------------------------|
| Latitude (N-S) | 0.00026949 deg | ~29.91 m |
| Longitude (E-W) | 0.00026949 deg | ~28.36 m |

The spacing is **uniform** across the entire grid (min step = max step to 16 significant figures). The nominal resolution is **~30 m**, consistent with Landsat OLI/TIRS native pixel size after resampling.

### 1.2 Coordinate Reference System

**WGS 84 / EPSG:4326** - geographic coordinates (decimal degrees, unprojected).

All longitude/latitude values are stored as IEEE-754 double-precision floats. The PostGIS geometry column (`geom`) is also typed `GEOMETRY(POINT, 4326)` and is auto-populated from the longitude/latitude values via a database trigger (see `database/schema_postgres.sql`).

### 1.3 Geographic Extent (Bounding Box)

Derived directly from `df['Latitude'].min()` / `.max()` and `df['Longitude'].min()` / `.max()` on the full 555,939-row dataset:

| Bound | Value |
|-------|-------|
| Latitude minimum (S) | **18.3856 deg N** (18.385594 deg) |
| Latitude maximum (N) | **18.6214 deg N** (18.621402 deg) |
| Longitude minimum (W) | **73.7320 deg E** (73.731967 deg) |
| Longitude maximum (E) | **74.0182 deg E** (74.018170 deg) |

This bounding box spans approximately **26.4 km N-S** and **31.9 km E-W**, covering the Pune Municipal Corporation (PMC) city core plus surrounding fringe areas (PCMC limits, cantonment areas, and rural periphery).

### 1.4 Grid Coverage

| Metric | Value |
|--------|-------|
| Unique latitude values | 876 |
| Unique longitude values | 1,063 |
| Theoretical full rectangular grid | 876 x 1,063 = **931,188 cells** |
| Populated rows (dataset) | **555,939** |
| Coverage percentage | **59.70 %** |

The remaining ~40.3 % of the theoretical bounding-box grid is unpopulated - these cells correspond to pixels outside the Landsat scene footprint, heavily cloud-masked areas, or pixels masked for other data quality reasons during the original data export. The populated 555,939 rows represent every pixel for which a complete, valid observation of all eight primary layers was available.

> **Note on ward coverage:** Of the 555,939 populated pixels, approximately **293,806 (~52.8 %)** fall within the 15 official PMC administrative ward polygons used for ward-level aggregation. The remaining ~47.2 % lie outside these ward boundaries (peripheral areas, see Section 4.2).

---

## 2. Layer Inventory

Statistics computed directly from `data/UrbanLensAI_Pune_Dataset_Benchmarked.csv` (555,939 rows).

### 2.1 Primary Observation Layers

| Layer | Column | What it represents | Min | Max | Mean | Std | Derivation |
|-------|--------|--------------------|-----|-----|------|-----|------------|
| Land Surface Temperature | `LST_C` | Radiometric surface temperature in deg C from Landsat-8 Band 10 (TIRS). Represents temperature of the ground surface as seen by the satellite, NOT ambient air temperature. | 26.35 | 48.77 | 37.88 | 2.64 | Split-window / mono-window algorithm on Landsat-8 Band 10 brightness temperature, corrected for emissivity. |
| Vegetation Index | `NDVI` | Normalised Difference Vegetation Index. Proxy for green vegetation cover density. Range [-1, 1]; 0 = no vegetation, >0.4 = dense canopy. | -0.456 | 0.856 | 0.285 | 0.137 | `(NIR - Red) / (NIR + Red)` using Landsat-8 Bands 5 (NIR) and 4 (Red). |
| Built-up Index | `NDBI` | Normalised Difference Built-up Index. Proxy for impervious surface density. Range [-1, 1]; positive values indicate built-up dominance. | -0.465 | 0.415 | 0.028 | 0.082 | `(SWIR - NIR) / (SWIR + NIR)` using Landsat-8 Bands 6 (SWIR1) and 5 (NIR). |
| Water Index | `NDWI` | Normalised Difference Water Index. Proxy for surface water and moisture content. Range [-1, 1]; positive values indicate open water. | -0.771 | 0.650 | -0.359 | 0.126 | `(Green - NIR) / (Green + NIR)` using Landsat-8 Bands 3 (Green) and 5 (NIR). |
| Elevation | `Elevation` | Terrain elevation above mean sea level in metres, from SRTM DEM resampled to 30 m grid. | 523.0 m | 1,118.0 m | 619.2 m | 80.6 m | SRTM (Shuttle Radar Topography Mission) 1 arc-second (~30 m) DEM. Resampled and reprojected to Landsat grid. |
| Slope | `Slope` | Terrain slope in degrees, computed from SRTM DEM. | 0.0 deg | 47.6 deg | 5.27 deg | 5.77 deg | Derived from SRTM elevation using standard finite-difference gradient operator. Flat plateaus and river plains dominate (low mean). |
| Population Density | `Population_corrected` | WorldPop population density (persons per 30 m cell), corrected to match PMC published district total of 3,650,000 persons. See Section 4.1. | 0.082 | 38.77 | 6.57 | 8.75 | WorldPop raster resampled to 30 m grid, then linearly rescaled by factor 1/12.922. |
| Land Cover Class | `LandCover` | ESA CCI Land Cover integer class code. See Section 2.2 for class key. | - | - | - | - | ESA CCI Land Cover classification product, resampled from 300 m native resolution to 30 m grid. |

### 2.2 LandCover Class Reference

The `LandCover` column stores the raw ESA CCI integer class code. Class distribution in dataset:

| Class code | Class name | Pixel count | Share of dataset |
|-----------|------------|------------|-----------------|
| 10 | Tree cover (forest) | 94,006 | 16.9 % |
| 20 | Shrubland | 79,575 | 14.3 % |
| 30 | Grassland | 99,586 | 17.9 % |
| 40 | Cropland | 60,931 | 11.0 % |
| 50 | Built-up / Urban | 209,698 | 37.7 % |
| 60 | Bare / Sparse vegetation | 9,581 | 1.7 % |
| 80 | Permanent water bodies | 2,562 | 0.5 % |
| **Total** | | **555,939** | **100 %** |

The dominant class is **Built-up (50)** at 37.7 %, consistent with Pune city's urban density.

### 2.3 Retained Raw Columns

| Column | Description |
|--------|-------------|
| `Population_raw` | Original WorldPop density before correction. Range: 1.063-500.96 persons/cell. Sum = 47,165,978 (inflated by resampling artifact; see Section 4.1). Retained in CSV for transparency but **not recommended for analysis**. |
| `Population` | Intermediate column in the CSV - identical to `Population_raw`. The corrected version is always `Population_corrected`. |

---

## 3. Data Provenance

### 3.1 Source Datasets

The following upstream sources are identified across `database/schema.sql`, `database/schema_postgres.sql`, and `docs/ward_methodology.md`:

| Layer(s) | Source dataset | Instrument / Product | Native Resolution | Notes |
|---------|---------------|---------------------|------------------|-------|
| `LST_C`, `NDVI`, `NDBI`, `NDWI` | **Landsat-8** | OLI (Bands 3, 4, 5, 6) + TIRS (Band 10) | 30 m (OLI) / 100 m resampled to 30 m (TIRS) | Operated by USGS/NASA. Standard surface reflectance and thermal products. |
| `Elevation`, `Slope` | **SRTM DEM** | Shuttle Radar Topography Mission, 1 arc-second | ~30 m | Resampled/reprojected to Landsat 30 m grid. |
| `LandCover` | **ESA CCI Land Cover** | Multi-sensor composite classification | 300 m native, resampled to 30 m | Classes 10/20/30/40/50/60/80 present in Pune extent. |
| `Population_corrected` | **WorldPop** | Modelled population grid | 100 m native, resampled to 30 m | Corrected by factor 1/12.922 to match PMC 3.65M district total. |

### 3.2 GEE Collection IDs - Gap to Confirm

> **WARNING:** No Google Earth Engine export script, collection ID list, or GEE code file was found anywhere in this project repository. The source datasets above are inferred from schema comments and documentation. The exact GEE asset paths (e.g., `LANDSAT/LC08/C02/T1_L2`, `USGS/SRTMGL1_003`, the specific ESA CCI asset, the WorldPop asset and year) were **not recorded at the time of data acquisition**.
>
> This is a **known reproducibility gap** - see Section 5 for details and the action required.

### 3.3 Acquisition Period

No Landsat scene acquisition dates, cloud cover thresholds, or compositing window are documented in the repository. This is a known gap - see Section 5.

---

## 4. Known Limitations and Corrections

### 4.1 Population Correction (12.922x Scaling Factor)

**Problem:** The raw WorldPop raster, after reprojection from 100 m native resolution to 30 m, produced inflated per-pixel values. Summing all 555,939 `Population_raw` values gives a district total of **~47.2 million persons** - approximately **12.9x higher** than PMC's published population of **3,650,000 persons**.

**Root cause (assessed):** Well-known raster resampling artifact. When a population raster where each cell stores the *total count* per 100 m x 100 m area is resampled to a finer 30 m grid, each source cell value is copied into ~(100/30)^2 = ~11.1 sub-cells. This multiplies the effective sum by ~11x. The observed factor of 12.922 is consistent with this mechanism (accounting for edge effects and the specific reprojection method used).

**Correction applied:**

```
Population_corrected = Population_raw / 12.922
```

This is a **linear rescale only**. The spatial pattern (relative ranking of pixel values, urban density gradients) is preserved exactly (Pearson correlation = 1.0 between raw and corrected). Only absolute magnitude is adjusted.

**Verification:**
- `sum(Population_corrected)` = **3,650,000** - exactly matches PMC reference
- `sum(Population_raw)` = **47,165,978** (raw inflated total)
- Correction factor applied: **12.922**
- Post-correction range: **0.082 - 38.77 persons/30 m cell**

**Recommendation:** Always use `Population_corrected` (stored as the `population` column in the database `locations` table). `Population_raw` is retained in the CSV for auditability.

**Source:** `docs/dataset_benchmark_report.json` (key `"Population"`).

---

### 4.2 Ward Boundary Coverage Limitation (~53 %)

The dataset bounding box is a **rectangular envelope** around Pune. This rectangle includes areas outside the 15 official PMC administrative ward polygons:

- PCMC (Pimpri-Chinchwad Municipal Corporation) limits (northwest)
- Cantonment areas
- Rural fringe and peri-urban villages
- Areas in the southeast periphery (Kondhwa, Wanavdi outskirts)

When a spatial join is performed (`gpd.sjoin(..., predicate="within")`) against `data/pune-admin-wards.geojson`, only **~293,806 of 555,939 pixels (~52.8 %)** fall strictly within a PMC ward polygon. The remaining **~262,133 pixels (~47.2 %)** are unassigned.

**Impact on analysis:**
- Ward-level tables (`ward_summary`), priority scores, and `GET /wards` API responses cover only this ~53 % subset
- Point-level endpoints (`/predict`, `/hotspots`, map heat overlay) use the full 555,939-pixel dataset

**Source:** `docs/ward_methodology.md`, Section 6 (Spatial Coverage Limitation).

---

### 4.3 Model-Predicted vs. Observed LST

| Metric | Observed (`actual_lst` / `LST_C`) | Predicted (`predicted_lst`) |
|--------|-----------------------------------|-----------------------------|
| Min | 26.35 deg C | 26.56 deg C |
| Max | 48.77 deg C | 48.30 deg C |
| Mean | 37.88 deg C | 37.90 deg C |
| Source | Landsat-8 Band 10, satellite measurement | Random Forest model output |
| Nullability | Nullable (cloud-masked pixels have no value) | Always present for all 555,939 rows |

Model performance: R^2 >= 0.85 on holdout set (trained model: `models/urbanlens_rf_deploy_model.pkl`, n_estimators=100, max_depth=15, max_features=0.6, min_samples_leaf=5, random_state=42).

---

### 4.4 LST Is Surface Temperature, Not Air Temperature

`LST_C` and `predicted_lst` measure the **radiometric temperature of the ground/roof surface** as observed by Landsat's thermal infrared sensor. This is systematically higher than ambient air temperature:

- Typical excess of LST over 2 m air temperature: **5-15 deg C** (built-up surfaces)
- Example: ward with `mean_predicted_lst` = 42 deg C may have a co-located air temperature of 32 deg C

This is the core Urban Heat Island (UHI) effect UrbanLensAI is designed to map. See `docs/live_temperature_note.md` for a full comparison.

---

### 4.5 Static Temporal Snapshot

The dataset represents a **single composite observation period**. The exact Landsat-8 acquisition dates are not documented in the repository (see Section 5). The dataset is NOT a time-series. All model predictions and ward summaries describe conditions at that snapshot only.

---

### 4.6 ESA CCI LandCover Effective Resolution

ESA CCI Land Cover has a **native resolution of 300 m**. When resampled to the 30 m Landsat grid, each 300 m source cell produces a 10x10 block of identical 30 m pixels. Therefore:

- `LandCover` has an **effective spatial resolution of ~300 m**, not 30 m
- Sub-300 m intra-pixel land cover heterogeneity is not captured
- Urban fabric transitions (e.g., a small park within a dense built-up block) may be misclassified

---

## 5. Reproducibility

### 5.1 What IS Reproducible From This Repository

| Step | Script | Status |
|------|--------|--------|
| Load benchmarked CSV + feature engineering | `database/populate_db.py` (`phase1_load_and_engineer`) | Fully documented |
| Spatial neighbourhood features (BallTree, k=16) | `database/populate_db.py` (`phase2_neighbourhood_features`) | Fully documented |
| RF model inference on full dataset | `database/populate_db.py` (`phase3_predict_and_upsert`) | Fully documented |
| Populate Supabase from CSV (full run) | `python database/populate_db.py --force` | One-command reproducible |
| Rebuild ward-level summary table | `python database/build_ward_summary.py` | Documented in `docs/ward_methodology.md` Section 7 |
| Validate database integrity (18 checks) | `python database/validate_db.py --strict` | Automated |

### 5.2 WARNING: Raw GeoTIFF / GEE Export NOT Reproducible

**No Google Earth Engine script, export workflow, or GeoTIFF generation code exists in this repository.**

`data/UrbanLensAI_Pune_Dataset_Benchmarked.csv` is the project's authoritative starting artifact. The steps that produced it are **not documented or reproducible from this repository**:

- Querying and filtering Landsat-8 scenes in GEE (date range, cloud cover threshold, path/row)
- Band math for LST, NDVI, NDBI, NDWI in GEE
- Sampling SRTM elevation and slope
- Sampling ESA CCI Land Cover layer
- Sampling WorldPop population raster
- Exporting a combined pixel sample as CSV via `ee.batch.Export.table.toDrive()`

**This is a gap that must be addressed to make Phase A fully reproducible.**

**Action required - ask the original data acquisition team for:**
1. The GEE JavaScript or Python script used to produce the raw dataset
2. Exact Landsat-8 collection ID and filters (date range, cloud cover %, path/row)
3. WorldPop asset path and year
4. ESA CCI Land Cover asset path and year
5. SRTM asset path used
6. Any compositing or gap-filling logic applied before export

---

## 6. Summary Cheat-Sheet

```
Dataset:         UrbanLensAI_Pune_Dataset_Benchmarked.csv
Rows:            555,939 (30 m pixels over Pune)
CRS:             WGS84 / EPSG:4326
Grid step:       ~0.000269 deg (~30 m)
Bounding box:    Lat 18.3856-18.6214 N | Lon 73.7320-74.0182 E
Grid fill:       555,939 / 931,188 = 59.70 % of full bbox rectangle
Ward coverage:   ~293,806 / 555,939 = ~52.8 % within PMC ward polygons

Primary layers:  LST_C, NDVI, NDBI, NDWI, Elevation, Slope,
                 Population_corrected, LandCover (8 columns)
Sources:         Landsat-8 OLI/TIRS | SRTM DEM | ESA CCI LC | WorldPop
GEE export script: NOT FOUND - gap to resolve with data acquisition team

Population fix:  raw sum 47.2M -> corrected sum 3.65M (/ 12.922)
LST (actual):    26.35-48.77 C, mean 37.88 C
LST (predicted): 26.56-48.30 C, mean 37.90 C
NDVI:            -0.456 to 0.856, mean 0.285
NDBI:            -0.465 to 0.415, mean 0.028
NDWI:            -0.771 to 0.650, mean -0.359
Elevation:       523-1,118 m, mean 619 m
Slope:           0-47.6 deg, mean 5.3 deg
Population:      0.082-38.77 persons/30m cell (corrected), mean 6.57
```

---

## 7. Map Gallery and Error Interpretation

### Map 1 — Predicted Land Surface Temperature

![Predicted LST map](maps/predicted_lst_map.png)

`docs/maps/predicted_lst_map.png` | 300 DPI | 555,939 pixels | RF model v1

The map shows the spatially continuous pattern of predicted LST across the Pune study area at 30 m resolution. The hottest zones (yellow, >45 °C) are concentrated in the southwest around lat 18.44–18.47 °N and in the northern fringe (PCMC/Pimpri-Chinchwad area), consistent with dense low-vegetation built fabric and industrial surfaces. The black voids are water bodies (Mula-Mutha river corridor, reservoirs) where Landsat thermal readings are excluded. Cooler areas (purple/dark, <35 °C) track with elevated terrain and vegetated land (tree cover and grassland classes).

---

### Map 2 — Prediction Error Map (Actual − Predicted LST)

![Prediction error map](maps/prediction_error_map.png)

`docs/maps/prediction_error_map.png` | 300 DPI | 555,939 pixels | Symmetric colour scale ±3.5 °C

**Evaluation population:** Spatially held-out test set — 35 of 175 spatial blocks (20%, 15×15 grid, `random_state=42`). This is the same split used during model evaluation in Steps 3–4.

**Error statistics (test set only):** n = 114,485 pixels | Mean error = −0.087 °C | **RMSE = 1.607 °C** | Within ±1 °C: 49.5% | Within ±2 °C: 80.4%

> **Note on RMSE versions:** The test-set RMSE of 1.607 °C is consistent with the ~1.55–1.85 °C range reported during model evaluation and is the correct headline figure for model accuracy assessment. The all-rows RMSE of 1.216 °C (train + test combined) is lower because the model naturally fits training data more closely and should not be used as a model performance metric.

**Interpretation (based on direct visual inspection of the image):** The map shows the 35 held-out spatial blocks as distinct rectangular tiles against a black background (unplotted training-set area). Within the test blocks, errors are predominantly near-neutral (grey), indicating the model generalises well across spatially separated regions. The most prominent structure is the **southwest test block cluster** (lat 18.44–18.48 °N), which shows a mix of strong red patches (under-prediction of up to +4–5 °C in the hottest built-up surfaces) and blue patches (over-prediction in vegetated and cooler-slope margins). The northern blocks (lat 18.57–18.62 °N) show a moderate blue bias, consistent with the model slightly over-estimating temperatures in the peri-urban fringe where training data from the dense city core dominates. The spatial block structure of errors is clearly visible, confirming that the held-out evaluation captures genuine generalisation performance rather than interpolation within already-seen neighbourhoods.
