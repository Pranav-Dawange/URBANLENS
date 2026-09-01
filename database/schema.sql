-- =============================================================================
-- UrbanLensAI — Urban Heat Island Digital Twin for Pune, India
-- Database Schema (SQLite)
-- =============================================================================
-- Purpose:
--   This schema backs the UrbanLensAI platform, storing geospatial pixel-level
--   observations, ML model predictions, SHAP explanations, scenario simulations,
--   and derived urban heat-island hotspot rankings for the Pune metropolitan
--   region.
--
-- Dataset origin:
--   UrbanLensAI_Pune_Dataset_Benchmarked.csv
--   555,939 30 m-resolution raster pixels covering Pune district,
--   derived from Landsat-8 OLI/TIRS, SRTM DEM, ESA CCI Land Cover,
--   and WorldPop population grids. All benchmark checks passed (NDVI/NDBI/NDWI
--   within theoretical bounds, LST 26.4-48.8 degC, Elevation 523-1118 m,
--   Population corrected with factor 12.922 to match PMC published figures).
--
-- Spatial reference: WGS-84 (EPSG:4326)
-- =============================================================================

-- SQLite requires this pragma to be re-issued per connection.
-- It enforces referential integrity on every foreign key constraint below.
PRAGMA foreign_keys = ON;


-- =============================================================================
-- TABLE: locations
-- =============================================================================
-- Stores the raw, per-pixel geospatial observations that form the foundation
-- of every downstream analysis.  Each row corresponds to one 30 m x 30 m
-- raster cell.
--
-- Design decisions:
--   * longitude / latitude are stored as IEEE-754 REAL (64-bit) to preserve
--     the full precision of the original GeoTIFF coordinates.
--   * landcover stores the raw ESA CCI integer class code (10, 20, 30, ..., 80)
--     rather than a normalised lookup table so that the value is immediately
--     interpretable by domain scientists without an extra JOIN.
--   * population stores Population_corrected (not Population_raw) as per the
--     benchmark report; raw pixel counts are ~13x inflated due to reprojection
--     artefacts and are corrected via linear rescaling to match the PMC
--     published district total of 3,650,000.
--   * actual_lst is nullable: it will be NULL for any pixel where the thermal
--     band was obscured by cloud, cloud-shadow, or sensor saturation.
-- =============================================================================
CREATE TABLE IF NOT EXISTS locations (
    id          INTEGER PRIMARY KEY,         -- Surrogate key; row index from CSV
    longitude   REAL    NOT NULL,            -- WGS-84 decimal degrees (E)
    latitude    REAL    NOT NULL,            -- WGS-84 decimal degrees (N)
    ndvi        REAL,                        -- Normalised Difference Vegetation Index [-1, 1]
    ndbi        REAL,                        -- Normalised Difference Built-up Index  [-1, 1]
    ndwi        REAL,                        -- Normalised Difference Water Index     [-1, 1]
    elevation   REAL,                        -- SRTM elevation in metres (523-1118 m range in Pune)
    slope       REAL,                        -- Terrain slope in degrees (derived from SRTM DEM)
    population  REAL,                        -- WorldPop population density (Population_corrected)
    landcover   INTEGER,                     -- ESA CCI Land Cover class code (10/20/30/40/50/60/80)
    actual_lst  REAL                         -- Landsat-8 Land Surface Temperature in degC (nullable)
);


-- =============================================================================
-- TABLE: predictions
-- =============================================================================
-- Stores the output of the trained Random Forest model
-- (urbanlens_rf_deploy_model.pkl, sklearn 1.6.1, n_estimators=100,
-- max_depth=15, max_features=0.6, min_samples_leaf=5, random_state=42).
--
-- Design decisions:
--   * No surrogate primary key: the combination of location_id and
--     model_version is the logical key.  Multiple model versions can coexist
--     in the same table to support longitudinal comparison and model drift
--     monitoring.
--   * predicted_lst is NOT NULL -- a row should only be inserted after a
--     successful model inference call.
--   * created_at uses TIMESTAMP (stored as TEXT in SQLite type affinity
--     system) in ISO-8601 format; set at insert time via datetime('now').
-- =============================================================================
CREATE TABLE IF NOT EXISTS predictions (
    location_id   INTEGER NOT NULL,          -- FK -> locations.id
    predicted_lst REAL    NOT NULL,          -- RF model output: predicted LST in degC
    model_version TEXT,                      -- e.g. 'urbanlens_rf_v1' for audit trail
    created_at    TIMESTAMP,                 -- ISO-8601 timestamp of inference run

    FOREIGN KEY (location_id) REFERENCES locations (id)
);


-- =============================================================================
-- TABLE: explanations
-- =============================================================================
-- Stores SHAP (SHapley Additive exPlanations) outputs for each predicted pixel,
-- generated by the pre-computed TreeExplainer stored in
-- urbanlens_shap_explainer.pkl.
--
-- Design decisions:
--   * top_contributors is stored as a JSON text blob (array of objects with
--     keys "feature" and "contribution") rather than being normalised into a
--     separate wide or tall table.  This avoids a schema explosion for 25
--     features and keeps read latency low for the dashboard SHAP chart.
--     The simulation_module.py already returns this exact structure.
--   * base_value is the SHAP base value (mean model output over training set,
--     approximately 37.88 degC for this dataset) stored per row to support
--     future model versions with different base values.
-- =============================================================================
CREATE TABLE IF NOT EXISTS explanations (
    location_id      INTEGER NOT NULL,       -- FK -> locations.id
    base_value       REAL,                   -- SHAP expected value E[f(x)] in degC
    top_contributors TEXT,                   -- JSON: [{"feature": str, "contribution": float}, ...]
    created_at       TIMESTAMP,              -- ISO-8601 timestamp

    FOREIGN KEY (location_id) REFERENCES locations (id)
);


