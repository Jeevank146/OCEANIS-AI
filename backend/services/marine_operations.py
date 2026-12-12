from datetime import datetime, timedelta, timezone
import json
import math
import uuid
from typing import Any, Dict, List, Optional, Tuple

from geoalchemy2 import Geography
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from models.disaster import CycloneTrack, HazardZone, MarineAlert
from models.geospatial import Port, ProtectedZone, RestrictedZone
from models.marine import MarineObservation
from models.marine_operations import MarineOperation
from models.weather import WeatherObservation
from services.disaster import DisasterService
from services.freshness import FreshnessCategory, ensure_utc, evaluate_freshness
from services.geospatial import GeoSpatialService, haversine_distance, km_to_nautical_miles
from services.navigation import NavigationService


class MarineOperationsService:
    """
    Core service layer for Marine Operations:
    Trip planning, distance/duration estimation, route constraint analysis,
    and deterministic operational safety assessments combining Geo-Spatial,
    Disaster & Safety, Weather, and Marine Conditions data.
    """

    @staticmethod
    def calculate_distance(
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
    ) -> Dict[str, Any]:
        """
        Calculates geodesic distance between origin and destination.
        """
        dist_km = round(haversine_distance(origin_lat, origin_lon, dest_lat, dest_lon), 2)
        dist_nm = round(km_to_nautical_miles(dist_km), 2)
        return {
            "origin": {"latitude": origin_lat, "longitude": origin_lon},
            "destination": {"latitude": dest_lat, "longitude": dest_lon},
            "distance_km": dist_km,
            "distance_nautical_miles": dist_nm,
            "calculation_method": "HAVERSINE_GEODESIC",
        }

    @staticmethod
    def estimate_duration(
        distance_km: float,
        speed_kmh: Optional[float],
    ) -> Optional[float]:
        """
        Estimates transit duration in minutes given distance (km) and speed (km/h).
        Returns None if speed is missing or invalid.
        """
        if speed_kmh is None or speed_kmh <= 0:
            return None
        return round((distance_km / speed_kmh) * 60.0, 2)

    @staticmethod
    def generate_operation_id() -> str:
        """
        Generates a unique human-readable operational tracking identifier.
        """
        date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
        unique_suffix = uuid.uuid4().hex[:6].upper()
        return f"OP_{date_str}_{unique_suffix}"

    @staticmethod
    def create_operation(
        db: Session,
        operation_data: Dict[str, Any],
        owner_sub: Optional[str] = None,
    ) -> MarineOperation:
        """
        Creates and persists a new marine operation.
        """
        orig_lat = operation_data["origin_latitude"]
        orig_lon = operation_data["origin_longitude"]
        dest_lat = operation_data["destination_latitude"]
        dest_lon = operation_data["destination_longitude"]
        speed = operation_data.get("estimated_speed_kmh")

        dist_km = round(haversine_distance(orig_lat, orig_lon, dest_lat, dest_lon), 2)
        duration_min = MarineOperationsService.estimate_duration(dist_km, speed)

        op_id = operation_data.get("operation_id") or MarineOperationsService.generate_operation_id()

        operation = MarineOperation(
            operation_id=op_id,
            owner_sub=owner_sub,
            operation_type=operation_data.get("operation_type", "TRANSIT"),
            vessel_type=operation_data.get("vessel_type", "FISHING_VESSEL"),
            vessel_name=operation_data.get("vessel_name"),
            origin_latitude=orig_lat,
            origin_longitude=orig_lon,
            destination_latitude=dest_lat,
            destination_longitude=dest_lon,
            planned_departure_at=operation_data.get("planned_departure_at"),
            estimated_speed_kmh=speed,
            estimated_distance_km=dist_km,
            estimated_duration_minutes=duration_min,
            operational_status=operation_data.get("operational_status", "PLANNED"),
            notes=operation_data.get("notes"),
            source=operation_data.get("source", "MANUAL_INPUT"),
            data_type=operation_data.get("data_type", "PLANNED"),
        )
        db.add(operation)
        db.commit()
        db.refresh(operation)
        return operation

    @staticmethod
    def get_operations(
        db: Session,
        limit: int = 50,
        offset: int = 0,
        operation_type: Optional[str] = None,
        operational_status: Optional[str] = None,
        owner_sub: Optional[str] = None,
        is_admin: bool = False,
    ) -> List[MarineOperation]:
        """
        Retrieves paginated marine operations with optional filters.
        """
        query = db.query(MarineOperation)
        if not is_admin:
            query = query.filter(MarineOperation.owner_sub == owner_sub)
        if operation_type:
            query = query.filter(MarineOperation.operation_type == operation_type)
        if operational_status:
            query = query.filter(MarineOperation.operational_status == operational_status)
        return query.order_by(MarineOperation.created_at.desc()).offset(offset).limit(limit).all()

    @staticmethod
    def get_operation_by_id(
        db: Session,
        operation_id: str,
        owner_sub: Optional[str] = None,
        is_admin: bool = False,
    ) -> Optional[MarineOperation]:
        """
        Retrieves a single operation by its operation_id string.
        """
        query = db.query(MarineOperation).filter(MarineOperation.operation_id == operation_id)
        if not is_admin:
            query = query.filter(MarineOperation.owner_sub == owner_sub)
        return query.first()

    @staticmethod
    def update_operation(
        db: Session,
        operation_id: str,
        update_data: Dict[str, Any],
        owner_sub: Optional[str] = None,
        is_admin: bool = False,
    ) -> Optional[MarineOperation]:
        """
        Updates an existing operation and recalculates distance/duration if coordinates or speed changed.
        """
        query = db.query(MarineOperation).filter(MarineOperation.operation_id == operation_id)
        if not is_admin:
            query = query.filter(MarineOperation.owner_sub == owner_sub)
        operation = query.first()
        if not operation:
            return None

        # Apply updates
        coords_changed = False
        for field, value in update_data.items():
            if field == "owner_sub":
                continue
            if value is not None and hasattr(operation, field):
                setattr(operation, field, value)
                if field in ("origin_latitude", "origin_longitude", "destination_latitude", "destination_longitude", "estimated_speed_kmh"):
                    coords_changed = True

        if coords_changed:
            dist_km = round(haversine_distance(
                operation.origin_latitude,
                operation.origin_longitude,
                operation.destination_latitude,
                operation.destination_longitude,
            ), 2)
            operation.estimated_distance_km = dist_km
            operation.estimated_duration_minutes = MarineOperationsService.estimate_duration(
                dist_km,
                operation.estimated_speed_kmh,
            )

        db.commit()
        db.refresh(operation)
        return operation

    @staticmethod
    def assess_operation(
        db: Session,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
        speed_kmh: Optional[float] = None,
        operation_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Deterministic operational assessment combining Geo-Spatial, Disaster & Safety,
        Weather, and Marine Conditions layers.
        """
        current_time = now or datetime.now(timezone.utc)
        reasons: List[str] = []
        evidence: List[Dict[str, Any]] = []

        # 1. Distance and Duration
        dist_res = MarineOperationsService.calculate_distance(origin_lat, origin_lon, dest_lat, dest_lon)
        dist_km = dist_res["distance_km"]
        dist_nm = dist_res["distance_nautical_miles"]
        duration_min = MarineOperationsService.estimate_duration(dist_km, speed_kmh)

        # 2. Geo-Spatial Navigation Assessment (Restricted & Protected Zones)
        nav_res = NavigationService.assess_route(db, origin_lat, origin_lon, dest_lat, dest_lon)

        # 3. PostGIS Route Line Geometry for Hazard Zone Intersections
        orig_pt = func.ST_SetSRID(func.ST_MakePoint(origin_lon, origin_lat), 4326)
        dest_pt = func.ST_SetSRID(func.ST_MakePoint(dest_lon, dest_lat), 4326)
        line_geom = func.ST_MakeLine(orig_pt, dest_pt)

        # Query active Hazard Zones intersecting the navigation line
        intersecting_hazards = (
            db.query(HazardZone)
            .filter(HazardZone.is_active.is_(True))
            .filter(
                or_(
                    HazardZone.effective_until.is_(None),
                    HazardZone.effective_until >= current_time,
                )
            )
            .filter(
                or_(
                    func.ST_Intersects(HazardZone.geometry, line_geom),
                    func.ST_Contains(HazardZone.geometry, orig_pt),
                    func.ST_Contains(HazardZone.geometry, dest_pt),
                )
            )
            .all()
        )

        hazard_intersect = len(intersecting_hazards) > 0
        hazard_names = [f"{h.name} ({h.hazard_type}, {h.severity})" for h in intersecting_hazards]

        route_assessment_payload = {
            "navigation_status": nav_res["navigation_status"],
            "restricted_zone_intersection": nav_res["restricted_zone_intersection"],
            "protected_zone_intersection": nav_res["protected_zone_intersection"],
            "hazard_intersection": hazard_intersect,
            "origin_in_restricted_zone": nav_res["origin_in_restricted_zone"],
            "destination_in_restricted_zone": nav_res["destination_in_restricted_zone"],
            "origin_in_protected_zone": nav_res["origin_in_protected_zone"],
            "destination_in_protected_zone": nav_res["destination_in_protected_zone"],
            "intersecting_restricted_zones": nav_res["intersecting_restricted_zones"],
            "intersecting_protected_zones": nav_res["intersecting_protected_zones"],
            "intersecting_hazard_zones": hazard_names,
        }

        # 4. Disaster & Safety Alerts in Proximity (origin, destination, midpoint)
        mid_lat = (origin_lat + dest_lat) / 2.0
        mid_lon = (origin_lon + dest_lon) / 2.0
        search_radius = max(dist_km / 2.0, 50.0)

        active_alerts = DisasterService.get_alerts(
            db=db,
            latitude=mid_lat,
            longitude=mid_lon,
            radius_km=min(search_radius, 500.0),
            active_only=True,
            now=current_time,
        )

        # 5. Nearby Cyclone Activity
        cyclones = DisasterService.get_cyclone_tracks(
            db=db,
            latitude=mid_lat,
            longitude=mid_lon,
            radius_km=max(search_radius, 300.0),
            active_only=True,
            now=current_time,
        )

        # 6. Safe Port Refuges
        nearest_ports_orig = GeoSpatialService.get_nearby_ports(db, origin_lat, origin_lon, radius_km=300.0, active_only=True)
        nearest_ports_dest = GeoSpatialService.get_nearby_ports(db, dest_lat, dest_lon, radius_km=300.0, active_only=True)
        combined_ports = {p["id"]: p for p in (nearest_ports_orig[:2] + nearest_ports_dest[:2])}
        safe_ports_list = list(combined_ports.values())

        # 7. Route-Wide Marine Conditions & Weather Telemetry (Origin, Midpoint, Destination, Segments)
        sample_points = MarineOperationsService._sample_route_points(
            origin_lat, origin_lon, dest_lat, dest_lon, dist_km
        )
        route_segments_sampled: List[Dict[str, Any]] = []
        marine_candidates: List[Tuple[str, MarineObservation, str]] = []
        weather_candidates: List[Tuple[str, WeatherObservation, str]] = []

        marine_geom = func.ST_SetSRID(func.ST_MakePoint(MarineObservation.longitude, MarineObservation.latitude), 4326)
        weather_geom = func.ST_SetSRID(func.ST_MakePoint(WeatherObservation.longitude, WeatherObservation.latitude), 4326)

        obs_cache = getattr(db, "info", {}).get("obs_cache") if hasattr(db, "info") else None

        for pos_label, s_lat, s_lon in sample_points:
            s_geog = func.cast(func.ST_SetSRID(func.ST_MakePoint(s_lon, s_lat), 4326), Geography)

            def _query_m(geog=s_geog):
                rows = (
                    db.query(MarineObservation)
                    .filter(func.ST_DWithin(func.cast(marine_geom, Geography), geog, 100000.0))
                    .order_by(MarineObservation.observed_at.desc())
                    .limit(3)
                    .all()
                )
                for r in rows:
                    try:
                        db.expunge(r)
                    except Exception:
                        pass
                return rows

            def _query_w(geog=s_geog):
                rows = (
                    db.query(WeatherObservation)
                    .filter(func.ST_DWithin(func.cast(weather_geom, Geography), geog, 100000.0))
                    .order_by(WeatherObservation.observed_at.desc())
                    .limit(3)
                    .all()
                )
                for r in rows:
                    try:
                        db.expunge(r)
                    except Exception:
                        pass
                return rows

            if obs_cache is not None:
                m_obs = obs_cache.get_or_fetch(
                    ("MarineObservation_list", float(s_lat), float(s_lon), 100000.0, 3),
                    _query_m,
                )
                w_obs = obs_cache.get_or_fetch(
                    ("WeatherObservation_list", float(s_lat), float(s_lon), 100000.0, 3),
                    _query_w,
                )
            else:
                m_obs = _query_m()
                w_obs = _query_w()
            for m in m_obs:
                m_fresh = evaluate_freshness(m.observed_at, current_time=current_time)
                marine_candidates.append((pos_label, m, m_fresh))
            for w in w_obs:
                w_fresh = evaluate_freshness(w.observed_at, current_time=current_time)
                weather_candidates.append((pos_label, w, w_fresh))
            route_segments_sampled.append({
                "position": pos_label,
                "latitude": round(s_lat, 4),
                "longitude": round(s_lon, 4),
                "marine_observations_found": len(m_obs),
                "weather_observations_found": len(w_obs),
            })

        marine_payload = None
        weather_payload = None
        freshness_audit: Dict[str, Any] = {}

        latest_marine = marine_candidates[0][1] if marine_candidates else None
        if latest_marine:
            marine_freshness = marine_candidates[0][2]
            freshness_audit["marine_conditions"] = marine_freshness
            marine_payload = {
                "wave_height_m": latest_marine.wave_height_m,
                "wave_period_s": latest_marine.wave_period_s,
                "swell_wave_height_m": latest_marine.swell_wave_height_m,
                "ocean_current_velocity_kmh": latest_marine.ocean_current_velocity_kmh,
                "sea_surface_temperature_c": latest_marine.sea_surface_temperature_c,
                "observed_at": latest_marine.observed_at.isoformat(),
                "source": latest_marine.source,
                "freshness": marine_freshness,
                "route_position": marine_candidates[0][0],
            }
            evidence.append({
                "source": latest_marine.source,
                "source_type": "OBSERVATION",
                "timestamp": latest_marine.observed_at.isoformat(),
                "metric": f"Wave Height: {latest_marine.wave_height_m}m, Swell: {latest_marine.swell_wave_height_m}m",
            })
        else:
            freshness_audit["marine_conditions"] = FreshnessCategory.UNKNOWN

        latest_weather = weather_candidates[0][1] if weather_candidates else None
        if latest_weather:
            weather_freshness = weather_candidates[0][2]
            freshness_audit["weather_conditions"] = weather_freshness
            weather_payload = {
                "temperature_c": latest_weather.temperature_c,
                "wind_speed_kmh": latest_weather.wind_speed_kmh,
                "wind_direction_deg": latest_weather.wind_direction_deg,
                "precipitation_mm": latest_weather.precipitation_mm,
                "observed_at": latest_weather.observed_at.isoformat(),
                "source": latest_weather.source,
                "freshness": weather_freshness,
                "route_position": weather_candidates[0][0],
            }
            evidence.append({
                "source": latest_weather.source,
                "source_type": "OBSERVATION",
                "timestamp": latest_weather.observed_at.isoformat(),
                "metric": f"Wind Speed: {latest_weather.wind_speed_kmh} km/h, Temp: {latest_weather.temperature_c}°C",
            })
        else:
            freshness_audit["weather_conditions"] = FreshnessCategory.UNKNOWN

        # 8. Deterministic Operational Decision Rules
        # Severity hierarchy: BLOCKED > WARNING > CAUTION > INSUFFICIENT_DATA > ASSESSED
        is_blocked = False
        is_warning = False
        is_caution = False

        # Rule 1: Restricted Zone Intersection -> BLOCKED
        if nav_res["restricted_zone_intersection"] or nav_res["origin_in_restricted_zone"] or nav_res["destination_in_restricted_zone"]:
            is_blocked = True
            reasons.extend(nav_res["reasons"])

        # Rule 2: Critical alerts affecting route -> BLOCKED
        for alert in active_alerts:
            sev = alert.get("severity", "").upper()
            title = alert.get("title", "")
            source = alert.get("source", "Official")
            evidence.append({
                "source": source,
                "source_type": alert.get("source_category", "OFFICIAL"),
                "timestamp": alert.get("issued_at").isoformat() if hasattr(alert.get("issued_at"), "isoformat") else str(alert.get("issued_at")),
                "metric": f"Alert {alert.get('alert_type')} ({sev})",
            })
            if sev == "CRITICAL":
                is_blocked = True
                reasons.append(f"Operation blocked by active CRITICAL safety advisory: {title} ({source}).")
            elif sev == "WARNING":
                is_warning = True
                reasons.append(f"Active WARNING along operational corridor: {title} ({source}).")
            elif sev in ("CAUTION", "INFO"):
                is_caution = True
                reasons.append(f"Active CAUTION advisory in operational sector: {title} ({source}).")

        # Rule 3: Hazard Zone Intersections
        for hz in intersecting_hazards:
            sev = hz.severity.upper()
            evidence.append({
                "source": hz.source,
                "source_type": hz.source_category,
                "timestamp": hz.created_at.isoformat(),
                "metric": f"Hazard {hz.hazard_type} ({sev})",
            })
            if sev == "CRITICAL":
                is_blocked = True
                reasons.append(f"Route path intersects critical hazard zone: '{hz.name}' ({hz.hazard_type}).")
            elif sev == "WARNING":
                is_warning = True
                reasons.append(f"Route path intersects active warning hazard zone: '{hz.name}' ({hz.hazard_type}).")
            else:
                is_caution = True
                reasons.append(f"Route path traverses caution hazard zone: '{hz.name}' ({hz.hazard_type}).")

        # Rule 4: Protected Zone Intersections -> CAUTION
        if nav_res["protected_zone_intersection"] or nav_res["origin_in_protected_zone"] or nav_res["destination_in_protected_zone"]:
            if not is_blocked:
                is_caution = True
                reasons.extend([r for r in nav_res["reasons"] if "marine protected" in r.lower()])

        # Rule 5: Cyclone proximity
        for cyc in cyclones:
            dist = cyc.get("distance_km", 999.0)
            c_name = cyc.get("name", "Unnamed")
            c_class = cyc.get("classification", "CYCLONIC_STORM")
            evidence.append({
                "source": cyc.get("source", "IMD"),
                "source_type": cyc.get("source_category", "OFFICIAL"),
                "timestamp": cyc.get("observed_at").isoformat() if hasattr(cyc.get("observed_at"), "isoformat") else str(cyc.get("observed_at")),
                "metric": f"Cyclone {c_name} ({c_class}) at {dist}km",
            })
            if dist <= 150.0:
                is_blocked = True
                reasons.append(f"Severe cyclone danger: '{c_name}' ({c_class}) positioned {dist} km from route corridor.")
            elif dist <= 300.0:
                is_warning = True
                reasons.append(f"Cyclone warning: '{c_name}' ({c_class}) located within {dist} km of operational sector.")

        # Rule 6: Weather & Marine threshold checks
        if latest_marine and latest_marine.wave_height_m and latest_marine.wave_height_m >= 3.5:
            is_warning = True
            reasons.append(f"Adverse sea state: observed wave height of {latest_marine.wave_height_m}m exceeds safe operational limits.")

        if latest_weather and latest_weather.wind_speed_kmh and latest_weather.wind_speed_kmh >= 55.0:
            is_warning = True
            reasons.append(f"High wind warning: sustained wind speed of {latest_weather.wind_speed_kmh} km/h detected.")

        # Evaluate Final Operational Status & Confidence
        has_fresh_telemetry = (
            freshness_audit.get("marine_conditions") in (FreshnessCategory.FRESH, FreshnessCategory.AGING)
            or freshness_audit.get("weather_conditions") in (FreshnessCategory.FRESH, FreshnessCategory.AGING)
        )

        if is_blocked:
            operational_status = "BLOCKED"
            confidence = "HIGH"
        elif is_warning:
            operational_status = "WARNING"
            confidence = "HIGH"
        elif is_caution:
            operational_status = "CAUTION"
            confidence = "HIGH" if has_fresh_telemetry else "MEDIUM"
        else:
            # Zero hazards found
            if not has_fresh_telemetry:
                operational_status = "INSUFFICIENT_DATA"
                confidence = "LOW"
                reasons.append(
                    "No active regulatory restrictions or emergency alerts recorded, but verified ocean telemetry "
                    "coverage is missing or unverified for this corridor. Cannot confirm operational readiness."
                )
            else:
                operational_status = "ASSESSED"
                confidence = "HIGH"
                reasons.append(
                    f"Direct navigation corridor ({dist_km} km) assessed against active spatial zones and telemetry. "
                    "Conditions meet standard operational thresholds. Vessel master retains ultimate navigational command."
                )

        if duration_min is None:
            reasons.append("Transit duration estimation unavailable because vessel cruising speed was not specified.")

        if dist_km > 800.0:
            reasons.append(
                f"Route length ({dist_km} km) exceeds the 8-segment sampling cap; intermediate intervals beyond 100 km spacing may remain unsampled."
            )

        risk_dimensions, provider_conflicts, risk_level, evidence_status = MarineOperationsService._build_risk_dimensions(
            marine_candidates=marine_candidates,
            weather_candidates=weather_candidates,
            is_blocked=is_blocked,
            is_warning=is_warning,
            is_caution=is_caution,
            nav_res=nav_res,
            cyclones=cyclones,
            active_alerts=active_alerts,
            intersecting_hazards=intersecting_hazards,
        )

        return {
            "operation_id": operation_id,
            "origin": {"latitude": origin_lat, "longitude": origin_lon},
            "destination": {"latitude": dest_lat, "longitude": dest_lon},
            "distance_km": dist_km,
            "distance_nautical_miles": dist_nm,
            "estimated_speed_kmh": speed_kmh,
            "estimated_duration_minutes": duration_min,
            "route_assessment": route_assessment_payload,
            "marine_conditions": marine_payload,
            "weather_conditions": weather_payload,
            "active_alerts": active_alerts,
            "cyclone_activity": cyclones,
            "nearest_safe_ports": safe_ports_list,
            "operational_status": operational_status,
            "risk_level": risk_level,
            "evidence_status": evidence_status,
            "risk_dimensions": risk_dimensions,
            "route_segments_sampled": route_segments_sampled,
            "provider_conflicts": provider_conflicts,
            "data_freshness": freshness_audit,
            "confidence": confidence,
            "reasons": reasons,
            "evidence": evidence,
            "assessment_timestamp": current_time,
        }

    @staticmethod
    def _sample_route_points(
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
        dist_km: float,
    ) -> List[Tuple[str, float, float]]:
        points: List[Tuple[str, float, float]] = [("origin", origin_lat, origin_lon)]
        if dist_km > 100.0:
            segments = min(8, max(2, int(dist_km // 100.0)))
            for idx in range(1, segments):
                frac = idx / segments
                lat = origin_lat + (dest_lat - origin_lat) * frac
                lon = origin_lon + (dest_lon - origin_lon) * frac
                label = "midpoint" if idx == segments // 2 else f"segment_{idx}"
                points.append((label, lat, lon))
        else:
            points.append(("midpoint", (origin_lat + dest_lat) / 2.0, (origin_lon + dest_lon) / 2.0))
        points.append(("destination", dest_lat, dest_lon))
        return points

    @staticmethod
    def _build_risk_dimensions(
        *,
        marine_candidates: List[Tuple[str, Any, str]],
        weather_candidates: List[Tuple[str, Any, str]],
        is_blocked: bool,
        is_warning: bool,
        is_caution: bool,
        nav_res: Dict[str, Any],
        cyclones: List[Dict[str, Any]],
        active_alerts: List[Dict[str, Any]],
        intersecting_hazards: List[Any],
    ) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]], str, str]:
        dimensions: Dict[str, Dict[str, Any]] = {}
        conflicts: List[Dict[str, Any]] = []

        # 1. wave_swell
        wave_obs = [
            (pos, m.wave_height_m, m.source, m.observed_at, fresh)
            for pos, m, fresh in marine_candidates
            if m.wave_height_m is not None
        ]
        if not wave_obs:
            dimensions["wave_swell"] = {
                "level": "UNKNOWN",
                "value": None,
                "unit": "m",
                "source": None,
                "observed_at": None,
                "freshness": FreshnessCategory.UNKNOWN,
                "status": "UNAVAILABLE",
                "route_position": None,
                "reason": "No wave height observation available along route.",
                "conflicting_observations": [],
            }
        else:
            fresh_waves = [o for o in wave_obs if o[4] in (FreshnessCategory.FRESH, FreshnessCategory.AGING)]
            chosen = fresh_waves[0] if fresh_waves else wave_obs[0]
            by_src: Dict[str, Tuple[str, float, str, Any, str]] = {}
            for o in fresh_waves:
                if o[2] not in by_src:
                    by_src[o[2]] = o
            if len(by_src) > 1:
                import os
                tol_m = float(os.getenv("RISK_WAVE_CONFLICT_TOLERANCE_M", "1.0"))
                max_dt_h = float(os.getenv("RISK_CONFLICT_MAX_AGE_DIFF_HOURS", "6.0"))
                vals = [v[1] for v in by_src.values()]
                times = [ensure_utc(v[3]) for v in by_src.values() if v[3] is not None]
                within_window = len(times) < 2 or (max(times) - min(times)).total_seconds() <= max_dt_h * 3600.0
                if within_window and (max(vals) - min(vals) >= tol_m):
                    conflict_list = [
                        {"source": v[2], "value": v[1], "unit": "m", "observed_at": v[3].isoformat(), "route_position": v[0]}
                        for v in by_src.values()
                    ]
                    conflicts.append({"dimension": "wave_swell", "observations": conflict_list})
                    dimensions["wave_swell"] = {
                        "level": "WARNING" if max(vals) >= 3.5 else "CAUTION",
                        "value": chosen[1],
                        "unit": "m",
                        "source": chosen[2],
                        "observed_at": chosen[3],
                        "freshness": chosen[4],
                        "status": "CONFLICTED",
                        "route_position": chosen[0],
                        "reason": "Conflicting wave height observations across providers.",
                        "conflicting_observations": conflict_list,
                    }
            if "wave_swell" not in dimensions:
                is_stale = chosen[4] not in (FreshnessCategory.FRESH, FreshnessCategory.AGING)
                lvl = "UNKNOWN" if is_stale else ("WARNING" if chosen[1] >= 3.5 else "LOW")
                dimensions["wave_swell"] = {
                    "level": lvl,
                    "value": chosen[1],
                    "unit": "m",
                    "source": chosen[2],
                    "observed_at": chosen[3],
                    "freshness": chosen[4],
                    "status": "STALE" if is_stale else "ASSESSED",
                    "route_position": chosen[0],
                    "reason": "Wave height exceeds 3.5m threshold." if lvl == "WARNING" else ("Stale wave observation." if is_stale else "Wave height within standard operational limits."),
                    "conflicting_observations": [],
                }

        # 2. wind
        wind_obs = [
            (pos, w.wind_speed_kmh, w.source, w.observed_at, fresh)
            for pos, w, fresh in weather_candidates
            if w.wind_speed_kmh is not None
        ]
        if not wind_obs:
            dimensions["wind"] = {
                "level": "UNKNOWN",
                "value": None,
                "unit": "km/h",
                "source": None,
                "observed_at": None,
                "freshness": FreshnessCategory.UNKNOWN,
                "status": "UNAVAILABLE",
                "route_position": None,
                "reason": "No wind speed observation available along route.",
                "conflicting_observations": [],
            }
        else:
            fresh_winds = [o for o in wind_obs if o[4] in (FreshnessCategory.FRESH, FreshnessCategory.AGING)]
            chosen = fresh_winds[0] if fresh_winds else wind_obs[0]
            is_stale = chosen[4] not in (FreshnessCategory.FRESH, FreshnessCategory.AGING)
            lvl = "UNKNOWN" if is_stale else ("WARNING" if chosen[1] >= 55.0 else "LOW")
            dimensions["wind"] = {
                "level": lvl,
                "value": chosen[1],
                "unit": "km/h",
                "source": chosen[2],
                "observed_at": chosen[3],
                "freshness": chosen[4],
                "status": "STALE" if is_stale else "ASSESSED",
                "route_position": chosen[0],
                "reason": "Wind speed exceeds 55 km/h threshold." if lvl == "WARNING" else ("Stale wind observation." if is_stale else "Wind speed within standard operational limits."),
                "conflicting_observations": [],
            }

        # 3. ocean_current, sea_surface_temperature & visibility (no invented thresholds)
        curr_obs = [(pos, m.ocean_current_velocity_kmh, m.source, m.observed_at, fresh) for pos, m, fresh in marine_candidates if m.ocean_current_velocity_kmh is not None]
        if not curr_obs:
            curr_status, curr_reason = "UNAVAILABLE", "No ocean current observation available."
        elif curr_obs[0][4] not in (FreshnessCategory.FRESH, FreshnessCategory.AGING):
            curr_status, curr_reason = "STALE", "Ocean current observation is stale; no validated operational threshold configured."
        else:
            curr_status, curr_reason = "NOT_APPLICABLE", "Observed current velocity recorded; no validated operational threshold configured."
        dimensions["ocean_current"] = {
            "level": "UNKNOWN",
            "value": curr_obs[0][1] if curr_obs else None,
            "unit": "km/h",
            "source": curr_obs[0][2] if curr_obs else None,
            "observed_at": curr_obs[0][3] if curr_obs else None,
            "freshness": curr_obs[0][4] if curr_obs else FreshnessCategory.UNKNOWN,
            "status": curr_status,
            "route_position": curr_obs[0][0] if curr_obs else None,
            "reason": curr_reason,
            "conflicting_observations": [],
        }

        sst_obs = [(pos, m.sea_surface_temperature_c, m.source, m.observed_at, fresh) for pos, m, fresh in marine_candidates if m.sea_surface_temperature_c is not None]
        if not sst_obs:
            sst_status, sst_reason = "UNAVAILABLE", "No SST observation available."
        elif sst_obs[0][4] not in (FreshnessCategory.FRESH, FreshnessCategory.AGING):
            sst_status, sst_reason = "STALE", "SST observation is stale; no operational safety threshold applied."
        else:
            sst_status, sst_reason = "NOT_APPLICABLE", "Observed SST recorded; no operational safety threshold applied."
        dimensions["sea_surface_temperature"] = {
            "level": "UNKNOWN",
            "value": sst_obs[0][1] if sst_obs else None,
            "unit": "°C",
            "source": sst_obs[0][2] if sst_obs else None,
            "observed_at": sst_obs[0][3] if sst_obs else None,
            "freshness": sst_obs[0][4] if sst_obs else FreshnessCategory.UNKNOWN,
            "status": sst_status,
            "route_position": sst_obs[0][0] if sst_obs else None,
            "reason": sst_reason,
            "conflicting_observations": [],
        }

        dimensions["visibility"] = {
            "level": "UNKNOWN",
            "value": None,
            "unit": "km",
            "source": None,
            "observed_at": None,
            "freshness": FreshnessCategory.UNKNOWN,
            "status": "UNAVAILABLE",
            "route_position": None,
            "reason": "Visibility observation is not available in current telemetry models.",
            "conflicting_observations": [],
        }

        # 4. spatial_zones
        if nav_res["restricted_zone_intersection"] or nav_res["origin_in_restricted_zone"] or nav_res["destination_in_restricted_zone"]:
            sp_lvl, sp_reason = "CRITICAL", "Route intersects restricted maritime zone."
        elif nav_res["protected_zone_intersection"] or nav_res["origin_in_protected_zone"] or nav_res["destination_in_protected_zone"]:
            sp_lvl, sp_reason = "CAUTION", "Route intersects marine protected zone."
        else:
            sp_lvl, sp_reason = "LOW", "No restricted or protected zone intersections detected."
        dimensions["spatial_zones"] = {
            "level": sp_lvl,
            "value": None,
            "unit": None,
            "source": "PostGIS",
            "observed_at": None,
            "freshness": FreshnessCategory.FRESH,
            "status": "ASSESSED",
            "route_position": "route",
            "reason": sp_reason,
            "conflicting_observations": [],
        }

        # 5. cyclone_hazard
        if is_blocked and (cyclones or active_alerts or intersecting_hazards):
            ch_lvl, ch_reason = "CRITICAL", "Critical cyclone, alert, or hazard zone affects route."
        elif is_warning and (cyclones or active_alerts or intersecting_hazards):
            ch_lvl, ch_reason = "WARNING", "Warning-level cyclone, alert, or hazard zone affects route."
        elif is_caution and (active_alerts or intersecting_hazards):
            ch_lvl, ch_reason = "CAUTION", "Caution-level alert or hazard zone affects route."
        else:
            ch_lvl, ch_reason = "LOW", "No active cyclone, alert, or hazard zone intersections."
        dimensions["cyclone_hazard"] = {
            "level": ch_lvl,
            "value": None,
            "unit": None,
            "source": "DisasterService",
            "observed_at": None,
            "freshness": FreshnessCategory.FRESH,
            "status": "ASSESSED",
            "route_position": "route",
            "reason": ch_reason,
            "conflicting_observations": [],
        }

        # Overall risk_level & evidence_status
        severity_rank = {"CRITICAL": 4, "WARNING": 3, "CAUTION": 2, "LOW": 1, "UNKNOWN": 0}
        assessed_levels = [d["level"] for d in dimensions.values() if d["status"] in ("ASSESSED", "CONFLICTED") and d["level"] != "UNKNOWN"]
        wave_ok = dimensions["wave_swell"]["status"] in ("ASSESSED", "CONFLICTED")
        wind_ok = dimensions["wind"]["status"] in ("ASSESSED", "CONFLICTED")
        zones_ok = dimensions["spatial_zones"]["status"] == "ASSESSED"
        cyclone_ok = dimensions["cyclone_hazard"]["status"] == "ASSESSED"

        if wave_ok and wind_ok and zones_ok and cyclone_ok:
            evidence_status = "SUFFICIENT"
        elif wave_ok or wind_ok:
            evidence_status = "PARTIAL"
        else:
            evidence_status = "INSUFFICIENT"

        if not wave_ok and not wind_ok and not any(l in ("CRITICAL", "WARNING", "CAUTION") for l in assessed_levels):
            risk_level = "UNKNOWN"
        else:
            risk_level = max(assessed_levels, key=lambda l: severity_rank.get(l, 0)) if assessed_levels else "UNKNOWN"

        return dimensions, conflicts, risk_level, evidence_status

    @staticmethod
    def assess_departure(
        db: Session,
        origin_lat: float,
        origin_lon: float,
        dest_lat: float,
        dest_lon: float,
        departure_at: datetime,
        speed_kmh: Optional[float] = None,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """
        Evaluates planned departure timing against temporal warnings, forecast validity windows,
        and operational route constraints.
        """
        current_time = now or datetime.now(timezone.utc)
        dist_res = MarineOperationsService.calculate_distance(origin_lat, origin_lon, dest_lat, dest_lon)
        dist_km = dist_res["distance_km"]
        dist_nm = dist_res["distance_nautical_miles"]
        duration_min = MarineOperationsService.estimate_duration(dist_km, speed_kmh)

        arrival_at = None
        if duration_min is not None:
            arrival_at = departure_at + timedelta(minutes=duration_min)

        # Base operational assessment
        base_assessment = MarineOperationsService.assess_operation(
            db=db,
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            speed_kmh=speed_kmh,
            now=current_time,
        )

        warnings: List[str] = []
        dep_reasons: List[str] = list(base_assessment["reasons"])

        # Check if departure time is in the past
        dep_utc = ensure_utc(departure_at)
        now_utc = ensure_utc(current_time)

        if dep_utc and now_utc and dep_utc < now_utc - timedelta(minutes=10):
            warnings.append(f"Departure time '{departure_at.isoformat()}' is in the past.")

        # Temporal check against active alerts effective windows
        for alert in base_assessment["active_alerts"]:
            eff_until_utc = ensure_utc(alert.get("effective_until"))
            if eff_until_utc and dep_utc and dep_utc <= eff_until_utc:
                warnings.append(
                    f"Planned departure overlaps with active alert: '{alert.get('title')}' (effective until {eff_until_utc})."
                )

        status = base_assessment["operational_status"]
        if warnings and status == "ASSESSED":
            status = "CAUTION"

        overall_freshness = "FRESH" if base_assessment["confidence"] == "HIGH" else "INSUFFICIENT_DATA"

        return {
            "origin": {"latitude": origin_lat, "longitude": origin_lon},
            "destination": {"latitude": dest_lat, "longitude": dest_lon},
            "departure_at": departure_at,
            "estimated_arrival_at": arrival_at,
            "distance_km": dist_km,
            "distance_nautical_miles": dist_nm,
            "estimated_speed_kmh": speed_kmh,
            "estimated_duration_minutes": duration_min,
            "operational_status": status,
            "route_assessment": base_assessment["route_assessment"],
            "marine_conditions": base_assessment["marine_conditions"],
            "weather_conditions": base_assessment["weather_conditions"],
            "active_alerts": base_assessment["active_alerts"],
            "warnings": warnings,
            "reasons": dep_reasons,
            "confidence": base_assessment["confidence"],
            "data_freshness": overall_freshness,
            "assessment_timestamp": current_time,
        }
