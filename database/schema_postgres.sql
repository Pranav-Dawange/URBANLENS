-- =============================================================================
-- UrbanLensAI — Urban Heat Island Digital Twin for Pune, India
-- Database Schema (PostgreSQL / Supabase)
-- =============================================================================
-- Run this entire file once in the Supabase SQL Editor
-- (supabase.com → your project → SQL Editor → New query → paste → Run).
--
-- What this script does:
--   1. Enables the PostGIS extension (pre-installed on Supabase, zero cost).
--   2. Creates all 5 application tables with correct PostgreSQL types.
--   3. Adds a BEFORE INSERT trigger on locations that auto-computes the
--      PostGIS GEOMETRY column (geom) from longitude/latitude.
--   4. Creates a GIST spatial index on geom for sub-5 ms KNN nearest-
--      neighbour queries at 555,939 rows.
--   5. Creates three PostgreSQL functions exposed as Supabase RPC endpoints:
--        nearest_location   — PostGIS KNN lookup
--        get_neighbours     — k nearest neighbours for feature engineering
--        get_hotspots_ranked— ROW_NUMBER window-fn hotspot ranking
--
-- Idempotent: safe to run more than once (IF NOT EXISTS / OR REPLACE).
-- =============================================================================


-- =============================================================================
-- STEP 1 — PostGIS extension
-- =============================================================================
CREATE EXTENSION IF NOT EXISTS postgis;


-- =============================================================================
-- STEP 2 — Tables
-- =============================================================================

-- ---------------------------------------------------------------------------
-- locations
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS locations (
    id          BIGINT           PRIMARY KEY,         -- CSV row index (0-based)
    longitude   DOUBLE PRECISION NOT NULL,            -- WGS-84 decimal degrees E
    latitude    DOUBLE PRECISION NOT NULL,            -- WGS-84 decimal degrees N
    ndvi        DOUBLE PRECISION,                     -- [-1, 1]
    ndbi        DOUBLE PRECISION,                     -- [-1, 1]
    ndwi        DOUBLE PRECISION,                     -- [-1, 1]
    elevation   DOUBLE PRECISION,                     -- SRTM metres
    slope       DOUBLE PRECISION,                     -- degrees
    population  DOUBLE PRECISION,                     -- Population_corrected
    landcover   INTEGER,                              -- ESA CCI class code
    actual_lst  DOUBLE PRECISION,                     -- Landsat-8 LST degC (nullable)
    geom        GEOMETRY(POINT, 4326)                 -- auto-set by trigger below
);

-- Trigger function: compute geom on every INSERT / UPDATE
CREATE OR REPLACE FUNCTION _set_location_geom()
RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    NEW.geom = ST_SetSRID(ST_MakePoint(NEW.longitude, NEW.latitude), 4326);
    RETURN NEW;
END;
$$;

