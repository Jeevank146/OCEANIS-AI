/**
 * OCEANIS API Service Layer
 * Typed client for backend communication with FastAPI backend.
 * Base URL is configurable via VITE_API_BASE_URL.
 */

export const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/+$/, '');
export const DEFAULT_REQUEST_TIMEOUT_MS = Number(import.meta.env.VITE_API_TIMEOUT_MS) || 25000;

let _accessTokenGetter: (() => Promise<string | null>) | null = null;

export function setAccessTokenGetter(getter: (() => Promise<string | null>) | null): void {
  _accessTokenGetter = getter;
}

async function authFetch(
  url: string,
  init: RequestInit = {},
  timeoutMs: number = DEFAULT_REQUEST_TIMEOUT_MS
): Promise<Response> {
  const headers = new Headers(init.headers);
  if (url.startsWith(API_BASE_URL) && _accessTokenGetter) {
    const token = await _accessTokenGetter();
    if (token) {
      headers.set('Authorization', `Bearer ${token}`);
    }
  }

  const controller = new AbortController();
  let timedOut = false;
  const externalSignal = init.signal;

  const onExternalAbort = () => {
    controller.abort();
  };

  if (externalSignal) {
    if (externalSignal.aborted) {
      const cancelErr = new Error('Request cancelled by user.');
      cancelErr.name = 'AbortError';
      throw cancelErr;
    }
    externalSignal.addEventListener('abort', onExternalAbort, { once: true });
  }

  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  let response: Response;
  try {
    response = await fetch(url, { ...init, headers, signal: controller.signal });
  } catch (err: any) {
    if (timedOut) {
      const timeoutErr = new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s. Please try again.`);
      timeoutErr.name = 'TimeoutError';
      throw timeoutErr;
    }
    if (err?.name === 'AbortError') {
      const cancelErr = new Error('Request cancelled by user.');
      cancelErr.name = 'AbortError';
      throw cancelErr;
    }
    throw err;
  } finally {
    clearTimeout(timer);
    if (externalSignal) {
      externalSignal.removeEventListener('abort', onExternalAbort);
    }
  }

  if (response.status === 401) {
    throw new Error('Authentication required or session expired (401). Please sign in again.');
  }
  if (response.status === 403) {
    throw new Error('Insufficient permissions for this action (403).');
  }
  if (response.status === 429) {
    const retryAfter = response.headers.get('Retry-After');
    throw new Error(
      retryAfter
        ? `Rate limit exceeded (429). Please retry after ${retryAfter}s.`
        : 'Rate limit exceeded (429). Please retry shortly.'
    );
  }
  if (response.status === 503) {
    throw new Error('Service temporarily unavailable (503). Please try again shortly.');
  }
  return response;
}

export interface LocationEntity {
  name?: string;
  latitude?: number;
  longitude?: number;
  is_port?: boolean;
  port_name?: string;
}

export interface LocationCandidate {
  id: string;
  name: string;
  display_name: string;
  city?: string | null;
  state?: string | null;
  country?: string;
  latitude: number;
  longitude: number;
  is_coastal: boolean;
  is_marine: boolean;
  distance_to_coast_km: number;
  place_type: string;
  nearest_port?: string | null;
  marine_context?: string | null;
}

export interface LocationValidationResult {
  status: 'VALID_COASTAL' | 'VALID_MARINE' | 'INLAND' | 'UNRESOLVED';
  is_coastal: boolean;
  is_marine: boolean;
  location_name: string;
  display_name: string;
  city?: string | null;
  state?: string | null;
  country?: string;
  latitude?: number | null;
  longitude?: number | null;
  distance_to_coast_km?: number | null;
  nearest_port?: string | null;
  marine_context?: string | null;
  reason: string;
  coordinates_formatted?: string | null;
}

export interface LocationSearchResponse {
  query: string;
  total_results: number;
  results: LocationCandidate[];
}

export interface LocationSuggestionsResponse {
  suggestions: LocationCandidate[];
}

export interface DynamicMarineConditionsData {
  availability_status: 'AVAILABLE' | 'UNAVAILABLE' | 'INLAND_BLOCKED' | 'PROVIDER_DOWN';
  is_coastal: boolean;
  location_name: string;
  latitude: number;
  longitude: number;
  message?: string | null;
  sea_state?: string | null;
  wave_height_m?: number | null;
  wave_period_s?: number | null;
  wave_direction_deg?: number | null;
  swell_height_m?: number | null;
  wind_wave_height_m?: number | null;
  wind_speed_kmh?: number | null;
  wind_speed_kts?: number | null;
  wind_direction_deg?: number | null;
  wind_direction_cardinal?: string | null;
  sea_surface_temperature_c?: number | null;
  ocean_current_velocity_kmh?: number | null;
  ocean_current_speed_kts?: number | null;
  ocean_current_direction_deg?: number | null;
  visibility_km?: number | null;
  chlorophyll_a_mg_m3?: number | null;
  ocean_colour?: string | null;
  risk_level?: 'LOW' | 'MODERATE' | 'HIGH' | 'CRITICAL' | null;
  safety_status?: 'CLEAR' | 'CAUTION' | 'WARNING' | 'BLOCKED' | null;
  source?: string | null;
  data_type?: string | null;
  freshness?: string | null;
  retrieved_at?: string | null;
}

export interface MarineConditionData {
  location: string;
  seaState: string;
  waveHeight: number | null;
  waveHeightUnit: string;
  windSpeed: number | null;
  windDirection: string | null;
  windUnit: string;
  sst: number | null;
  sstUnit: string;
  currentSpeed: number | null;
  currentDirection: string | null;
  currentUnit: string;
  visibility: number | null;
  visibilityUnit: string;
  timestamp: string;
  source: string | null;
  dataType: string | null;
  freshness: string | null;
  isAvailable?: boolean;
  isInland?: boolean;
  message?: string;
}

export interface ExtractedEntity {
  entity_type: string;
  value: string;
  raw_text?: string;
  confidence?: number;
}

export interface ParsedQuery {
  original_query: string;
  language: string;
  input_mode: string;
  intent: string;
  location?: LocationEntity;
  destination_location?: LocationEntity;
  comparison_locations?: LocationEntity[];
  datetime_context?: string;
  target_date?: string;
  target_time?: string;
  target_species?: string;
  vessel_type?: string;
  operation_type?: string;
  is_comparison?: boolean;
  is_follow_up?: boolean;
  entities?: ExtractedEntity[];
  orchestrator_query?: string;
}

export interface FusedEvidenceItem {
  factor: string;
  value: any;
  unit?: string;
  source: string;
  severity: string;
  data_type: string;
  observation_time?: string;
  originating_agent?: string;
}

export interface OrchestrationResponseData {
  query_id?: string;
  intent: string;
  selected_agents: string[];
  decision: string;
  recommendation?: string;
  risk_level: string;
  safety_status: string;
  confidence: string;
  freshness: string;
  execution_summary?: string;
}

export interface LLMTelemetryData {
  llm_provider: string;
  model: string;
  latency_ms: number;
  success: boolean;
  fallback_used: boolean;
  validation_passed: boolean;
  prompt_injection_detected: boolean;
  fallback_reason?: string | null;
}

export interface ConversationResponseData {
  conversation_id: string;
  language: string;
  input_mode: string;
  parsed_query: ParsedQuery;
  orchestration: OrchestrationResponseData;
  response: string;
  safety_status: string;
  risk_level: string;
  confidence: string;
  freshness: string;
  evidence: FusedEvidenceItem[];
  warnings: string[];
  final_decision?: Record<string, any>;
  key_reasons?: string[];
  agents_consulted?: string[];
  agents_not_consulted?: string[];
  telemetry?: LLMTelemetryData;
  generated_at: string;
}

export interface SafetyAlertItem {
  id: string;
  category: 'Cyclone' | 'High Waves' | 'Strong Winds' | 'Lightning' | 'Restricted Zone' | 'Marine Advisory';
  title: string;
  severity: 'NORMAL' | 'ADVISORY' | 'WARNING' | 'CRITICAL';
  location: string;
  issuedTime: string;
  validUntil: string;
  source: string;
  status: string;
  description: string;
}

export interface DomainConnectivityStatus {
  weather: boolean;
  marineConditions: boolean;
  earthObservation: boolean;
  safetyAlerts: boolean;
  geospatialData: boolean;
  backendOnline: boolean;
}

export interface WhatIfScenarioResult {
  timeSlot: string;
  waveHeight: number;
  windSpeed: number;
  riskLevel: 'LOW' | 'MODERATE' | 'HIGH' | 'CRITICAL';
  safetyStatus: 'CLEAR' | 'CAUTION' | 'WARNING' | 'BLOCKED';
  confidence: string;
  recommendation: string;
}

/**
 * Send natural language / voice query to Conversational Orchestrator API
 */
export async function sendConversationQuery(
  message: string,
  conversationId?: string,
  language?: string,
  inputMode?: string
): Promise<ConversationResponseData> {
  const payload: Record<string, any> = { message };
  if (conversationId) payload.conversation_id = conversationId;
  if (language) payload.language = language;
  if (inputMode) payload.input_mode = inputMode;

  const response = await authFetch(`${API_BASE_URL}/api/v1/conversation/query`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Accept': 'application/json',
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(`OCEANIS API error (${response.status}): ${errorText}`);
  }

  return response.json();
}

/**
 * Check backend domain connectivity status
 */
export async function checkDomainConnectivity(): Promise<DomainConnectivityStatus> {
  const status: DomainConnectivityStatus = {
    weather: false,
    marineConditions: false,
    earthObservation: false,
    safetyAlerts: false,
    geospatialData: false,
    backendOnline: false,
  };

  try {
    const healthCheck = await fetch(`${API_BASE_URL}/api/v1/health`, {
      method: 'GET',
      headers: { 'Accept': 'application/json' },
    });
    if (healthCheck.ok) {
      status.backendOnline = true;
      status.weather = true;
      status.marineConditions = true;
      status.earthObservation = true;
      status.safetyAlerts = true;
      status.geospatialData = true;
    }
  } catch {
    status.backendOnline = false;
  }

  return status;
}

/**
 * Fetch dynamic coordinate-based marine conditions from backend
 */
export async function fetchDynamicMarineConditions(
  latitude: number,
  longitude: number,
  locationName?: string
): Promise<DynamicMarineConditionsData> {
  const url = `${API_BASE_URL}/api/v1/marine/conditions-dynamic?latitude=${latitude}&longitude=${longitude}&location_name=${encodeURIComponent(
    locationName || ''
  )}`;

  const response = await fetch(url, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });

  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`Marine telemetry failed (${response.status}): ${errText}`);
  }

  return response.json();
}

/**
 * Fetch live marine conditions for a specific location and coordinates.
 * Connects to live backend coordinate endpoint with explicit unavailable states.
 */
export async function fetchLiveMarineConditions(
  locationName: string,
  lat?: number,
  lon?: number
): Promise<MarineConditionData> {
  const nowStr = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const finiteOrNull = (val?: number | null): number | null =>
    typeof val === 'number' && Number.isFinite(val) ? val : null;

  if (typeof lat === 'number' && typeof lon === 'number') {
    try {
      const dynamicData = await fetchDynamicMarineConditions(lat, lon, locationName);

      if (dynamicData.availability_status === 'INLAND_BLOCKED') {
        return {
          location: locationName,
          seaState: 'Inland / No Sea',
          waveHeight: null,
          waveHeightUnit: 'm',
          windSpeed: null,
          windDirection: null,
          windUnit: 'km/h',
          sst: null,
          sstUnit: '°C',
          currentSpeed: null,
          currentDirection: null,
          currentUnit: 'kts',
          visibility: null,
          visibilityUnit: 'km',
          timestamp: nowStr,
          source: dynamicData.source || 'OCEANIS PostGIS & Coastal Boundaries',
          dataType: dynamicData.data_type ?? null,
          freshness: dynamicData.freshness ?? 'INLAND BLOCKED',
          isAvailable: false,
          isInland: true,
          message: dynamicData.message || '⚠️ No seashore or marine area found at this location.',
        };
      }

      if (dynamicData.availability_status === 'AVAILABLE') {
        const currentDirDeg = finiteOrNull(dynamicData.ocean_current_direction_deg);
        return {
          location: dynamicData.location_name || locationName,
          seaState: dynamicData.sea_state || 'Unavailable',
          waveHeight: finiteOrNull(dynamicData.wave_height_m),
          waveHeightUnit: 'm',
          windSpeed: finiteOrNull(dynamicData.wind_speed_kmh),
          windDirection: dynamicData.wind_direction_cardinal || null,
          windUnit: 'km/h',
          sst: finiteOrNull(dynamicData.sea_surface_temperature_c),
          sstUnit: '°C',
          currentSpeed: finiteOrNull(dynamicData.ocean_current_speed_kts),
          currentDirection: currentDirDeg !== null ? `${Math.round(currentDirDeg)}°` : null,
          currentUnit: 'kts',
          visibility: finiteOrNull(dynamicData.visibility_km),
          visibilityUnit: 'km',
          timestamp: dynamicData.retrieved_at
            ? new Date(dynamicData.retrieved_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
            : nowStr,
          source: dynamicData.source ?? null,
          dataType: dynamicData.data_type ?? null,
          freshness: dynamicData.freshness ?? null,
          isAvailable: true,
          isInland: false,
        };
      }

      return {
        location: locationName,
        seaState: 'Data Unavailable',
        waveHeight: null,
        waveHeightUnit: 'm',
        windSpeed: null,
        windDirection: null,
        windUnit: 'km/h',
        sst: null,
        sstUnit: '°C',
        currentSpeed: null,
        currentDirection: null,
        currentUnit: 'kts',
        visibility: null,
        visibilityUnit: 'km',
        timestamp: nowStr,
        source: dynamicData.source ?? null,
        dataType: dynamicData.data_type ?? null,
        freshness: dynamicData.freshness ?? null,
        isAvailable: false,
        isInland: false,
        message: dynamicData.message || 'Marine location detected, but this data source currently has no available data for this area.',
      };
    } catch (err) {
      console.warn('Dynamic marine endpoint error for', locationName, err);
    }
  }

  return {
    location: locationName,
    seaState: 'Unavailable',
    waveHeight: null,
    waveHeightUnit: 'm',
    windSpeed: null,
    windDirection: null,
    windUnit: 'km/h',
    sst: null,
    sstUnit: '°C',
    currentSpeed: null,
    currentDirection: null,
    currentUnit: 'kts',
    visibility: null,
    visibilityUnit: 'km',
    timestamp: nowStr,
    source: null,
    dataType: null,
    freshness: null,
    isAvailable: false,
    isInland: false,
    message: 'Live marine telemetry is currently unavailable for this location.',
  };
}

/**
 * Fetch active safety and marine alerts from real backend Disaster & Safety API
 */
export async function fetchSafetyAlerts(
  locationName: string,
  latitude?: number,
  longitude?: number,
  radiusKm: number = 150
): Promise<SafetyAlertItem[]> {
  try {
    const params = new URLSearchParams({ active_only: 'true', radius_km: radiusKm.toString() });
    if (typeof latitude === 'number' && typeof longitude === 'number') {
      params.set('latitude', latitude.toString());
      params.set('longitude', longitude.toString());
    }
    const response = await fetch(`${API_BASE_URL}/api/v1/disaster/alerts?${params.toString()}`, {
      method: 'GET',
      headers: { Accept: 'application/json' },
    });
    if (!response.ok) {
      return [];
    }
    const rawAlerts: any[] = await response.json();
    if (!Array.isArray(rawAlerts) || rawAlerts.length === 0) {
      return [];
    }
    return rawAlerts.map((alert) => {
      const rawType = (alert.alert_type || '').toUpperCase();
      let category: SafetyAlertItem['category'] = 'Marine Advisory';
      if (rawType.includes('CYCLONE')) category = 'Cyclone';
      else if (rawType.includes('WAVE') || rawType.includes('SWELL')) category = 'High Waves';
      else if (rawType.includes('WIND') || rawType.includes('GALE')) category = 'Strong Winds';
      else if (rawType.includes('RESTRICTED')) category = 'Restricted Zone';

      const rawSev = (alert.severity || '').toUpperCase();
      let severity: SafetyAlertItem['severity'] = 'ADVISORY';
      if (rawSev === 'CRITICAL') severity = 'CRITICAL';
      else if (rawSev === 'WARNING') severity = 'WARNING';
      else if (rawSev === 'INFO' || rawSev === 'NORMAL') severity = 'NORMAL';

      return {
        id: alert.alert_id || `alert-${alert.id}`,
        category,
        title: alert.title || 'Marine Advisory',
        severity,
        location:
          alert.distance_km !== null && alert.distance_km !== undefined
            ? `${locationName || 'Coastal Sector'} (${Number(alert.distance_km).toFixed(1)} km)`
            : locationName || 'Coastal Sector',
        issuedTime: alert.issued_at ? new Date(alert.issued_at).toLocaleString() : 'Active',
        validUntil: alert.effective_until ? new Date(alert.effective_until).toLocaleString() : 'Until Further Notice',
        source: alert.source || 'INCOIS',
        status: alert.status || 'ACTIVE',
        description: alert.description || 'Official marine safety alert.',
      };
    });
  } catch (err) {
    console.warn('Failed to fetch active marine alerts:', err);
    return [];
  }
}

/**
 * Search locations, ports, harbours, coastal settlements, or coordinates dynamically
 */
export async function searchLocations(query: string, limit: number = 10): Promise<LocationSearchResponse> {
  const url = `${API_BASE_URL}/api/v1/location/search?query=${encodeURIComponent(query)}&limit=${limit}`;
  const response = await fetch(url, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });

  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(`Location search failed (${response.status}): ${errorText}`);
  }

  return response.json();
}

/**
 * Fetch curated coastal station suggestions
 */
export async function getLocationSuggestions(): Promise<LocationSuggestionsResponse> {
  const url = `${API_BASE_URL}/api/v1/location/suggestions`;
  const response = await fetch(url, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });

  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(`Location suggestions failed (${response.status}): ${errorText}`);
  }

  return response.json();
}

/**
 * Validate a location query or coordinates for coastal/marine status
 */
export async function validateLocation(params: {
  query?: string;
  latitude?: number;
  longitude?: number;
}): Promise<LocationValidationResult> {
  const url = `${API_BASE_URL}/api/v1/location/validate`;
  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
    },
    body: JSON.stringify(params),
  });

  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(`Location validation failed (${response.status}): ${errorText}`);
  }

  return response.json();
}

/**
 * Reverse-geocode latitude and longitude for current location determination
 */
export async function reverseGeocodeLocation(
  latitude: number,
  longitude: number,
  label?: string
): Promise<LocationValidationResult> {
  const url = `${API_BASE_URL}/api/v1/location/reverse-geocode`;
  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
    },
    body: JSON.stringify({ latitude, longitude, label }),
  });

  if (!response.ok) {
    const errorText = await response.text();
    throw new Error(`Reverse geocoding failed (${response.status}): ${errorText}`);
  }

  return response.json();
}

export interface EvidenceItemContract {
  source: string;
  parameter: string;
  value: any;
  unit?: string | null;
  observation_type: 'Observed' | 'Forecast' | 'Official Warning' | 'AI Assessment' | 'Operational Calculation' | string;
  timestamp?: string | null;
  freshness: 'Fresh' | 'Aging' | 'Stale' | 'Unavailable';
  location?: Record<string, any> | null;
  provenance?: Record<string, any> | null;
  agent?: string | null;
  confidence?: number | null;
  quality?: string | null;
  severity?: string | null;
}

export interface AgentResultContract {
  agent_id?: string | null;
  agent_name: string;
  status: 'success' | 'partial' | 'unavailable' | 'error';
  success?: boolean;
  summary: string;
  findings: string[];
  evidence: EvidenceItemContract[];
  confidence: number;
  risk_level?: string | null;
  recommendations?: string[];
  warnings: string[];
  limitations: string[];
  source?: string | null;
  timestamp?: string | null;
  execution_time_ms?: number | null;
}

export interface WhyDecisionBreakdownContract {
  marine_conditions: string[];
  ocean_conditions: string[];
  eo_indicators: string[];
  spatial_constraints: string[];
  safety_warnings: string[];
  operational_factors: string[];
}

export interface ScenarioDetailsContract {
  departure_time?: string | null;
  location_name?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  decision?: string | null;
  confidence_score?: number | null;
  risk_level?: string | null;
  key_conditions?: string[];
}

export interface WhatIfComparisonContract {
  status: string;
  message?: string | null;
  base_scenario?: ScenarioDetailsContract | null;
  what_if_scenario?: ScenarioDetailsContract | null;
  changed_factors: string[];
  decision_difference?: string | null;
  confidence_difference?: number | null;
}

export interface ComparisonLocationDetailContract {
  location_name: string;
  latitude: number;
  longitude: number;
  decision?: string | null;
  confidence: number;
  suitability_score?: number | null;
  key_metrics: Record<string, any>;
  summary: string;
  pros: string[];
  cons: string[];
}

export interface ComparisonResultContract {
  target_locations: ComparisonLocationDetailContract[];
  recommended_location?: string | null;
  comparison_summary: string;
  parameter_matrix: Record<string, Record<string, any>>;
}

export interface FinalDecisionObjectContract {
  query_intent?: 'DECISION' | 'INFORMATION' | 'SAFETY' | 'COMPARISON' | 'WHAT_IF' | 'ROUTE' | 'GENERAL' | string;
  primary_answer?: string | null;
  decision: 'Suitable' | 'Caution' | 'Not Recommended' | 'Insufficient Evidence' | 'Information' | string;
  risk_level?: string;
  summary: string;
  confidence: number;
  confidence_reasons: string[];
  safety_status: string;
  guardrail_actions: string[];
  key_findings: string[];
  supporting_evidence?: string[];
  conflicting_evidence?: string[];
  recommendations?: string[];
  agent_contribution_trace?: Record<string, string>;
  why_decision: WhyDecisionBreakdownContract;
  evidence: EvidenceItemContract[];
  agents_consulted: AgentResultContract[];
  total_agents_available?: number;
  agents_consulted_count?: number;
  freshness_summary: string;
  warnings: string[];
  limitations: string[];
  location?: {
    name?: string;
    latitude?: number;
    longitude?: number;
    is_port?: boolean;
    is_inland?: boolean;
  } | null;
  requested_time?: string | null;
  what_if_comparison?: WhatIfComparisonContract | null;
  comparison_data?: ComparisonResultContract | null;
  entities_extracted?: Record<string, any>;
  execution_duration_ms?: number | null;
  generated_at: string;
}

export interface WhatIfRequestPayload {
  query: string;
  latitude?: number | null;
  longitude?: number | null;
  target_datetime?: string | null;
  what_if_time?: string | null;
  what_if_latitude?: number | null;
  what_if_longitude?: number | null;
  what_if_location_name?: string | null;
}

/**
 * Fetch authoritative structured marine decision from Agent Orchestrator.
 */
export async function getOrchestratorDecision(
  query: string,
  latitude?: number | null,
  longitude?: number | null,
  targetDatetime?: string | null,
  whatIfTime?: string | null,
  whatIfLat?: number | null,
  whatIfLon?: number | null,
  whatIfLocName?: string | null,
  language?: string | null,
  signal?: AbortSignal
): Promise<FinalDecisionObjectContract> {
  const params = new URLSearchParams();
  if (whatIfTime) params.append('what_if_time', whatIfTime);
  if (whatIfLat !== undefined && whatIfLat !== null) params.append('what_if_lat', whatIfLat.toString());
  if (whatIfLon !== undefined && whatIfLon !== null) params.append('what_if_lon', whatIfLon.toString());
  if (whatIfLocName) params.append('what_if_loc_name', whatIfLocName);

  const url = `${API_BASE_URL}/api/v1/orchestrator/decision${params.toString() ? '?' + params.toString() : ''}`;
  const response = await authFetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    signal,
    body: JSON.stringify({
      query,
      latitude: latitude ?? null,
      longitude: longitude ?? null,
      target_datetime: targetDatetime ?? null,
      language: language || 'en',
    }),
  });

  if (!response.ok) {
    const errDetail = await response.text();
    throw new Error(`Orchestrator decision API error (${response.status}): ${errDetail}`);
  }

  return response.json();
}

/**
 * Run standalone What-If scenario comparison.
 */
export async function runWhatIfSimulation(
  payload: WhatIfRequestPayload
): Promise<WhatIfComparisonContract> {
  const response = await fetch(`${API_BASE_URL}/api/v1/orchestrator/what-if`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const errDetail = await response.text();
    throw new Error(`What-If simulation API error (${response.status}): ${errDetail}`);
  }

  return response.json();
}

export interface FishingSuitabilityFactorContract {
  name: string;
  status: string;
  impact: string;
  summary: string;
}

export interface PFZZoneContract {
  id?: string;
  name: string;
  distance?: number;
  bearing?: string;
  score?: number;
  sst?: string;
  sstGrad?: string;
  chlorophyll?: string;
  depth?: string;
  fuelEstimate?: string;
  recommendation?: string;
  latitude?: number;
  longitude?: number;
}

export interface PFZAssessmentContract {
  status: string;
  zones: PFZZoneContract[];
  notes: string;
}

export interface FishingAssessmentContract {
  query: Record<string, any>;
  location: { latitude: number; longitude: number };
  overall_suitability: {
    status: string;
    score?: number | null;
    factors: FishingSuitabilityFactorContract[];
  };
  safety_status: string;
  risk_level: string;
  confidence: {
    level: string;
    reasons: string[];
  };
  key_conditions: Record<string, any>;
  evidence_used: EvidenceItemContract[];
  recommendation: string;
  explanation: string;
  reasons: string[];
  pfz: PFZAssessmentContract;
  marine_conditions?: Record<string, any> | null;
  weather?: Record<string, any> | null;
  earth_observation?: Record<string, any> | null;
  safety: Record<string, any>;
}

export interface FishingQueryPayload {
  latitude: number;
  longitude: number;
  destination_latitude?: number | null;
  destination_longitude?: number | null;
  date?: string | null;
  departure_time?: string | null;
  duration_hours?: number | null;
  vessel_type?: string;
  fishing_method?: string | null;
  target_species?: string | null;
  question?: string | null;
  language?: string;
}

/**
 * Fetch deterministic multi-domain fishing suitability, PFZ status, and environmental conditions
 */
export async function assessFishingOperation(
  payload: FishingQueryPayload
): Promise<FishingAssessmentContract> {
  const response = await fetch(`${API_BASE_URL}/api/v1/agents/fishing/assess`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    const errDetail = await response.text();
    throw new Error(`Fishing assessment API error (${response.status}): ${errDetail}`);
  }

  return response.json();
}

export interface GeoJSONFeature {
  type: 'Feature';
  id?: string | number;
  geometry: {
    type: 'Point' | 'LineString' | 'Polygon' | 'MultiPolygon' | 'MultiLineString';
    coordinates: any;
  };
  properties: Record<string, any>;
}

export interface GeoJSONFeatureCollection {
  type: 'FeatureCollection';
  features: GeoJSONFeature[];
  metadata?: {
    layer?: string;
    feature_count?: number;
    source?: string;
    data_type?: string;
    timestamp?: string;
    generated_at?: string;
    freshness?: string;
    confidence?: string;
    inland_blocked?: boolean;
    message?: string;
    scientific_disclaimer?: string;
    [key: string]: any;
  };
}

/**
 * Fetch real PostGIS or condition-driven GeoJSON FeatureCollection for any LiveOceanMap layer
 */
export async function fetchMapLayerGeoJSON(
  layerId: string,
  latitude: number,
  longitude: number,
  vesselType: string = 'small_boat'
): Promise<GeoJSONFeatureCollection> {
  const params = new URLSearchParams({
    latitude: latitude.toString(),
    longitude: longitude.toString(),
    vessel_type: vesselType,
  });
  const response = await fetch(
    `${API_BASE_URL}/api/v1/geospatial/map-layer/${encodeURIComponent(layerId)}?${params.toString()}`,
    {
      method: 'GET',
      headers: { Accept: 'application/geo+json, application/json' },
    }
  );

  if (!response.ok) {
    const errDetail = await response.text();
    throw new Error(`Geospatial map layer API error (${response.status}): ${errDetail}`);
  }

  return response.json();
}

/**
 * Fetch coastal ports from PostGIS as a GeoJSON FeatureCollection
 */
export async function fetchPortsGeoJSON(
  latitude?: number,
  longitude?: number
): Promise<GeoJSONFeatureCollection> {
  const params = new URLSearchParams({ format: 'geojson' });
  if (latitude !== undefined && longitude !== undefined) {
    params.set('latitude', latitude.toString());
    params.set('longitude', longitude.toString());
  }
  const response = await fetch(`${API_BASE_URL}/api/v1/geospatial/ports?${params.toString()}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`Ports GeoJSON API error (${response.status})`);
  }
  return response.json();
}

