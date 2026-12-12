from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from database import get_db
from schemas.geospatial import (
    DistanceCalculationResponse,
    NearbyZonesResponse,
    PortResponse,
    ProtectedZoneResponse,
    RestrictedZoneResponse,
    RouteAssessmentResponse,
)
from services.geospatial import GeoSpatialService
from services.navigation import NavigationService
from services.spatial_layers import SpatialLayersService

router = APIRouter(prefix="/geospatial", tags=["Geo-Spatial & Navigation"])


def validate_coordinates(lat: float, lon: float, label: str = "Coordinate") -> None:
    if not (-90.0 <= lat <= 90.0):
        raise HTTPException(
            status_code=422,
            detail=f"{label} latitude must be between -90 and 90 degrees (got {lat}).",
        )
    if not (-180.0 <= lon <= 180.0):
        raise HTTPException(
            status_code=422,
            detail=f"{label} longitude must be between -180 and 180 degrees (got {lon}).",
        )


@router.get("/ports")
def get_ports(
    latitude: Optional[float] = Query(None, ge=-90.0, le=90.0, description="Optional reference latitude for distance sorting"),
    longitude: Optional[float] = Query(None, ge=-180.0, le=180.0, description="Optional reference longitude for distance sorting"),
    radius_km: Optional[float] = Query(None, gt=0.0, le=5000.0, description="Optional search radius in km"),
    state: Optional[str] = Query(None, description="Optional filter by coastal state"),
    active_only: bool = Query(True, description="Return only active ports"),
    format: str = Query("geojson", description="Response format: 'geojson' (FeatureCollection) or 'list'"),
    db: Session = Depends(get_db),
) -> Any:
    """
    Returns coastal ports and fishing harbours from PostGIS as a GeoJSON FeatureCollection
    (or legacy list when format='list').
    """
    SpatialLayersService.ensure_reference_spatial_data(db)
    if format.lower() == "list":
        if latitude is not None and longitude is not None:
            return GeoSpatialService.get_nearby_ports(
                db=db,
                latitude=latitude,
                longitude=longitude,
                radius_km=radius_km or 100.0,
                active_only=active_only,
            )
        return GeoSpatialService.get_ports(db=db, state=state, active_only=active_only)

    return SpatialLayersService.get_ports_geojson(
        db=db,
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
        state=state,
        active_only=active_only,
    )


@router.get("/restricted-zones")
def get_restricted_zones(
    latitude: Optional[float] = Query(None, ge=-90.0, le=90.0, description="Optional reference latitude"),
    longitude: Optional[float] = Query(None, ge=-180.0, le=180.0, description="Optional reference longitude"),
    radius_km: Optional[float] = Query(None, gt=0.0, le=5000.0, description="Optional search radius in km"),
    zone_type: Optional[str] = Query(None, description="Optional filter by zone_type"),
    active_only: bool = Query(True, description="Return only active restricted zones"),
    format: str = Query("geojson", description="Response format: 'geojson' (FeatureCollection) or 'list'"),
    db: Session = Depends(get_db),
) -> Any:
    """
    Returns maritime restricted / exclusion zones from PostGIS as a GeoJSON FeatureCollection.
    """
    SpatialLayersService.ensure_reference_spatial_data(db)
    if format.lower() == "list":
        return GeoSpatialService.get_restricted_zones(
            db=db,
            zone_type=zone_type,
            active_only=active_only,
        )

    return SpatialLayersService.get_restricted_zones_geojson(
        db=db,
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
        zone_type=zone_type,
        active_only=active_only,
    )


@router.get("/protected-zones")
def get_protected_zones(
    latitude: Optional[float] = Query(None, ge=-90.0, le=90.0, description="Optional reference latitude"),
    longitude: Optional[float] = Query(None, ge=-180.0, le=180.0, description="Optional reference longitude"),
    radius_km: Optional[float] = Query(None, gt=0.0, le=5000.0, description="Optional search radius in km"),
    zone_type: Optional[str] = Query(None, description="Optional filter by zone_type"),
    active_only: bool = Query(True, description="Return only active protected zones"),
    format: str = Query("geojson", description="Response format: 'geojson' (FeatureCollection) or 'list'"),
    db: Session = Depends(get_db),
) -> Any:
    """
    Returns Marine Protected Areas (MPAs) and ecological sanctuaries from PostGIS as a GeoJSON FeatureCollection.
    """
    SpatialLayersService.ensure_reference_spatial_data(db)
    if format.lower() == "list":
        return GeoSpatialService.get_protected_zones(
            db=db,
            zone_type=zone_type,
            active_only=active_only,
        )

    return SpatialLayersService.get_protected_zones_geojson(
        db=db,
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
        zone_type=zone_type,
        active_only=active_only,
    )


