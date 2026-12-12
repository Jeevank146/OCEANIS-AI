import logging
from datetime import datetime, timezone
from typing import List, Optional
import requests
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from connectors.open_meteo_marine import OpenMeteoMarineConnector
from database import get_db
from ingestion.marine_ingestion import MarineIngestionService
from schemas.marine import (
    DynamicMarineConditionsResponse,
    MarineConditionsResponse,
)
from schemas.marine_provider import (
    DataFreshnessStatus,
    MultiSourceMarineResponse,
    NormalizedMarineRecord,
    ProviderStatus,
)
from services.location import LocationService
from services.rate_limit import rate_limit
from services.marine_data import MarineDataService

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/marine",
    tags=["Marine Conditions"],
)


def _deg_to_cardinal(deg: Optional[float]) -> Optional[str]:
    if deg is None:
        return None
    val = int((deg / 22.5) + 0.5)
    arr = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return arr[(val % 16)]


_FRESHNESS_SEVERITY = {
    DataFreshnessStatus.EXPIRED.value: 6,
    DataFreshnessStatus.STALE.value: 5,
    DataFreshnessStatus.UNAVAILABLE.value: 4,
    DataFreshnessStatus.UNKNOWN.value: 3,
    DataFreshnessStatus.AGING.value: 2,
    DataFreshnessStatus.FRESH.value: 1,
}


def _enum_str(value: object) -> Optional[str]:
    if value is None:
        return None
    raw = value.value if hasattr(value, "value") else str(value)
    cleaned = str(raw).strip()
    return cleaned or None


def _derive_source_provenance(
    records: List[NormalizedMarineRecord],
    primary_source: Optional[str],
) -> Optional[str]:
    distinct_sources: List[str] = []
    for rec in records:
        src = (rec.source or "").strip()
        if src and src not in distinct_sources:
            distinct_sources.append(src)
    if distinct_sources:
        return " + ".join(distinct_sources)
    cleaned_primary = (primary_source or "").strip()
    return cleaned_primary or None


def _derive_data_type(records: List[NormalizedMarineRecord]) -> Optional[str]:
    distinct_types: List[str] = []
    for rec in records:
        dt = _enum_str(rec.data_type)
        if dt and dt not in distinct_types:
            distinct_types.append(dt)
    if not distinct_types:
        return None
    if len(distinct_types) == 1:
        return distinct_types[0]
    return "MIXED"


def _derive_freshness(records: List[NormalizedMarineRecord]) -> Optional[str]:
    statuses: List[str] = []
    for rec in records:
        fs = _enum_str(rec.freshness_status)
        if fs:
            statuses.append(fs)
    if not statuses:
        return None
    return max(statuses, key=lambda s: _FRESHNESS_SEVERITY.get(s.upper(), 3))


def _calculate_sea_state(wave_height_m: Optional[float]) -> Optional[str]:
    if wave_height_m is None:
        return None
    if wave_height_m < 0.5:
        return "Calm (Glassy)"
    if wave_height_m < 1.25:
        return "Smooth to Slight"
    if wave_height_m < 2.5:
        return "Moderate"
    if wave_height_m < 4.0:
        return "Rough"
    return "Very Rough"


def _calculate_risk_and_safety(
    wave_height_m: Optional[float],
    wind_speed_kts: Optional[float],
) -> tuple[Optional[str], Optional[str]]:
    if wave_height_m is None and wind_speed_kts is None:
        return None, None

    tier = 0
    if wave_height_m is not None:
        if wave_height_m >= 3.5:
            tier = max(tier, 3)
        elif wave_height_m >= 2.5:
            tier = max(tier, 2)
        elif wave_height_m >= 1.5:
            tier = max(tier, 1)

    if wind_speed_kts is not None:
        if wind_speed_kts >= 34.0:
            tier = max(tier, 3)
        elif wind_speed_kts >= 25.0:
            tier = max(tier, 2)
        elif wind_speed_kts >= 18.0:
            tier = max(tier, 1)

    mapping = {
        0: ("LOW", "CLEAR"),
        1: ("MODERATE", "CAUTION"),
        2: ("HIGH", "WARNING"),
        3: ("CRITICAL", "BLOCKED"),
    }
    return mapping[tier]