// ============================================================================
// P2 REAL FRONTEND <-> BACKEND INTEGRATION TYPED CLIENT ENDPOINTS
// ============================================================================

export interface SystemHealthStatus {
  status: string;
  database: string;
  postgis?: string;
  error?: string;
  detail?: string;
}

export async function fetchSystemStatus(): Promise<SystemHealthStatus> {
  const response = await fetch(`${API_BASE_URL}/api/v1/system/status`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`System status API error (${response.status})`);
  }
  return response.json();
}

export interface ProviderHealthContract {
  name: string;
  category: string;
  authority: string;
  enabled: boolean;
  auth_configured: boolean;
  status: string;
  last_successful_retrieval?: string | null;
  last_failure?: string | null;
  details?: string | null;
}

export async function fetchProviderHealth(): Promise<ProviderHealthContract[]> {
  const response = await fetch(`${API_BASE_URL}/api/v1/data-sources/providers/health`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`Provider health API error (${response.status})`);
  }
  return response.json();
}

export interface DataSourceContract {
  id: number;
  name: string;
  provider: string;
  source_type: string;
  base_url?: string | null;
  description?: string | null;
  is_active: boolean;
  created_at?: string;
  updated_at?: string;
}

export async function fetchRegisteredDataSources(activeOnly: boolean = false): Promise<DataSourceContract[]> {
  const response = await fetch(`${API_BASE_URL}/api/v1/data-sources?active_only=${activeOnly}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`Data sources API error (${response.status})`);
  }
  return response.json();
}

export interface NormalizedMarineRecordContract {
  parameter: string;
  value?: number | null;
  text_value?: string | null;
  unit: string;
  latitude: number;
  longitude: number;
  valid_time: string;
  retrieved_at: string;
  source: string;
  data_type: string;
  freshness_status: string;
  quality_status: string;
  confidence?: number | null;
  raw_identifier?: string | null;
  metadata?: Record<string, any>;
}

export interface MultiSourceMarineResponseContract {
  latitude: number;
  longitude: number;
  location_name?: string | null;
  is_coastal: boolean;
  primary_source?: string | null;
  records: NormalizedMarineRecordContract[];
  provider_statuses: Record<string, string>;
  generated_at: string;
  warnings: string[];
}

export async function fetchMarineIntelligence(
  latitude: number,
  longitude: number,
  locationName?: string
): Promise<MultiSourceMarineResponseContract> {
  const params = new URLSearchParams({
    latitude: latitude.toString(),
    longitude: longitude.toString(),
  });
  if (locationName) {
    params.set('location_name', locationName);
  }
  const response = await fetch(`${API_BASE_URL}/api/v1/marine/intelligence?${params.toString()}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`Marine intelligence API error (${response.status})`);
  }
  return response.json();
}

