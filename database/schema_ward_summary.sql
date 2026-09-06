-- =============================================================================
-- UrbanLensAI — Planner View: Ward-Level Heat Vulnerability Summary
-- Table: ward_summary
-- =============================================================================
-- Purpose:
--   Stores pre-computed, ward-level aggregates of pixel-level predictions
--   from the 'locations' and 'predictions' tables.  Each row summarises
--   one PMC administrative ward's environmental heat conditions.
--
-- Data source for ward boundaries:
--   DataMeet Pune Wards repository (GitHub: datameet/Pune_wards)
--   File: GeoData/pune-admin-wards.geojson
--   License: Open civic data (PMC administrative boundaries)
--
-- Population method:
--   Spatial join (GeoPandas gpd.sjoin, predicate="within") assigns each
--   of the 555,939 30m-resolution pixel locations to its enclosing PMC
--   administrative ward.  Pixels that fall outside all ward polygons
--   (boundary edge effects) are excluded from aggregation.
--
-- Priority score formula:
--   priority_score = 0.40 * norm(mean_predicted_lst)
--                  + 0.35 * norm(1 - mean_ndvi)
--                  + 0.25 * norm(mean_population)
--   where norm() = min-max normalisation across all wards.
--   Score range: [0, 1] — higher = greater need for green-infrastructure
--   investment based on heat exposure and population vulnerability.
--
-- Limitations:
--   This score reflects ONLY environmental heat, vegetation coverage, and
--   population exposure.  It does NOT incorporate roads, infrastructure
--   quality, economic indicators, or other development factors, as that
--   data was not available for this project.
--
-- Run this SQL in the Supabase SQL editor before executing build_ward_summary.py.
-- =============================================================================

CREATE TABLE IF NOT EXISTS ward_summary (
    -- Unique identifier — slugified ward name (e.g. 'admin-ward-01-aundh')
    ward_id              TEXT        PRIMARY KEY,

    -- Human-readable ward name from the GeoJSON 'name' property
    -- e.g. 'Admin Ward 01 Aundh'
    ward_name            TEXT        NOT NULL,

    -- Mean predicted LST (°C) across all pixels in this ward.
    -- Source: predictions.predicted_lst joined with locations.
    mean_predicted_lst   REAL,

    -- Maximum predicted LST (°C) — the hottest single pixel in the ward.
    max_predicted_lst    REAL,

    -- Mean NDVI — Normalised Difference Vegetation Index.
    -- Range [-1, 1]; higher = more vegetation cover.
    -- Source: locations.ndvi
    mean_ndvi            REAL,

    -- Mean NDBI — Normalised Difference Built-up Index.
    -- Range [-1, 1]; higher = more built-up / impervious surfaces.
    -- Source: locations.ndbi
    mean_ndbi            REAL,

    -- Mean population density (WorldPop, corrected to PMC 3.65M total).
    -- Source: locations.population
    mean_population      REAL,

    -- Number of 30m-resolution pixels whose centroid falls within this ward.
    -- Used to assess aggregation reliability:
    --   pixel_count < 50 → low_confidence = TRUE (ward is very small or
    --   the spatial join captured few pixels due to boundary effects).
    pixel_count          INTEGER,

    -- Environmental heat-vulnerability priority score ∈ [0, 1].
    -- Formula: 0.40 * norm(mean_predicted_lst)
    --        + 0.35 * norm(1 - mean_ndvi)
    --        + 0.25 * norm(mean_population)
    -- Higher score = greater recommended priority for green-infrastructure
    -- investment (based on heat, vegetation deficit, and population exposure).
    -- Does NOT reflect roads, infrastructure, or economic factors.
    priority_score       REAL,

    -- TRUE if pixel_count < 50, indicating this ward's aggregates are
    -- based on few pixels and should be interpreted with caution.
    low_confidence       BOOLEAN     DEFAULT FALSE,

    -- ISO-8601 UTC timestamp when this summary was last computed.
    computed_at          TIMESTAMP
);

-- Index for fast priority-ranked lookups (the primary Planner View query)
CREATE INDEX IF NOT EXISTS idx_ward_summary_priority
    ON ward_summary (priority_score DESC);
