-- =============================================================================
-- UrbanLensAI — Add get_map_sample RPC for stripe-free map data sampling
-- =============================================================================
-- Run this in the Supabase SQL Editor to add the get_map_sample function.
--
-- PURPOSE
-- -------
-- The previous /map-data endpoint fetched rows per geographic cell using
-- PostgREST bounding-box queries, but PostgREST returns rows ordered by the
-- (longitude, latitude) composite index with a 1,000-row page cap. Within
-- each cell, all returned rows cluster at the cell's minimum longitude (raster
-- scan order), so the subsequent downsampling reproduced visible banding.
--
-- This function fixes that by performing ORDER BY random() LIMIT n_per_cell
-- server-side within each grid cell, guaranteeing a genuinely uniform spatial
-- sample from every cell. The result is returned as a flat list to the caller.
--
-- PERFORMANCE
-- -----------
-- Uses the existing idx_locations_lon_lat composite index for cell range scans.
-- Each cell's random() sort is over at most ~6,400 rows (80x80 at 30m resolution)
-- which is fast. The entire function runs in a single server-side query.
--
-- PARAMETERS
-- ----------
-- lon_min, lon_max  : longitude bounding box (WGS-84)
-- lat_min, lat_max  : latitude bounding box (WGS-84)
-- lon_blocks        : number of longitudinal grid columns (default 15)
-- lat_blocks        : number of latitudinal grid rows (default 15)
-- n_per_cell        : max points per grid cell (target_points / (lon_blocks * lat_blocks))
-- =============================================================================

CREATE OR REPLACE FUNCTION get_map_sample(
    lon_min    float8 DEFAULT 73.73,
    lon_max    float8 DEFAULT 74.28,
    lat_min    float8 DEFAULT 18.32,
    lat_max    float8 DEFAULT 18.63,
    lon_blocks int    DEFAULT 15,
    lat_blocks int    DEFAULT 15,
    n_per_cell int    DEFAULT 49
)
RETURNS TABLE (
    location_id bigint,
    lon         float8,
    lat         float8,
    predicted_lst float8
)
LANGUAGE plpgsql STABLE AS $$
DECLARE
    lon_step float8;
    lat_step float8;
    lon_lo   float8;
    lon_hi   float8;
    lat_lo   float8;
    lat_hi   float8;
    li       int;
    lj       int;
BEGIN
    lon_step := (lon_max - lon_min) / lon_blocks;
    lat_step := (lat_max - lat_min) / lat_blocks;

    FOR li IN 0 .. lon_blocks - 1 LOOP
        lon_lo := lon_min + li * lon_step;
        lon_hi := lon_lo + lon_step;

        FOR lj IN 0 .. lat_blocks - 1 LOOP
            lat_lo := lat_min + lj * lat_step;
            lat_hi := lat_lo + lat_step;

            RETURN QUERY
                SELECT
                    l.id        AS location_id,
                    l.longitude AS lon,
                    l.latitude  AS lat,
                    p.predicted_lst
                FROM   locations l
                JOIN   predictions p ON p.location_id = l.id
                WHERE  l.longitude >= lon_lo
                  AND  l.longitude <  lon_hi
                  AND  l.latitude  >= lat_lo
                  AND  l.latitude  <  lat_hi
                ORDER BY random()
                LIMIT  n_per_cell;
        END LOOP;
    END LOOP;
END;
$$;

-- Grant access to authenticated and anonymous roles (needed for supabase-py)
GRANT EXECUTE ON FUNCTION get_map_sample(float8,float8,float8,float8,int,int,int)
    TO authenticated, anon, service_role;

-- Verification query -- should return roughly lon_blocks * lat_blocks * n_per_cell rows
-- (less for cells outside Pune's actual extent):
-- SELECT COUNT(*) FROM get_map_sample(73.73, 74.28, 18.32, 18.63, 15, 15, 49);