export async function fetchFishingZonesGeoJSON(
  latitude: number,
  longitude: number,
  vesselType: string = 'small_boat',
  targetSpecies?: string | null
): Promise<GeoJSONFeatureCollection> {
  const params = new URLSearchParams({
    latitude: latitude.toString(),
    longitude: longitude.toString(),
    vessel_type: vesselType,
  });
  if (targetSpecies) {
    params.set('target_species', targetSpecies);
  }
  const response = await fetch(`${API_BASE_URL}/api/v1/geospatial/fishing-zones?${params.toString()}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`Fishing zones GeoJSON API error (${response.status})`);
  }
  return response.json();
}

export interface EarthObservationRecordContract {
  source: string;
  product_type: string;
  observed_at: string;
  retrieved_at: string;
  data_type: string;
  quality_flag?: string | null;
  location: {
    latitude: number;
    longitude: number;
  };
  measurements: {
    sea_surface_temperature_c?: number | null;
    chlorophyll_a_mg_m3?: number | null;
    ocean_colour?: string | null;
    cloud_cover_percent?: number | null;
    solar_radiation_w_m2?: number | null;
  };
  metadata?: {
    satellite_platform?: string | null;
    sensor_instrument?: string | null;
    source_url?: string | null;
    source_timezone?: string | null;
  } | null;
  observation_id?: number | null;
}

export async function fetchEarthObservations(
  latitude: number,
  longitude: number,
  productType: string = 'SST_AND_OPTICAL'
): Promise<EarthObservationRecordContract> {
  const params = new URLSearchParams({
    latitude: latitude.toString(),
    longitude: longitude.toString(),
    product_type: productType,
  });
  const response = await fetch(`${API_BASE_URL}/api/v1/earth-observation/observations?${params.toString()}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`Earth Observation API error (${response.status}): ${errText}`);
  }
  return response.json();
}

