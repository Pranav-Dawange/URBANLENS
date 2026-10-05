/**
 * src/api/api.ts
 * ==============
 * Centralised API module for UrbanLensAI frontend.
 * ALL backend calls go through this file — the base URL is read once from
 * the VITE_API_BASE_URL env variable so it is configurable in one place.
 *
 * Endpoint reference (backend/main.py):
 *   GET  /health                      → { status, model, uptime_s }
 *   GET  /nearest?lon=&lat=           → { location_id, longitude, latitude, … }
 *   GET  /predict/{location_id}       → { location_id, predicted_lst, model_version, … }
 *   GET  /explain/{location_id}       → { location_id, shap_available, top_contributors: [{feature, contribution}] }
 *   POST /simulate                    → { baseline_LST_C, simulated_LST_C, change_C, changes }
 *   GET  /hotspots                    → [{ location_id, longitude, latitude, predicted_lst, rank }]
 *   POST /chat                        → { response, tool_call_trace, agent_iterations, tools_called, location, total_latency_s }
 *   GET  /wards                       → [{ ward_id, ward_name, mean_predicted_lst, … }]
 *   GET  /wards/{ward_id}             → single ward object
 *   GET  /wards/live-temperature      → { wards: […], … }
 *   GET  /buildings-3d?limit=N        → GeoJSON FeatureCollection of enriched buildings
 *   GET  /wards/locate?lon=&lat=      → { found, ward_id?, ward_name? } — point-in-polygon lookup
 */

import axios from 'axios';

// ─── Base client ─────────────────────────────────────────────────────────────
const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000';

export const apiClient = axios.create({
  baseURL: BASE_URL,
  timeout: 60_000, // generous — /chat with Ollama can take ~30s
  headers: { 'Content-Type': 'application/json' },
});

// ─── Types (aligned with backend Pydantic schemas / raw dicts) ───────────────

export interface HealthResponse {
  status: string;
  model?: string;
  uptime_s?: number;
}

export interface NearestLocation {
  location_id: number;
  longitude: number;
  latitude: number;
  ndvi: number;
  ndbi: number;
  ndwi: number;
  elevation: number;
  slope: number;
  population: number;
  landcover: number;
  actual_lst: number | null;
}

export interface Prediction {
  location_id: number;
  predicted_lst: number;
  model_version: string;
  from_cache?: boolean;
}

export interface ShapContributor {
  feature: string;
  contribution: number;
}

export interface Explanation {
  location_id: number;
  shap_available: boolean;
  base_value: number;
  top_contributors: ShapContributor[];
  from_cache?: boolean;
}

export interface SimulationRequest {
  location_id: number;
  changes: Record<string, number>;
}

export interface SimulationResult {
  baseline_LST_C: number;
  simulated_LST_C: number;
  change_C: number;
  /** Delta changes that were applied (keyed by feature name, e.g. "NDVI") */
  changes: Record<string, number>;
  disclaimer?: string;
  top_contributors_after_change?: { feature: string; contribution: number }[];
}

export interface Hotspot {
  location_id: number;
  longitude: number;
  latitude: number;
  predicted_lst: number;
  rank: number;
}

export interface ChatRequest {
  message: string;
  lon: number;
  lat: number;
}

export interface ToolCallTrace {
  step: number;
  iteration: number;
  tool: string;
  args: Record<string, unknown>;
  result: unknown;
  latency_s: number;
}

export interface ChatResponse {
  response: string;
  tool_call_trace: ToolCallTrace[];
  agent_iterations: number;
  tools_called: string[];
  location: { lon: number; lat: number; location_id: number };
  total_latency_s: number;
}

export interface Ward {
  ward_id: string;
  ward_name: string;
  mean_predicted_lst: number;
  max_predicted_lst: number;
  mean_ndvi: number;
  mean_ndbi: number;
  mean_population: number;
  pixel_count: number;
  priority_score: number;
  low_confidence: boolean;
  computed_at: string;
  /** Pre-computed centroid coordinates (populated by add_ward_centroids.py). */
  centroid_lat?: number;
  centroid_lon?: number;
}


export interface WardLiveTemp extends Ward {
  live_air_temperature_c: number | null;
  mean_predicted_lst_c: number;
  live_temp_from_cache: boolean;
}

export interface LiveTempResponse {
  wards: WardLiveTemp[];
  ward_count: number;
  data_sources: Record<string, unknown>;
  note: string;
  generated_at_utc: string;
  total_latency_s: number;
}

// ─── API functions ────────────────────────────────────────────────────────────

/** Connectivity check — falls back to GET /hotspots if no /health endpoint */
export async function getHealth(): Promise<HealthResponse> {
  try {
    const res = await apiClient.get<HealthResponse>('/health');
    return res.data;
  } catch {
    await apiClient.get('/hotspots', { timeout: 5000 });
    return { status: 'ok' };
  }
}

export async function getNearest(lon: number, lat: number): Promise<NearestLocation> {
  const res = await apiClient.get<NearestLocation>('/nearest', { params: { lon, lat } });
  return res.data;
}