-- Attach trigger (drop first so it's idempotent)
DROP TRIGGER IF EXISTS trg_set_location_geom ON locations;
CREATE TRIGGER trg_set_location_geom
    BEFORE INSERT OR UPDATE ON locations
    FOR EACH ROW EXECUTE FUNCTION _set_location_geom();

-- Spatial index (GIST) — enables KNN operator <->
CREATE INDEX IF NOT EXISTS idx_locations_geom
    ON locations USING GIST (geom);

-- Regular composite index for bounding-box range queries
CREATE INDEX IF NOT EXISTS idx_locations_lon_lat
    ON locations (longitude, latitude);


-- ---------------------------------------------------------------------------
-- predictions
-- ---------------------------------------------------------------------------
-- PRIMARY KEY on location_id: one cached prediction per location row.
-- Multiple model versions are tracked via model_version TEXT.
CREATE TABLE IF NOT EXISTS predictions (
    location_id   BIGINT           NOT NULL PRIMARY KEY
                                   REFERENCES locations (id),
    predicted_lst DOUBLE PRECISION NOT NULL,
    model_version TEXT,
    created_at    TIMESTAMPTZ      DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_predictions_predicted_lst
    ON predictions (predicted_lst DESC);


-- ---------------------------------------------------------------------------
-- explanations
-- ---------------------------------------------------------------------------
-- JSONB for top_contributors: parsed natively, supports -> / @> operators.
CREATE TABLE IF NOT EXISTS explanations (
    location_id      BIGINT           NOT NULL PRIMARY KEY
                                      REFERENCES locations (id),
    base_value       DOUBLE PRECISION,
    top_contributors JSONB,                           -- [{feature, contribution}, ...]
    created_at       TIMESTAMPTZ      DEFAULT NOW()
);


-- ---------------------------------------------------------------------------
-- simulations
-- ---------------------------------------------------------------------------
-- location_id is nullable: synthetic/hypothetical scenarios have no DB pixel.
CREATE TABLE IF NOT EXISTS simulations (
    id              BIGINT  GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    location_id     BIGINT  REFERENCES locations (id),   -- nullable
    changes_applied JSONB   NOT NULL,
    baseline_lst    DOUBLE PRECISION,
    simulated_lst   DOUBLE PRECISION,
    change_c        DOUBLE PRECISION,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);


-- ---------------------------------------------------------------------------
-- hotspots
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS hotspots (
    location_id   BIGINT           NOT NULL REFERENCES locations (id),
    predicted_lst DOUBLE PRECISION,
    rank          INTEGER,
    computed_at   TIMESTAMPTZ      DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_hotspots_predicted_lst
    ON hotspots (predicted_lst DESC);


-- =============================================================================
-- STEP 3 — RPC functions (callable via supabase.rpc('name', params))
-- =============================================================================

-- ---------------------------------------------------------------------------
-- nearest_location(query_lon, query_lat)
-- Returns the single closest stored pixel to the query coordinates.
-- Uses the GIST index via the KNN <-> operator: O(log n) at 555k rows.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION nearest_location(query_lon float8, query_lat float8)
RETURNS TABLE (
    id          bigint,
    longitude   float8,
    latitude    float8,
    ndvi        float8,
    ndbi        float8,
    ndwi        float8,
    elevation   float8,
    slope       float8,
    population  float8,
    landcover   int,
    actual_lst  float8
)
LANGUAGE SQL STABLE AS $$
    SELECT id, longitude, latitude, ndvi, ndbi, ndwi,
           elevation, slope, population, landcover, actual_lst
    FROM   locations
    ORDER  BY geom <-> ST_SetSRID(ST_MakePoint(query_lon, query_lat), 4326)
    LIMIT  1;
$$;


-- ---------------------------------------------------------------------------
-- get_neighbours(query_lon, query_lat, k)
-- Returns k nearest neighbours for feature engineering in db_utils._build_feature_row.
-- k defaults to 46 (16 neighbours + 30 buffer for Haversine re-ranking in Python).
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION get_neighbours(
    query_lon float8,
    query_lat float8,
    k         int DEFAULT 46
)
RETURNS TABLE (
    ndvi       float8,
    ndbi       float8,
    ndwi       float8,
    population float8,
    longitude  float8,
    latitude   float8
)
LANGUAGE SQL STABLE AS $$
    SELECT ndvi, ndbi, ndwi, population, longitude, latitude
    FROM   locations
    ORDER  BY geom <-> ST_SetSRID(ST_MakePoint(query_lon, query_lat), 4326)
    LIMIT  k;
$$;


-- ---------------------------------------------------------------------------
-- get_hotspots_ranked(limit_n)
-- Top-N hotspots with ROW_NUMBER() window function.
-- Joins predictions → locations so the caller gets coordinates + temperatures.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION get_hotspots_ranked(limit_n int DEFAULT 20)
RETURNS TABLE (
    location_id   bigint,
    longitude     float8,
    latitude      float8,
    ndvi          float8,
    ndbi          float8,
    ndwi          float8,
    elevation     float8,
    landcover     int,
    predicted_lst float8,
    actual_lst    float8,
    rank          bigint
)
LANGUAGE SQL STABLE AS $$
    SELECT l.id,
           l.longitude,
           l.latitude,
           l.ndvi,
           l.ndbi,
           l.ndwi,
           l.elevation,
           l.landcover,
           p.predicted_lst,
           l.actual_lst,
           ROW_NUMBER() OVER (ORDER BY p.predicted_lst DESC) AS rank
    FROM   predictions p
    JOIN   locations   l ON l.id = p.location_id
    ORDER  BY p.predicted_lst DESC
    LIMIT  limit_n;
$$;


-- =============================================================================
-- Verification query (run after populate to confirm counts)
-- =============================================================================
-- SELECT
--     (SELECT COUNT(*) FROM locations)    AS locations,
--     (SELECT COUNT(*) FROM predictions)  AS predictions,
--     (SELECT COUNT(*) FROM explanations) AS explanations,
--     (SELECT COUNT(*) FROM simulations)  AS simulations,
--     (SELECT COUNT(*) FROM hotspots)     AS hotspots;