export interface EarthObservationAgentAssessment {
  agent: string;
  location: { latitude: number; longitude: number };
  observations: Record<string, any>;
  indicators: {
    sst_status?: string;
    chlorophyll_status?: string;
    ocean_colour_status?: string;
    optical_observability?: string;
    thermal_front_detected?: boolean;
    chlorophyll_gradient_detected?: boolean;
  };
  temporal_comparison?: {
    has_historical_data: boolean;
    status: string;
    previous_observed_at?: string | null;
    current_observed_at?: string | null;
    time_delta_hours?: number | null;
    sst_change_c?: number | null;
    sst_trend?: string | null;
    chlorophyll_change_mg_m3?: number | null;
    chlorophyll_trend?: string | null;
    cloud_cover_change_percent?: number | null;
    cloud_cover_trend?: string | null;
    summary: string;
  } | null;
  observation_quality: string;
  data_freshness: string;
  confidence: number;
  evidence: Array<{
    factor: string;
    value: any;
    unit?: string | null;
    source: string;
    satellite_platform?: string | null;
    sensor_instrument?: string | null;
    product_type?: string | null;
    observed_at?: string | null;
    quality: string;
    freshness: string;
    confidence: number;
    severity: string;
    notes?: string | null;
  }>;
  warnings: string[];
  recommendation: string;
  explanation: string;
  generated_at: string;
}

