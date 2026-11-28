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
 *
 * Real-Time endpoints (new – additive):
 *   GET  /predict/realtime/{id}       → { predicted_lst, predicted_lst_realtime, lst_adjustment_c, live_atmosphere, live_satellite }
 *   GET  /hotspots/realtime?limit=N   → re-ranked hotspots with live atmospheric adjustment
 *   GET  /wards/air-quality           → { mean_pm25_ugm3, aqi_category, stations: […] }
 *   GET  /satellite/ndvi?lat=&lon=    → { ndvi, ndbi, scene_date, primary_source }
 *   GET  /satellite/modis-stats       → { mean_ndvi, mean_evi, pixel_count, scene_date }
 *   WS   /ws/live-map                 → streams hotspot_update events every 60s
 *   POST /realtime/cache/invalidate   → clears all real-time caches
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
  prediction_std?: number;
  confidence_class?: 'High' | 'Medium' | 'Low' | string;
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
  /** Uncertainty in change (+- std in deg C) */
  change_std_C?: number;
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

// ─── Budget Optimizer ─────────────────────────────────────────────────────────

export interface BudgetIntervention {
  key: string;
  unit: string;
  unit_cost_cr: number;
}

export interface BudgetWard {
  ward_id: string;
  ward_name: string;
  priority_rank: number;
  priority_score: number;
  total_population: number;
  vulnerable_population: number;
  area_ha: number;
  baseline_lst_c: number;
  caps_cr: {
    urban_forestry: number;
    cool_roofs: number;
    cool_pavements: number;
    water_mist: number;
    green_transit: number;
    [key: string]: number;
  };
}

export interface BudgetCatalog {
  interventions: BudgetIntervention[];
  modes: {
    equity: string;
    vulnerable: string;
    utilitarian: string;
    cooling: string;
    [key: string]: string;
  };
  wards: BudgetWard[];
  max_useful_budget_cr: number;
}

export interface SolveBudgetRequest {
  total_budget_cr: number;
  optimization_mode: 'equity' | 'vulnerable' | 'utilitarian' | 'cooling';
  equity_floor_pct?: number;
  top_priority_wards?: number;
  ward_inclusion?: string[];
  intervention_weights?: Record<string, number>;
  max_share_pct?: number | null;
}

export interface BudgetSummary {
  optimization_mode: string;
  objective: string;
  total_budget_requested_cr: number;
  total_budget_allocated_cr: number;
  unallocated_cr: number;
  wards_funded: number;
  city_average_cooling_c: number;
  total_person_degrees_relieved: number;
  vulnerable_person_degrees_relieved: number;
  cost_per_person_degree_inr: number | null;
  share_to_top_priority_wards_pct: number;
  equity_floor_pct: number;
  top_funded_ward: string | null;
  intervention_mix_cr: Record<string, number>;
}

export interface WardInvestment {
  cost_cr: number;
  units_ha?: number;
  units_10k_sqm?: number;
  units_km?: number;
  units_nodes?: number;
  units_shelters?: number;
  [key: string]: number | undefined;
}

export interface WardAllocation {
  ward_id: string;
  ward_name: string;
  priority_rank: number;
  allocated_budget_cr: number;
  cooling_achieved_c: number;
  baseline_lst_c: number;
  post_intervention_lst_c: number;
  person_degrees_relieved: number;
  vulnerable_person_degrees_relieved: number;
  investments: Record<string, WardInvestment>;
}

export interface BudgetOptimizationModel {
  type: string;
  reference?: string;
  disclaimer?: string;
  test_mae_c?: number;
  test_r2?: number;
}

export interface SolveBudgetResponse {
  summary: BudgetSummary;
  ward_allocations: WardAllocation[];
  model: BudgetOptimizationModel;
}

/**
 * Fetch the Budget Optimizer catalog containing wards, interventions, unit costs, and caps.
 */
