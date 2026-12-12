from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status

from schemas.location import (
    ResolvedLocation,
    LocationCandidate,
    LocationReverseGeocodeRequest,
    LocationSearchResponse,
    LocationSuggestionsResponse,
    LocationValidateRequest,
    LocationValidationResult,
)
from services.location import LocationService
from services.rate_limit import rate_limit

router = APIRouter(
    prefix="/location",
    tags=["Location Intelligence"],
)


@router.get(
    "/search",
    response_model=LocationSearchResponse,
    summary="Search coastal locations, ports, harbours and places",
    description=(
        "Searches for coastal cities, fishing harbours, major/minor ports, coastal villages, "
        "and coordinates. Returns normalized candidates with preliminary coastal classification."
    ),
)
def search_locations(
    query: str = Query(..., min_length=1, max_length=200, description="Location search term or coordinates"),
    limit: int = Query(10, ge=1, le=50, description="Maximum results to return"),
    _rl: None = Depends(rate_limit("public_location", 60, 60)),
):
    try:
        results = LocationService.search_locations(query=query, limit=limit)
        return {
            "query": query,
            "total_results": len(results),
            "results": results,
        }
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Location search failed due to an internal error.",
        )


@router.get(
    "/suggestions",
    response_model=LocationSuggestionsResponse,
    summary="Get curated coastal station suggestions",
    description="Returns top operational coastal ports and fishing stations across East & West Coasts.",
)
def get_suggestions():
    try:
        suggestions = LocationService.get_curated_suggestions()
        return {"suggestions": suggestions}
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve location suggestions.",
        )


@router.post(
    "/validate",
    response_model=LocationValidationResult,
    summary="Validate location or coordinates for coastal/marine intelligence",
    description=(
        "Validates whether the requested place or coordinate is coastal/marine, inland, or unresolved. "
        "Returns distance to coast, marine context, nearest port, and operational readiness."
    ),
)
def validate_location(
    request: LocationValidateRequest,
    _rl: None = Depends(rate_limit("location_validation", 20, 60)),
):
    try:
        result = LocationService.validate_location(
            query=request.query,
            latitude=request.latitude,
            longitude=request.longitude,
        )
        return result
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Location validation failed due to an internal error.",
        )


@router.post(
    "/reverse-geocode",
    response_model=LocationValidationResult,
    summary="Reverse-geocode coordinates (e.g. from browser geolocation or map click)",
    description=(
        "Determines whether the provided coordinates represent a coastal/marine location, "
        "calculates distance to nearest coast, identifies nearest port, and enriches with marine context."
    ),
)
def reverse_geocode(
    request: LocationReverseGeocodeRequest,
    _rl: None = Depends(rate_limit("public_location", 60, 60)),
):
    try:
        result = LocationService.validate_coordinates(
            latitude=request.latitude,
            longitude=request.longitude,
        )
        return result
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Reverse geocode failed due to an internal error.",
        )


@router.get(
    "/resolve",
    response_model=ResolvedLocation,
    summary="Resolve coordinates to authoritative ResolvedLocation object",
    description=(
        "Standardized resolution endpoint that converts arbitrary latitude/longitude "
        "into an authoritative ResolvedLocation object with coastal/marine classification, "
        "nearest port, distance to coastline, and spatial sector context."
    ),
)
def resolve_location(
    latitude: float = Query(..., ge=-90.0, le=90.0, description="Authoritative latitude coordinate"),
    longitude: float = Query(..., ge=-180.0, le=180.0, description="Authoritative longitude coordinate"),
    display_name: Optional[str] = Query(None, description="Optional descriptive place name"),
    source: str = Query("COORDINATE_INPUT", description="Resolution source identifier"),
    _rl: None = Depends(rate_limit("public_location", 60, 60)),
):
    try:
        result = LocationService.resolve_location(
            latitude=latitude,
            longitude=longitude,
            display_name=display_name,
            source=source,
        )
        return result
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Location resolution failed due to an internal error.",
        )