export async function assessEarthObservationAgent(payload: {
  latitude: number;
  longitude: number;
  target_datetime?: string | null;
}): Promise<EarthObservationAgentAssessment> {
  const response = await fetch(`${API_BASE_URL}/api/v1/agents/earth-observation/assess`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`EO Agent API error (${response.status}): ${errText}`);
  }
  return response.json();
}

export interface MarineConditionsAgentAssessment {
  agent: string;
  location: { latitude: number; longitude: number };
  conditions: Record<string, any>;
  sea_state: string;
  risk_level: string;
  confidence: number;
  data_freshness: string;
  evidence: Array<{
    factor: string;
    value: any;
    unit?: string | null;
    source: string;
    observed_at?: string | null;
    data_type: string;
    quality: string;
    freshness: string;
    confidence: number;
    severity: string;
    notes?: string | null;
  }>;
  warnings: string[];
  recommendation: string;
  explanation: string;
  generated_at: string;
}

export async function assessMarineConditionsAgent(payload: {
  latitude: number;
  longitude: number;
  target_datetime?: string | null;
}): Promise<MarineConditionsAgentAssessment> {
  const response = await fetch(`${API_BASE_URL}/api/v1/agents/marine-conditions/assess`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`Marine Conditions Agent API error (${response.status}): ${errText}`);
  }
  return response.json();
}