@router.get("/marine-alerts")
def get_marine_alerts_geojson(
    latitude: Optional[float] = Query(None, ge=-90.0, le=90.0),
    longitude: Optional[float] = Query(None, ge=-180.0, le=180.0),
    radius_km: float = Query(500.0, gt=0.0, le=5000.0),
    active_only: bool = Query(True),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Returns active marine alerts from PostGIS as a GeoJSON FeatureCollection.
    """
    return SpatialLayersService.get_marine_alerts_geojson(
        db=db,
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
        active_only=active_only,
    )


@router.get("/hazard-zones")
def get_hazard_zones_geojson(
    latitude: Optional[float] = Query(17.6868, ge=-90.0, le=90.0, description="Target coastal/marine latitude"),
    longitude: Optional[float] = Query(83.2185, ge=-180.0, le=180.0, description="Target coastal/marine longitude"),
    radius_km: float = Query(300.0, gt=0.0, le=5000.0),
    active_only: bool = Query(True),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Returns PostGIS hazard_zones, active marine_alerts, cyclone gale buffers, and
    condition-driven sea-state/wind hazard advisories as a GeoJSON FeatureCollection.
    """
    return SpatialLayersService.get_hazard_zones_geojson(
        db=db,
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
        active_only=active_only,
    )


@router.get("/cyclone-tracks")
def get_cyclone_tracks_geojson(
    latitude: Optional[float] = Query(None, ge=-90.0, le=90.0),
    longitude: Optional[float] = Query(None, ge=-180.0, le=180.0),
    radius_km: float = Query(1000.0, gt=0.0, le=5000.0),
    active_only: bool = Query(True),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Returns active cyclone track positions and LineStrings from PostGIS as a GeoJSON FeatureCollection.
    """
    return SpatialLayersService.get_cyclone_tracks_geojson(
        db=db,
        latitude=latitude,
        longitude=longitude,
        radius_km=radius_km,
        active_only=active_only,
    )


@router.get("/territorial-waters")
def get_territorial_waters_geojson(
    latitude: float = Query(17.6868, ge=-90.0, le=90.0),
    longitude: float = Query(83.2185, ge=-180.0, le=180.0),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Returns 12 NM Territorial Waters boundary line derived from the coastal baseline as a GeoJSON FeatureCollection.
    """
    return SpatialLayersService.get_maritime_boundaries_geojson(
        db=db,
        latitude=latitude,
        longitude=longitude,
        boundary_type="territorial",
    )


@router.get("/eez")
def get_eez_geojson(
    latitude: float = Query(17.6868, ge=-90.0, le=90.0),
    longitude: float = Query(83.2185, ge=-180.0, le=180.0),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Returns 24 NM Contiguous Zone and 200 NM EEZ offshore sector boundaries as a GeoJSON FeatureCollection.
    """
    return SpatialLayersService.get_maritime_boundaries_geojson(
        db=db,
        latitude=latitude,
        longitude=longitude,
        boundary_type="eez",
    )


@router.get("/fishing-zones")
def get_dynamic_fishing_zones(
    latitude: float = Query(17.6868, ge=-90.0, le=90.0, description="Target coastal/marine latitude"),
    longitude: float = Query(83.2185, ge=-180.0, le=180.0, description="Target coastal/marine longitude"),
    vessel_type: str = Query("small_boat", description="Vessel class (small_boat, motorized_boat, trawler)"),
    target_species: Optional[str] = Query(None, description="Optional target species"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Computes dynamic, condition-driven Fishing Potential Zones as a GeoJSON FeatureCollection
    using OCEANIS FishingReasoningEngine, real marine/weather/EO telemetry, and PostGIS regulatory zones.
    """
    return SpatialLayersService.get_dynamic_fishing_zones_geojson(
        db=db,
        latitude=latitude,
        longitude=longitude,
        vessel_type=vessel_type,
        target_species=target_species,
    )


@router.get("/marine-conditions")
def get_marine_condition_layer(
    layer: str = Query("sst", description="Condition layer: sst, chlorophyll, waves, wind, currents, bathymetry"),
    latitude: float = Query(17.6868, ge=-90.0, le=90.0),
    longitude: float = Query(83.2185, ge=-180.0, le=180.0),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Returns condition-driven GeoJSON FeatureCollection for SST, Chlorophyll-a, Waves, Wind, Currents, or Bathymetry.
    """
    return SpatialLayersService.get_marine_condition_layer_geojson(
        db=db,
        layer_type=layer,
        latitude=latitude,
        longitude=longitude,
    )


@router.get("/map-layer/{layer_id}")
def get_unified_map_layer(
    layer_id: str,
    latitude: float = Query(17.6868, ge=-90.0, le=90.0),
    longitude: float = Query(83.2185, ge=-180.0, le=180.0),
    vessel_type: str = Query("small_boat"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Unified GeoJSON FeatureCollection endpoint supporting all 11 LiveOceanMap layers:
    fishing_zones, sst, chlorophyll, waves, wind, currents, hazard_zones,
    territorial_eez, protected_areas, bathymetry, ports.
    """
    key = layer_id.lower().strip()
    if key == "fishing_zones":
        return SpatialLayersService.get_dynamic_fishing_zones_geojson(
            db=db, latitude=latitude, longitude=longitude, vessel_type=vessel_type
        )
    elif key in ("sst", "chlorophyll", "waves", "wind", "currents", "bathymetry"):
        return SpatialLayersService.get_marine_condition_layer_geojson(
            db=db, layer_type=key, latitude=latitude, longitude=longitude
        )
    elif key == "hazard_zones":
        return SpatialLayersService.get_hazard_zones_geojson(
            db=db, latitude=latitude, longitude=longitude, radius_km=300.0
        )
    elif key == "territorial_eez":
        return SpatialLayersService.get_maritime_boundaries_geojson(
            db=db, latitude=latitude, longitude=longitude, boundary_type="both"
        )
    elif key == "protected_areas":
        return SpatialLayersService.get_protected_zones_geojson(
            db=db, latitude=latitude, longitude=longitude, radius_km=2500.0
        )
    elif key == "ports":
        return SpatialLayersService.get_ports_geojson(
            db=db, latitude=latitude, longitude=longitude, radius_km=2500.0
        )
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported map layer '{layer_id}'.")


@router.get("/nearby-zones", response_model=NearbyZonesResponse)
def get_nearby_zones(
    latitude: float = Query(..., description="Latitude in decimal degrees (-90 to 90)"),
    longitude: float = Query(..., description="Longitude in decimal degrees (-180 to 180)"),
    radius_km: float = Query(50.0, gt=0.0, le=1000.0, description="Search radius in kilometers"),
    db: Session = Depends(get_db),
):
    """
    Lists restricted zones and protected zones within radius_km of the target point.
    """
    validate_coordinates(latitude, longitude, "Target")
    SpatialLayersService.ensure_reference_spatial_data(db)

    nearby_restricted = GeoSpatialService.get_nearby_restricted_zones(
        db=db, latitude=latitude, longitude=longitude, radius_km=radius_km, active_only=True
    )
    nearby_protected = GeoSpatialService.get_nearby_protected_zones(
        db=db, latitude=latitude, longitude=longitude, radius_km=radius_km, active_only=True
    )

    return NearbyZonesResponse(
        center_latitude=latitude,
        center_longitude=longitude,
        radius_km=radius_km,
        restricted_zones=nearby_restricted,
        protected_zones=nearby_protected,
    )


@router.get("/distance", response_model=DistanceCalculationResponse)
def calculate_distance(
    origin_latitude: float = Query(..., description="Origin latitude (-90 to 90)"),
    origin_longitude: float = Query(..., description="Origin longitude (-180 to 180)"),
    destination_latitude: float = Query(..., description="Destination latitude (-90 to 90)"),
    destination_longitude: float = Query(..., description="Destination longitude (-180 to 180)"),
):
    """
    Calculates geodesic distance in kilometers and nautical miles between two points.
    """
    validate_coordinates(origin_latitude, origin_longitude, "Origin")
    validate_coordinates(destination_latitude, destination_longitude, "Destination")

    result = NavigationService.calculate_distance(
        origin_lat=origin_latitude,
        origin_lon=origin_longitude,
        dest_lat=destination_latitude,
        dest_lon=destination_longitude,
    )
    return result


@router.get("/assess-route", response_model=RouteAssessmentResponse)
def assess_route(
    origin_latitude: float = Query(..., description="Origin latitude (-90 to 90)"),
    origin_longitude: float = Query(..., description="Origin longitude (-180 to 180)"),
    destination_latitude: float = Query(..., description="Destination latitude (-90 to 90)"),
    destination_longitude: float = Query(..., description="Destination longitude (-180 to 180)"),
    db: Session = Depends(get_db),
):
    """
    Performs spatial intersection and navigation safety assessment for a linear path
    between origin and destination against active restricted and protected zones.
    """
    validate_coordinates(origin_latitude, origin_longitude, "Origin")
    validate_coordinates(destination_latitude, destination_longitude, "Destination")
    SpatialLayersService.ensure_reference_spatial_data(db)

    assessment = NavigationService.assess_route(
        db=db,
        origin_lat=origin_latitude,
        origin_lon=origin_longitude,
        dest_lat=destination_latitude,
        dest_lon=destination_longitude,
    )
    return assessment