export async function getBudgetCatalog(): Promise<BudgetCatalog> {
  const res = await apiClient.get<BudgetCatalog>('/api/budget-optimizer/catalog');
  return res.data;
}

/**
 * Solve for optimal municipal budget allocation across wards and interventions.
 */
export async function solveBudgetOptimization(
  body: SolveBudgetRequest,
  signal?: AbortSignal
): Promise<SolveBudgetResponse> {
  const res = await apiClient.post<SolveBudgetResponse>('/api/budget-optimizer/solve', body, {
    signal,
  });
  return res.data;
}

// ─── Model Reliability Map Types & Endpoints ─────────────────────────────────

export interface ReliabilityCell {
  cell_lat: number;
  cell_lon: number;
  mean_residual: number;
  mean_abs_error: number;
  mean_std: number;
  confidence_class: 'High' | 'Medium' | 'Low' | string;
  pixel_count: number;
}

export interface ReliabilityMapResponse {
  cell_size_meters: number;
  total_cells: number;
  cells: ReliabilityCell[];
}

export interface ReliabilityThresholds {
  metric: string;
  unit: string;
  high_threshold: number;
  medium_threshold: number;
  min_std?: number;
  max_std?: number;
  mean_std?: number;
  median_std?: number;
}

export interface ReliabilityTertile {
  class: 'High' | 'Medium' | 'Low' | string;
  threshold_label: string;
  min_std?: number;
  max_std?: number;
  mean_std: number;
  mean_abs_error: number;
  pixel_count?: number;
  pct_pixels: number;
}

export interface ReliabilitySummary {
  dataset_total_pixels: number;
  oof_rmse: number;
  oof_mae: number;
  pct_within_1c: number;
  pct_within_2c: number;
  spearman_correlation: number;
  spearman_pvalue: number;
  confidence_thresholds: ReliabilityThresholds;
  tertiles: ReliabilityTertile[];
  model_config?: Record<string, unknown>;
  computed_at?: string;
}

export interface WardReliability {
  ward_id: string;
  ward_name?: string;
  pixel_count: number;
  mean_abs_error: number;
  mean_uncertainty: number;
  reliability_class: 'High' | 'Medium' | 'Low' | string;
}

/**
 * Fetch overall out-of-fold validation metrics and confidence thresholds.
 */
export async function getReliabilitySummary(): Promise<ReliabilitySummary> {
  const res = await apiClient.get<ReliabilitySummary>('/reliability/summary');
  return res.data;
}

/**
 * Fetch ~150m aggregated grid cells for the Leaflet Model Reliability Map.
 */
export async function getReliabilityMap(cell: number = 150): Promise<ReliabilityMapResponse> {
  const res = await apiClient.get<ReliabilityMapResponse>(`/reliability/map?cell=${cell}`);
  return res.data;
}

/**
 * Fetch reliability metrics for all 15 PMC wards.
 */
export async function getAllWardReliabilities(): Promise<{ total_wards: number; wards: WardReliability[] }> {
  const res = await apiClient.get<{ total_wards: number; wards: WardReliability[] }>('/reliability/wards');
  return res.data;
}

/**
 * Fetch reliability metrics for a specific ward.
 */
export async function getWardReliability(wardId: string): Promise<WardReliability> {
  const res = await apiClient.get<WardReliability>(`/reliability/ward/${wardId}`);
  return res.data;
}


// =============================================================================
// REAL-TIME TYPES & ENDPOINTS  (additive – nothing above changed)
// =============================================================================

// ─── Types ───────────────────────────────────────────────────────────────────

export interface LiveAtmosphere {
  air_temp_c: number | null;
  humidity_pct: number | null;
  wind_speed_kmh: number | null;
  precipitation_mm: number | null;
  radiation_wm2: number | null;
  precip_prob_pct: number | null;
  from_cache: boolean;
  fetched_at_utc: string;
  source: string;
}