export interface GeospatialNavigationAgentAssessment {
  agent: string;
  origin: { latitude: number; longitude: number };
  destination?: { latitude: number; longitude: number } | null;
  spatial_status: string;
  geofence_status: string;
  nearby_entities: Array<{
    id?: number | null;
    name: string;
    entity_type: string;
    zone_type?: string | null;
    distance_km?: number | null;
    distance_nautical_miles?: number | null;
    spatial_relation: string;
    latitude?: number | null;
    longitude?: number | null;
    authority?: string | null;
    description?: string | null;
  }>;
  zones: Array<{
    id?: number | null;
    name: string;
    entity_type: string;
    zone_type?: string | null;
    distance_km?: number | null;
    distance_nautical_miles?: number | null;
    spatial_relation: string;
    authority?: string | null;
    description?: string | null;
  }>;
  route?: {
    has_destination: boolean;
    status: string;
    distance_km?: number | null;
    distance_nautical_miles?: number | null;
    restricted_zone_intersection: boolean;
    protected_zone_intersection: boolean;
    intersecting_restricted_zones: string[];
    intersecting_protected_zones: string[];
    alternative_route_available: boolean;
    alternative_route_suggestion?: string | null;
    reasons: string[];
  } | null;
  distance?: {
    distance_km?: number | null;
    distance_nautical_miles?: number | null;
    calculation_method: string;
  } | null;
  confidence: number;
  data_freshness: string;
  evidence: Array<{
    factor: string;
    name?: string | null;
    zone_type?: string | null;
    spatial_relation: string;
    distance_km?: number | null;
    source: string;
    severity: string;
    notes?: string | null;
  }>;
  warnings: string[];
  recommendation: string;
  explanation: string;
  generated_at: string;
}