export async function getPrediction(locationId: number): Promise<Prediction> {
  const res = await apiClient.get<Prediction>(`/predict/${locationId}`);
  return res.data;
}

export async function getExplanation(locationId: number): Promise<Explanation> {
  const res = await apiClient.get<Explanation>(`/explain/${locationId}`);
  return res.data;
}

export async function simulate(payload: SimulationRequest): Promise<SimulationResult> {
  const res = await apiClient.post<SimulationResult>('/simulate', payload);
  return res.data;
}

export async function getHotspots(): Promise<Hotspot[]> {
  const res = await apiClient.get<Hotspot[]>('/hotspots');
  return res.data;
}

export async function postChat(payload: ChatRequest): Promise<ChatResponse> {
  const res = await apiClient.post<ChatResponse>('/chat', payload, {
    timeout: 120_000, // 120s — backend Ollama timeout is 90s; give extra headroom
  });
  return res.data;
}

export async function getWards(): Promise<Ward[]> {
  const res = await apiClient.get<Ward[]>('/wards');
  return res.data;
}

export async function getWard(wardId: string): Promise<Ward> {
  const res = await apiClient.get<Ward>(`/wards/${wardId}`);
  return res.data;
}

export async function getWardsLiveTemp(): Promise<LiveTempResponse> {
  const res = await apiClient.get<LiveTempResponse>('/wards/live-temperature');
  return res.data;
}

// ─── Ward locate (point-in-polygon) ──────────────────────────────────────────

/**
 * Response from GET /wards/locate.
 * Reuses the same 15 PMC ward boundaries as the build_ward_summary.py pipeline.
 */
export type WardLocateResponse =
  | { found: true;  ward_id: string; ward_name: string }
  | { found: false; message: string };

/**
 * Given a WGS-84 lon/lat, return the PMC ward that contains that point.
 * If the point falls outside all 15 ward polygons (~53-59% of grid points do,
 * a known coverage limitation), `found` will be false.
 */
export async function locateWard(lon: number, lat: number): Promise<WardLocateResponse> {
  const res = await apiClient.get<WardLocateResponse>('/wards/locate', {
    params: { lon, lat },
  });
  return res.data;
}

// ─── Map data ─────────────────────────────────────────────────────────────────

export interface MapPoint {
  location_id: number;
  lon: number;
  lat: number;
  lst: number;
}

export interface MapDataResponse {
  points: MapPoint[];
  count: number;
  target: number;
  lst_min: number;
  lst_max: number;
  lst_mean: number;
  note: string;
}

/**
 * Fetch a spatially-uniform downsampled set of LST prediction points.
 * @param targetPoints Approximate number of points (1,000–50,000). Default 11,000.
 */
export async function getMapData(targetPoints = 11_000): Promise<MapDataResponse> {
  const res = await apiClient.get<MapDataResponse>('/map-data', {
    params: { target_points: targetPoints },
    timeout: 60_000,
  });
  return res.data;
}

// ─── Ward GeoJSON ─────────────────────────────────────────────────────────────

export interface WardProperties {
  name: string;
  ward_id: string;
  mean_predicted_lst: number | null;
  max_predicted_lst: number | null;
  mean_ndvi: number | null;
  mean_ndbi: number | null;
  mean_population: number | null;
  priority_score: number | null;
  pixel_count: number | null;
}

/** Fetch the ward boundary GeoJSON enriched with ward summary statistics. */
export async function getWardsGeoJson(): Promise<GeoJSON.FeatureCollection<GeoJSON.Geometry, WardProperties>> {
  // Allow 60s — the backend builds the enriched GeoJSON on first cold load
  // from Supabase which can take 20-30s on a cold start. Subsequent calls
  // are served from the backend's in-memory cache and take ~2s.
  const res = await apiClient.get('/wards/geojson', { timeout: 60_000 });
  return res.data;
}

// ─── Buildings 3D ─────────────────────────────────────────────────────────────

export interface BuildingProperties {
  osm_id: number;
  building: string | null;
  name: string | null;
  predicted_lst: number;
  ndvi: number;
  ndbi: number;
  population: number;
  landcover: number;
  dist_to_grid_m: number;
  centroid_lon: number;
  centroid_lat: number;
}

export interface Buildings3DResponse {
  type: 'FeatureCollection';
  features: GeoJSON.Feature<GeoJSON.Geometry, BuildingProperties>[];
  count: number;
  total: number;
  lst_min: number;
  lst_max: number;
  lst_mean: number;
  note: string;
}

/**
 * Fetch spatially-sampled enriched building footprints for the 3D viewer.
 * @param limit Max buildings to return (default 30,000, max 100,000)
 */
export async function getBuildings3D(limit = 30_000): Promise<Buildings3DResponse> {
  const res = await apiClient.get<Buildings3DResponse>('/buildings-3d', {
    params: { limit },
    timeout: 120_000, // first load parses 225k-feature GeoJSON; allow 2 min
  });
  return res.data;
}