@router.get(
    "/intelligence",
    response_model=MultiSourceMarineResponse,
    summary="Get unified multi-source marine intelligence",
    description=(
        "Unified provider-independent marine intelligence endpoint. "
        "Coordinates queries to INCOIS, IMD, Copernicus, and Fallback providers, "
        "applies strict physical bounds validation, parameter freshness evaluations, "
        "and retains complete source provenance without fabricating values."
    ),
)
def get_marine_intelligence(
    latitude: float = Query(..., ge=-90.0, le=90.0, description="Latitude coordinate"),
    longitude: float = Query(..., ge=-180.0, le=180.0, description="Longitude coordinate"),
    location_name: Optional[str] = Query(None, description="Optional location name context"),
    save_to_db: bool = Query(True, description="Whether to persist validated observations to PostgreSQL"),
    db: Session = Depends(get_db),
):
    """
    Unified multi-source marine intelligence query.
    """
    service = MarineDataService()
    return service.fetch_marine_intelligence(
        latitude=latitude,
        longitude=longitude,
        location_name=location_name,
        db=db,
        save_to_db=save_to_db,
    )


@router.get(
    "/conditions-dynamic",
    response_model=DynamicMarineConditionsResponse,
    summary="Get dynamic location-specific marine conditions",
    description=(
        "Dynamically resolves live marine conditions for any global coastal coordinates. "
        "Distinguishes Case A (Inland), Case B (Coastal - No Data), Case C (Live Data), and Case D (Provider Down)."
    ),
)
def get_dynamic_marine_conditions(
    latitude: float = Query(..., ge=-90.0, le=90.0, description="Latitude coordinate"),
    longitude: float = Query(..., ge=-180.0, le=180.0, description="Longitude coordinate"),
    location_name: Optional[str] = Query(None, description="Optional display location name"),
    db: Session = Depends(get_db),
    _rl: None = Depends(rate_limit("public_marine", 60, 60)),
):
    """
    Dynamic coordinate-based marine conditions endpoint.
    Location determines the data retrieved without hardcoded dependencies.
    """
    val = LocationService.validate_coordinates(latitude, longitude, custom_name=location_name)
    resolved_name = location_name or val.location_name

    # CASE A: Inland location - Strictly block fake marine data
    if val.status == "INLAND" or (not val.is_coastal and not val.is_marine):
        return DynamicMarineConditionsResponse(
            availability_status="INLAND_BLOCKED",
            is_coastal=False,
            location_name=resolved_name,
            latitude=latitude,
            longitude=longitude,
            message=f"⚠️ No seashore or marine area found at this location ({val.distance_to_coast_km:.0f} km from nearest coast).",
            safety_status="BLOCKED",
            risk_level=None,
            source="OCEANIS PostGIS & Coastal Boundaries",
            data_type=None,
            freshness=None,
            retrieved_at=datetime.now(timezone.utc).isoformat(),
        )

    # Query unified MarineDataService
    service = MarineDataService()
    intel = service.fetch_marine_intelligence(
        latitude=latitude,
        longitude=longitude,
        location_name=resolved_name,
        db=db,
        save_to_db=True,
    )

    # Preserve first validated non-null record per parameter in provider priority order
    rec_map: dict[str, NormalizedMarineRecord] = {}
    used_records: List[NormalizedMarineRecord] = []
    for rec in intel.records:
        if rec.value is not None and rec.parameter not in rec_map:
            rec_map[rec.parameter] = rec
            used_records.append(rec)

    colour_rec = next(
        (r for r in intel.records if r.parameter == "ocean_colour" and r.text_value),
        None,
    )
    if colour_rec is not None and colour_rec not in used_records:
        used_records.append(colour_rec)

    def _val(param: str) -> Optional[float]:
        rec = rec_map.get(param)
        return rec.value if rec is not None else None

    wh = _val("wave_height")
    wp = _val("wave_period")
    wd = _val("wave_direction")
    sh = _val("swell_wave_height")
    sp = _val("swell_wave_period")
    sd = _val("swell_wave_direction")
    wwh = _val("wind_wave_height")
    curr_vel = _val("ocean_current_velocity")
    curr_dir = _val("ocean_current_direction")
    sst = _val("sea_surface_temperature")
    wind_spd = _val("wind_speed")
    wind_dir = _val("wind_direction")
    vis = _val("visibility")
    chl = _val("chlorophyll_a")
    colour = colour_rec.text_value if colour_rec is not None else None

    # Check each observation domain independently so partial feeds (e.g. wind-only or SST-only) are preserved
    has_any_observation = any(
        v is not None
        for v in (
            wh, wp, wd,
            sh, sp, sd,
            wwh,
            wind_spd, wind_dir,
            sst,
            curr_vel, curr_dir,
            vis,
            chl, colour,
        )
    )

    if not has_any_observation:
        provider_statuses = list((intel.provider_statuses or {}).values())
        all_down = bool(provider_statuses) and all(
            st in (ProviderStatus.UNAVAILABLE, ProviderStatus.TIMEOUT)
            for st in provider_statuses
        )
        return DynamicMarineConditionsResponse(
            availability_status="PROVIDER_DOWN" if all_down else "UNAVAILABLE",
            is_coastal=True,
            location_name=resolved_name,
            latitude=latitude,
            longitude=longitude,
            message=(
                "Registered marine data providers are currently unreachable for this location."
                if all_down
                else "Marine location detected, but registered data providers have no active coverage for this grid point."
            ),
            safety_status=None,
            risk_level=None,
            source=_derive_source_provenance([], intel.primary_source),
            data_type=None,
            freshness=None,
            retrieved_at=intel.generated_at or datetime.now(timezone.utc).isoformat(),
        )

    # Derived unit conversions and classifications ONLY from real available measurements
    sea_state = _calculate_sea_state(wh)
    curr_kts = round(curr_vel * 0.539957, 2) if curr_vel is not None else None
    wind_kts = round(wind_spd * 0.539957, 1) if wind_spd is not None else None
    wind_dir_cardinal = _deg_to_cardinal(wind_dir) if wind_dir is not None else None
    risk, safety = _calculate_risk_and_safety(wh, wind_kts)

    source_provenance = _derive_source_provenance(used_records, intel.primary_source)
    derived_data_type = _derive_data_type(used_records)
    derived_freshness = _derive_freshness(used_records)

    return DynamicMarineConditionsResponse(
        availability_status="AVAILABLE",
        is_coastal=True,
        location_name=resolved_name,
        latitude=latitude,
        longitude=longitude,
        message="Marine intelligence retrieved and validated.",
        sea_state=sea_state,
        wave_height_m=wh,
        wave_period_s=wp,
        wave_direction_deg=wd,
        swell_height_m=sh,
        wind_wave_height_m=wwh,
        wind_speed_kmh=wind_spd,
        wind_speed_kts=wind_kts,
        wind_direction_deg=wind_dir,
        wind_direction_cardinal=wind_dir_cardinal,
        sea_surface_temperature_c=sst,
        ocean_current_velocity_kmh=curr_vel,
        ocean_current_speed_kts=curr_kts,
        ocean_current_direction_deg=curr_dir,
        visibility_km=vis,
        chlorophyll_a_mg_m3=chl,
        ocean_colour=colour,
        risk_level=risk,
        safety_status=safety,
        source=source_provenance,
        data_type=derived_data_type,
        freshness=derived_freshness,
        retrieved_at=intel.generated_at,
    )


@router.get(
    "/conditions",
    response_model=MarineConditionsResponse,
    summary="Get current marine and sea state conditions",
    description=(
        "Fetches live marine conditions for the specified coordinates, normalizes the metrics "
        "into the standard OCEANIS model, persists the observation to PostgreSQL, and "
        "returns the structured ocean intelligence data."
    ),
)
def get_marine_conditions(
    latitude: float = Query(
        ...,
        ge=-90.0,
        le=90.0,
        description="Latitude in decimal degrees (-90.0 to 90.0)",
        examples=[16.9891],
    ),
    longitude: float = Query(
        ...,
        ge=-180.0,
        le=180.0,
        description="Longitude in decimal degrees (-180.0 to 180.0)",
        examples=[82.2475],
    ),
    db: Session = Depends(get_db),
    _rl: None = Depends(rate_limit("public_marine", 60, 60)),
):
    """
    Retrieve and record current oceanographic and marine conditions.
    """
    service = MarineIngestionService()

    try:
        data = service.ingest(
            db=db,
            latitude=latitude,
            longitude=longitude,
        )
        return data

    except requests.RequestException:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Upstream marine provider request failed.",
        )

    except HTTPException:
        raise

    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal processing failure while retrieving marine data.",
        )