export async function assessGeospatialNavigationAgent(payload: {
  latitude: number;
  longitude: number;
  destination_latitude?: number | null;
  destination_longitude?: number | null;
}): Promise<GeospatialNavigationAgentAssessment> {
  const response = await fetch(`${API_BASE_URL}/api/v1/agents/geospatial-navigation/assess`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`Geospatial Navigation Agent API error (${response.status}): ${errText}`);
  }
  return response.json();
}

export interface NearbyZonesContract {
  location: { latitude: number; longitude: number };
  radius_km: number;
  in_restricted_zone: boolean;
  in_protected_zone: boolean;
  containing_restricted_zones: Array<Record<string, any>>;
  containing_protected_zones: Array<Record<string, any>>;
  nearby_restricted_zones: Array<Record<string, any>>;
  nearby_protected_zones: Array<Record<string, any>>;
  nearest_ports: Array<Record<string, any>>;
}

export async function fetchNearbyZones(
  latitude: number,
  longitude: number,
  radiusKm: number = 150
): Promise<NearbyZonesContract> {
  const params = new URLSearchParams({
    latitude: latitude.toString(),
    longitude: longitude.toString(),
    radius_km: radiusKm.toString(),
  });
  const response = await fetch(`${API_BASE_URL}/api/v1/geospatial/nearby-zones?${params.toString()}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`Nearby zones API error (${response.status})`);
  }
  return response.json();
}

export interface SafetyAssessmentContract {
  location: { latitude: number; longitude: number };
  status: string;
  active_alerts: Array<{
    id: number;
    alert_id: string;
    title: string;
    alert_type: string;
    severity: string;
    status: string;
    description?: string | null;
    source: string;
    source_category: string;
    issued_at: string;
    effective_from: string;
    effective_until?: string | null;
    distance_km?: number | null;
    freshness: string;
  }>;
  nearby_hazards: Array<{
    id: number;
    name: string;
    hazard_type: string;
    severity: string;
    description?: string | null;
    source: string;
    distance_km?: number | null;
    contains_point?: boolean | null;
    freshness: string;
  }>;
  nearby_cyclones: Array<{
    id: number;
    cyclone_id: string;
    name: string;
    basin: string;
    classification: string;
    latitude: number;
    longitude: number;
    wind_speed_kmh?: number | null;
    pressure_hpa?: number | null;
    movement_direction_deg?: number | null;
    movement_speed_kmh?: number | null;
    observed_at: string;
    distance_km?: number | null;
    freshness: string;
  }>;
  nearest_safe_port?: {
    id?: number;
    name: string;
    port_type?: string;
    distance_km?: number;
    latitude?: number;
    longitude?: number;
    state?: string;
  } | null;
  data_freshness: string;
  confidence: string;
  reasons: string[];
  assessment_timestamp: string;
}

export async function fetchDisasterSafetyAssessment(
  latitude: number,
  longitude: number,
  radiusKm: number = 150
): Promise<SafetyAssessmentContract> {
  const params = new URLSearchParams({
    latitude: latitude.toString(),
    longitude: longitude.toString(),
    radius_km: radiusKm.toString(),
  });
  const response = await fetch(`${API_BASE_URL}/api/v1/disaster/safety-assessment?${params.toString()}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    throw new Error(`Safety assessment API error (${response.status})`);
  }
  return response.json();
}

