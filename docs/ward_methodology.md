# Ward-Level Heat Vulnerability Priority Score — Methodology

**UrbanLensAI Planner View**  
Document version: 1.0 | Dataset: Landsat-8, SRTM, ESA CCI, WorldPop (Pune, India)

---

## 1. Ward Boundary Data Source

| Item | Detail |
|------|--------|
| **Source** | [DataMeet Pune Wards](https://github.com/datameet/Pune_wards) — community-maintained open civic data repository |
| **File** | `GeoData/pune-admin-wards.geojson` |
| **Direct URL** | `https://raw.githubusercontent.com/datameet/Pune_wards/master/GeoData/pune-admin-wards.geojson` |
| **Local copy** | `data/pune-admin-wards.geojson` (committed to this repository for reproducibility) |
| **Format** | GeoJSON FeatureCollection, WGS-84 (EPSG:4326) |
| **Ward count** | 15 PMC administrative wards |
| **Data provenance** | Boundaries are derived from Pune Municipal Corporation (PMC) official administrative ward delineations and made available by DataMeet, an open data community (datameet.org). |
| **Access date** | 2026-09-06 |

### Ward Names

| # | Ward ID | Ward Name |
|---|---------|-----------|
| 1 | admin-ward-01-aundh | Admin Ward 01 Aundh |
| 2 | admin-ward-02-ghole-road | Admin Ward 02 Ghole Road |
| 3 | admin-ward-03-kothrud-karveroad | Admin Ward 03 Kothrud Karveroad |
| 4 | admin-ward-04-warje-karvenagar | Admin Ward 04 Warje Karvenagar |
| 5 | admin-ward-05-dhole-patil-rd | Admin Ward 05 Dhole Patil Rd |
| 6 | admin-ward-06-yerawda-sangamwadi | Admin Ward 06 Yerawda - Sangamwadi |
| 7 | admin-ward-07-nagar-road | Admin Ward 07 Nagar Road |
| 8 | admin-ward-08-kasbavishramb | Admin Ward 08 KasbaVishrambaugwada |
| 9 | admin-ward-09-tilak-road | Admin Ward 09 Tilak Road |
| 10 | admin-ward-10-sahakarnagar | Admin Ward 10 Sahakarnagar |
| 11 | admin-ward-11-bibwewadi | Admin Ward 11 Bibwewadi |
| 12 | admin-ward-12-bhavani-peth | Admin Ward 12 Bhavani Peth |
| 13 | admin-ward-13-hadapsar | Admin Ward 13 Hadapsar |
| 14 | admin-ward-14-dhankawadi | Admin Ward 14 Dhankawadi |
| 15 | admin-ward-15-kondhwa-wanavdi | Admin Ward 15 Kondhwa Wanavdi |

---

## 2. Spatial Join Method

Each of the 555,939 30m-resolution pixel locations (longitude, latitude) in the `locations` table is assigned to the PMC administrative ward whose polygon contains it, using:

```python
gpd.sjoin(points_gdf, wards_gdf, how="left", predicate="within")
```

- **Library:** GeoPandas (spatial join) + Shapely (geometry)
- **Predicate:** `"within"` — a pixel is assigned to a ward if and only if its centroid point falls strictly within the ward polygon
- **Unmatched pixels:** Points that fall outside all ward polygons (e.g., on a boundary edge or just outside the PMC area) are excluded from aggregation. These are a small minority (typically < 1% of pixels) due to the finite precision of the GeoJSON boundaries.

---

## 3. Ward-Level Aggregate Fields

| Field | Description | Source |
|-------|-------------|--------|
| `mean_predicted_lst` | Mean of all pixels' Random Forest predicted Land Surface Temperature (°C) | `predictions.predicted_lst` |
| `max_predicted_lst` | Maximum predicted LST (°C) — the hottest single pixel | `predictions.predicted_lst` |
| `mean_ndvi` | Mean NDVI (Normalised Difference Vegetation Index, range [-1,1]; higher = more vegetation) | `locations.ndvi` |
| `mean_ndbi` | Mean NDBI (Normalised Difference Built-up Index, range [-1,1]; higher = more built-up) | `locations.ndbi` |
| `mean_population` | Mean WorldPop population density (corrected to PMC 3.65M total) | `locations.population` |
| `pixel_count` | Number of 30m pixels whose centroid falls within the ward | Spatial join count |
| `low_confidence` | `TRUE` if `pixel_count < 50` — aggregates may be unreliable for very small or edge wards | Derived |

---

## 4. Environmental Heat-Vulnerability Priority Score

### Formula

```
priority_score = 0.40 × norm(mean_predicted_lst)
              + 0.35 × norm(1 − mean_ndvi)
              + 0.25 × norm(mean_population)
```

where `norm(x) = (x − min_x) / (max_x − min_x)` applied **across all wards** (min-max normalisation).

**Score range:** [0, 1] — higher score indicates greater recommended priority for green-infrastructure investment.

### Weight Rationale

| Component | Weight | Reasoning |
|-----------|--------|-----------|
| `mean_predicted_lst` | **40%** | Land Surface Temperature is the primary outcome being managed. Wards with higher mean predicted surface temperature are directly more heat-stressed and most urgently need cooling intervention. LST is the central variable in UrbanLensAI's Random Forest model (trained R² = 0.85+). |
| `1 − mean_ndvi` (vegetation deficit) | **35%** | NDVI is the primary *actionable lever* available to city planners. Green infrastructure (urban trees, parks, green roofs) directly raises NDVI and lowers LST. Wards with low vegetation cover are both most thermally vulnerable and most improvable through targeted greening. The inversion (1 − NDVI) means low-green wards score high. |
| `mean_population` | **25%** | Heat risk is a function of both physical conditions and the number of people exposed. A ward with the same LST and NDVI conditions as another but twice the population density has twice the public-health impact. Population amplifies the human consequence of thermal stress. |

### Normalisation

Min-max normalisation is applied across all 15 wards so that scores are directly comparable. The ward with the highest mean LST receives a normalised LST component of 1.0; the ward with the lowest receives 0.0. The same applies to vegetation deficit and population components.

---

## 5. Reliability Flag

Wards with `pixel_count < 50` are flagged as `low_confidence = TRUE`. This threshold was chosen because:
- A 30m pixel covers 900 m². Fifty pixels = 45,000 m² = 4.5 hectares — below this, the sample is unlikely to represent the full diversity of land-cover conditions within the ward.
- Ward boundaries in the GeoJSON may slightly under-capture very small or irregularly shaped wards, so a low pixel count may also indicate a boundary mismatch rather than a truly small ward.

Low-confidence wards are returned in API responses but callers should display a warning to planner users.

---

## 6. Limitations

> **Important:** This score reflects **environmental heat and vegetation conditions only.** It does not incorporate infrastructure, road quality, or other development indicators, as this data was not available for this project.

Specifically, the `priority_score` does **NOT** account for:
- Road quality, density, or accessibility
- Infrastructure condition (drainage, building age, etc.)
- Economic deprivation or social vulnerability indices
- Healthcare facility proximity
- Historical land use change

### Spatial Coverage Limitation
Ward-level aggregation covers **~53% of the study area** (293,806 out of 555,939 modeled pixels). The remaining ~47% of pixels fall outside the official 15 PMC administrative ward polygons provided by DataMeet. The overarching dataset uses a rectangular bounding box around Pune which inherently includes surrounding non-PMC peripheral regions (like PCMC limits, cantonment areas, and rural fringes) that are not covered by PMC ward boundaries. These unassigned pixels are excluded from the ward-level summary calculations, but remain fully available for point-level and hotspot analysis via the `/predict` and `/hotspots` endpoints.

**Interpretation:** The score should be used as a **first-pass screening tool** to identify wards where heat, low vegetation, and population exposure converge. It is not a comprehensive urban development or social vulnerability index. Planners should complement this score with ground-truth surveys and additional socioeconomic data before making investment decisions.

Additionally, the PMC administrative ward boundaries in the DataMeet GeoJSON reflect the ward delineation at the time the dataset was published. Ward boundaries are occasionally revised by PMC; users should verify against the current PMC ward map for the latest boundaries.

---

## 7. Reproducibility

To rebuild the `ward_summary` table from scratch:

```bash
# From the project root
python database/build_ward_summary.py
```

This script will:
1. Load the local GeoJSON from `data/pune-admin-wards.geojson`
2. Fetch all `locations` and `predictions` rows from Supabase (batched, ~5-10 min)
3. Perform the spatial join
4. Compute aggregates and priority scores
5. Upsert into the `ward_summary` Supabase table

**Dependencies:** `geopandas`, `shapely`, `pandas`, `numpy`, `supabase-py`, `python-dotenv`  
**Supabase credentials:** `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` in `.env`