-- =============================================================================
-- TABLE: simulations
-- =============================================================================
-- Stores the results of "what-if" scenario simulations run through
-- simulate_scenario() in models/simulation_module.py.
--
-- A simulation applies a user-defined perturbation to one or more features of
-- a baseline pixel (e.g. "increase NDVI by 0.2 to simulate urban greening")
-- and records the predicted temperature change (change_c).
--
-- Design decisions:
--   * location_id is NULLABLE.  Simulations may be run on hypothetical
--     synthetic pixels (e.g. policy-scenario prototypes) that do not correspond
--     to any row in locations.  When location_id IS NULL, the simulation is
--     considered synthetic / ad-hoc.
--   * changes_applied is a JSON text blob matching the "changes_applied" key
--     already returned by simulate_scenario(), e.g.
--     {"NDVI": 0.6, "LC_30": 0, "LC_50": 1}
--   * baseline_lst and simulated_lst are both stored so that downstream
--     analytics can compute deltas independently of the stored change_c value
--     (which equals simulated_lst minus baseline_lst, rounded to 2 d.p.).
-- =============================================================================
CREATE TABLE IF NOT EXISTS simulations (
    id              INTEGER PRIMARY KEY,     -- Surrogate key for each simulation run
    location_id     INTEGER,                 -- FK -> locations.id  (nullable for synthetic runs)
    changes_applied TEXT    NOT NULL,        -- JSON: feature perturbations applied
    baseline_lst    REAL,                    -- Model prediction on unmodified input (degC)
    simulated_lst   REAL,                    -- Model prediction after perturbation (degC)
    change_c        REAL,                    -- simulated_lst minus baseline_lst (degC)
    created_at      TIMESTAMP,              -- ISO-8601 timestamp of simulation run

    FOREIGN KEY (location_id) REFERENCES locations (id)
);


-- =============================================================================
-- TABLE: hotspots
-- =============================================================================
-- Stores the ranked Urban Heat Island (UHI) hotspot list derived from the
-- predictions table.  Each row represents a pixel classified as a hotspot
-- based on its predicted LST rank within the study area.
--
-- Design decisions:
--   * rank stores the ordinal position (1 = hottest) within the set of pixels
--     computed at a given timestamp.  Storing rank explicitly avoids
--     recomputing ORDER BY predicted_lst DESC on every dashboard load.
--   * computed_at acts as a snapshot key: when predictions are refreshed
--     (e.g. for a new Landsat acquisition), a new batch of hotspot rows can
--     be inserted without deleting old ones, preserving a temporal history of
--     UHI evolution across acquisition dates.
--   * No surrogate primary key: (location_id, computed_at) is the natural
--     compound key; a unique constraint is omitted to keep bulk inserts
--     simple, trusting the application layer to manage snapshot timestamps.
-- =============================================================================
CREATE TABLE IF NOT EXISTS hotspots (
    location_id   INTEGER NOT NULL,          -- FK -> locations.id
    predicted_lst REAL,                      -- Copied from predictions for fast lookup
    rank          INTEGER,                   -- Ordinal rank (1 = highest predicted LST)
    computed_at   TIMESTAMP,                 -- Snapshot timestamp for this ranking run

    FOREIGN KEY (location_id) REFERENCES locations (id)
);


-- =============================================================================
-- INDEXES
-- =============================================================================

-- Index: idx_locations_lon_lat
-- Supports spatial bounding-box queries of the form:
--   WHERE longitude BETWEEN ? AND ? AND latitude BETWEEN ? AND ?
-- Used by the dashboard map to fetch pixels for the current viewport and by
-- the neighbourhood-feature computation during database population.
-- A composite (longitude, latitude) index covers the most common spatial
-- filter pattern in SQLite without requiring the R*Tree extension.
CREATE INDEX IF NOT EXISTS idx_locations_lon_lat
    ON locations (longitude, latitude);

-- Index: idx_predictions_predicted_lst
-- Supports ORDER BY predicted_lst DESC queries used when computing the
-- hotspot ranking and when generating percentile statistics for the
-- dashboard temperature distribution histogram.
CREATE INDEX IF NOT EXISTS idx_predictions_predicted_lst
    ON predictions (predicted_lst);

-- Index: idx_hotspots_predicted_lst
-- Supports fast retrieval of the top-N hottest pixels:
--   SELECT * FROM hotspots ORDER BY predicted_lst DESC LIMIT 50;
-- Kept separate from the predictions index because hotspots is a
-- materialised subset queried independently (e.g. for the heatmap
-- overlay layer and the hotspot leaderboard widget on the dashboard).
CREATE INDEX IF NOT EXISTS idx_hotspots_predicted_lst
    ON hotspots (predicted_lst);