export async function assessDisasterSafetyAgent(payload: {
  latitude: number;
  longitude: number;
  radius_km?: number;
  target_datetime?: string | null;
}): Promise<any> {
  const response = await fetch(`${API_BASE_URL}/api/v1/agents/disaster-safety/assess`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`Disaster Safety Agent API error (${response.status}): ${errText}`);
  }
  return response.json();
}

export interface RouteOperationAssessmentContract {
  operation_id?: string | null;
  origin: { latitude: number; longitude: number };
  destination: { latitude: number; longitude: number };
  distance_km: number;
  distance_nautical_miles: number;
  estimated_speed_kmh?: number | null;
  estimated_duration_minutes?: number | null;
  route_assessment: Record<string, any>;
  marine_conditions?: Record<string, any> | null;
  weather_conditions?: Record<string, any> | null;
  active_alerts: Array<Record<string, any>>;
  cyclone_activity: Array<Record<string, any>>;
  nearest_safe_ports: Array<Record<string, any>>;
  operational_status: string;
  data_freshness: Record<string, any>;
  confidence: string;
  reasons: ListOrArray<string>;
  evidence: Array<Record<string, any>>;
  assessment_timestamp: string;
}

type ListOrArray<T> = T[];

export async function assessRouteOperation(
  originLatitude: number,
  originLongitude: number,
  destinationLatitude: number,
  destinationLongitude: number,
  speedKmh: number = 20.0
): Promise<RouteOperationAssessmentContract> {
  const params = new URLSearchParams({
    origin_latitude: originLatitude.toString(),
    origin_longitude: originLongitude.toString(),
    destination_latitude: destinationLatitude.toString(),
    destination_longitude: destinationLongitude.toString(),
    speed_kmh: speedKmh.toString(),
  });
  const response = await fetch(`${API_BASE_URL}/api/v1/operations/assess-route?${params.toString()}`, {
    method: 'GET',
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`Route operation assessment API error (${response.status}): ${errText}`);
  }
  return response.json();
}

export async function assessMarineOperationsAgent(payload: {
  origin_latitude: number;
  origin_longitude: number;
  destination_latitude: number;
  destination_longitude: number;
  vessel_type?: string;
  speed_kmh?: number;
  operation_type?: string;
}): Promise<any> {
  const response = await fetch(`${API_BASE_URL}/api/v1/agents/marine-operations/assess`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    const errText = await response.text();
    throw new Error(`Marine Operations Agent API error (${response.status}): ${errText}`);
  }
  return response.json();
}