export interface LiveSatellite {
  ndvi: number | null;
  ndbi: number | null;
  evi: number | null;
  scene_date: string | null;
  primary_source: string;
  from_cache: boolean;
}

export interface RealtimePrediction {
  location_id: number;
  /** Original static RF prediction – unchanged */
  predicted_lst: number;
  model_version: string;
  confidence_class: string;
  prediction_std: number;
  /** Static prediction + live atmospheric adjustment */
  predicted_lst_realtime: number;
  /** How much atmosphere adjusted the prediction (°C) */
  lst_adjustment_c: number;
  live_atmosphere: LiveAtmosphere;
  live_satellite: LiveSatellite;
  total_latency_s: number;
  data_note: string;
}

export interface RealtimeHotspot extends Hotspot {
  predicted_lst_realtime: number;
  lst_adjustment_c: number;
  rank_realtime: number;
  atmosphere_source: string;
}

export interface AirQualityReading {
  value: number;
  unit: string;
}

export interface AirQualityStation {
  station_id: number;
  station_name: string;
  latitude: number | null;
  longitude: number | null;
  readings: Record<string, AirQualityReading>;
}

export interface AirQualityResponse {
  city: string;
  station_count: number;
  mean_pm25_ugm3: number | null;
  mean_pm10_ugm3: number | null;
  mean_no2_ugm3: number | null;
  aqi_category: string;
  aqi_color: string;
  stations: AirQualityStation[];
  fetched_at_utc: string;
  source: string;
  from_cache: boolean;
  total_latency_s?: number;
}

export interface SatelliteNDVI {
  ndvi: number | null;
  ndbi: number | null;
  evi?: number | null;
  scene_date: string | null;
  primary_source: string;
  from_cache: boolean;
  total_latency_s?: number;
}

export interface ModisStats {
  mean_ndvi: number | null;
  max_ndvi: number | null;
  min_ndvi: number | null;
  mean_evi: number | null;
  pixel_count: number;
  scene_date: string;
  resolution_m: number;
  source: string;
  tiles_used: string[];
  fetched_at_utc: string;
}

// ─── API functions ────────────────────────────────────────────────────────────

/**
 * Get real-time enhanced prediction for a location.
 * Includes live atmospheric adjustment + satellite NDVI/NDBI.
 */
export async function getRealtimePrediction(locationId: number): Promise<RealtimePrediction> {
  const res = await apiClient.get<RealtimePrediction>(`/predict/realtime/${locationId}`);
  return res.data;
}

/**
 * Get real-time re-ranked hotspots using today's atmospheric conditions.
 */
export async function getRealtimeHotspots(limit = 20): Promise<RealtimeHotspot[]> {
  const res = await apiClient.get<RealtimeHotspot[]>(`/hotspots/realtime?limit=${limit}`);
  return res.data;
}

/**
 * Get real-time air quality for Pune (OpenAQ v3).
 */
export async function getWardsAirQuality(): Promise<AirQualityResponse> {
  const res = await apiClient.get<AirQualityResponse>('/wards/air-quality');
  return res.data;
}

/**
 * Get latest satellite NDVI/NDBI for a geographic point.
 * Sentinel-2 primary, MODIS fallback.
 */
export async function getSatelliteNDVI(lat: number, lon: number): Promise<SatelliteNDVI> {
  const res = await apiClient.get<SatelliteNDVI>(`/satellite/ndvi?lat=${lat}&lon=${lon}`);
  return res.data;
}

/**
 * Get MODIS city-wide vegetation statistics for the full Pune PMC region.
 */
export async function getModisStats(): Promise<ModisStats> {
  const res = await apiClient.get<ModisStats>('/satellite/modis-stats');
  return res.data;
}

/**
 * Flush all real-time caches (useful for testing / forced refresh).
 */
export async function invalidateRealtimeCaches(): Promise<{ message: string }> {
  const res = await apiClient.post<{ message: string }>('/realtime/cache/invalidate');
  return res.data;
}
