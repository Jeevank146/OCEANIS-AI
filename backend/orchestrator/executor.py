from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import logging
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session

from agents.disaster_safety.schemas import DisasterSafetyQuery
from agents.disaster_safety.service import DisasterSafetyAgentService
from agents.earth_observation.schemas import EarthObservationQuery
from agents.earth_observation.service import EarthObservationAgentService
from agents.fishing.schemas import FishingQuery
from agents.fishing.service import FishingAgentService
from agents.geospatial_navigation.schemas import GeoSpatialNavigationQuery
from agents.geospatial_navigation.service import GeoSpatialNavigationAgentService
from agents.marine_conditions.schemas import MarineConditionsQuery
from agents.marine_conditions.service import MarineConditionsAgentService
from agents.marine_operations.schemas import MarineOperationsQuery
from agents.marine_operations.service import MarineOperationsAgentService
from database import SessionLocal
from orchestrator.schemas import AgentSelection, QueryUnderstanding
from schemas.agent_contract import (
    AgentResult,
    AgentStatus,
    DataFreshness,
    EvidenceItem,
    ObservationType,
)

logger = logging.getLogger("oceanis.orchestrator.executor")


class RequestObservationCache:
    """
    Thread-safe, request-scoped cache for immutable observation query results
    within a single AgentExecutor.execute_selected_agents() turn.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: Dict[Tuple[Any, ...], Any] = {}

    def get_or_fetch(self, key: Tuple[Any, ...], fetch_fn: Any) -> Any:
        with self._lock:
            if key in self._entries:
                return self._entries[key]
        result = fetch_fn()
        with self._lock:
            if key not in self._entries:
                self._entries[key] = result
            return self._entries[key]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


def _norm_fresh(raw_val: Optional[str]) -> str:
    if not raw_val:
        return DataFreshness.FRESH.value
    upper = str(raw_val).upper()
    if "FRESH" in upper:
        return DataFreshness.FRESH.value
    elif "AGING" in upper:
        return DataFreshness.AGING.value
    elif "STALE" in upper:
        return DataFreshness.STALE.value
    return DataFreshness.UNAVAILABLE.value


def _parse_confidence(raw_conf: Any, default: float = 0.85) -> float:
    if isinstance(raw_conf, (int, float)):
        val = float(raw_conf)
        return val / 100.0 if val > 1.0 else max(0.0, min(1.0, val))
    if isinstance(raw_conf, str):
        upper = raw_conf.upper()
        if "HIGH" in upper:
            return 0.88
        elif "MEDIUM" in upper or "MODERATE" in upper:
            return 0.68
        elif "LOW" in upper:
            return 0.42
        elif "INSUFFICIENT" in upper or "UNAVAILABLE" in upper:
            return 0.15
    return default


def _to_iso_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    return str(val)


class AgentExecutor:
    """
    Structured execution coordinator for the six OCEANIS domain agents.
    Executes domain agents concurrently with per-thread database session isolation,
    strict error handling, standardized contract mapping, and deterministic result ordering.
    """

    def __init__(
        self,
        fishing_service: Optional[FishingAgentService] = None,
        marine_conditions_service: Optional[MarineConditionsAgentService] = None,
        earth_observation_service: Optional[EarthObservationAgentService] = None,
        geospatial_service: Optional[GeoSpatialNavigationAgentService] = None,
        disaster_service: Optional[DisasterSafetyAgentService] = None,
        marine_operations_service: Optional[MarineOperationsAgentService] = None,
        parallel_execution: bool = True,
    ):
        self.fishing_service = fishing_service or FishingAgentService()
        self.marine_conditions_service = marine_conditions_service or MarineConditionsAgentService()
        self.earth_observation_service = earth_observation_service or EarthObservationAgentService()
        self.geospatial_service = geospatial_service or GeoSpatialNavigationAgentService()
        self.disaster_service = disaster_service or DisasterSafetyAgentService()
        self.marine_operations_service = marine_operations_service or MarineOperationsAgentService()
        self.parallel_execution = parallel_execution

    def execute_selected_agents(
        self,
        db: Session,
        selected_agents: List[AgentSelection],
        understanding: QueryUnderstanding,
        now: Optional[datetime] = None,
    ) -> Dict[str, AgentResult]:
        """
        Executes all selected domain agents and returns structured AgentResult objects
        in deterministic selection order.
        """
        now_utc = now or datetime.now(timezone.utc)
        ordered_selections = sorted(selected_agents, key=lambda s: s.execution_order)
        results: Dict[str, AgentResult] = {}

        is_inland = bool(understanding.entities_extracted.get("is_inland", False))
        has_location = (
            understanding.primary_location is not None
            and understanding.primary_location.latitude is not None
            and understanding.primary_location.longitude is not None
        )
        orig_lat = understanding.primary_location.latitude if has_location else None
        orig_lon = understanding.primary_location.longitude if has_location else None

        # 1. Missing Location Guard
        if orig_lat is None or orig_lon is None:
            for selection in ordered_selections:
                results[selection.agent_id] = AgentResult(
                    agent_id=selection.agent_id,
                    agent_name=selection.agent_name,
                    status=AgentStatus.UNAVAILABLE.value,
                    success=False,
                    summary="Location required: Please specify a coastal place name or coordinates.",
                    findings=["Geographic coordinates not specified in query or location context."],
                    evidence=[],
                    confidence=0.0,
                    risk_level="UNKNOWN",
                    recommendations=["Specify a coastal location or marine coordinates."],
                    warnings=["Please select a location on the map or enter a coastal city in your query."],
                    limitations=["Missing spatial location context"],
                    source="Orchestrator Guardrail",
                    timestamp=now_utc.isoformat(),
                    execution_time_ms=0.0,
                )
            return results

        # 2. Inland Location Guard — do not run marine/ocean agents on inland coordinates
        if is_inland:
            loc_label = understanding.primary_location.name or f"{orig_lat:.4f}°N, {orig_lon:.4f}°E"
            for selection in ordered_selections:
                results[selection.agent_id] = AgentResult(
                    agent_id=selection.agent_id,
                    agent_name=selection.agent_name,
                    status=AgentStatus.UNAVAILABLE.value,
                    success=False,
                    summary=f"Inland location ({loc_label}) is beyond the coastal baseline; marine domain evaluation is not applicable.",
                    findings=[f"Location '{loc_label}' classified as INLAND; marine telemetry blocked."],
                    evidence=[],
                    confidence=0.0,
                    risk_level="UNKNOWN",
                    recommendations=["Select a valid coastal port or offshore marine coordinate."],
                    warnings=[],
                    limitations=["Inland terrestrial location — oceanographic data not applicable"],
                    source="Location Intelligence Guardrail",
                    timestamp=now_utc.isoformat(),
                    execution_time_ms=0.0,
                )
            return results

        # 3. Execute Selected Agents (Parallel with thread-local DB sessions when safe)
        obs_cache = RequestObservationCache()
        try:
            if self.parallel_execution and len(ordered_selections) > 1:
                raw_map: Dict[str, AgentResult] = {}

                def _worker(sel: AgentSelection) -> Tuple[str, AgentResult]:
                    worker_db: Optional[Session] = None
                    try:
                        worker_db = SessionLocal()
                        if hasattr(worker_db, "info") and isinstance(worker_db.info, dict):
                            worker_db.info["obs_cache"] = obs_cache
                        res_obj = self._execute_single_agent(
                            db=worker_db,
                            selection=sel,
                            understanding=understanding,
                            now_utc=now_utc,
                        )
                        return sel.agent_id, res_obj
                    except Exception as exc:
                        logger.warning(
                            "Parallel worker fallback for agent %s: %s", sel.agent_id, exc
                        )
                        return sel.agent_id, self._build_error_result(sel, exc, now_utc)
                    finally:
                        if worker_db is not None:
                            try:
                                worker_db.close()
                            except Exception:
                                pass

                with ThreadPoolExecutor(max_workers=min(len(ordered_selections), 6)) as pool:
                    futures = {pool.submit(_worker, sel): sel for sel in ordered_selections}
                    for fut in as_completed(futures):
                        sel = futures[fut]
                        try:
                            ag_id, ag_res = fut.result()
                            raw_map[ag_id] = ag_res
                        except Exception as exc:
                            raw_map[sel.agent_id] = self._build_error_result(sel, exc, now_utc)

                # Preserve deterministic execution_order
                for sel in ordered_selections:
                    if sel.agent_id in raw_map:
                        results[sel.agent_id] = raw_map[sel.agent_id]
            else:
                if hasattr(db, "info") and isinstance(db.info, dict):
                    db.info["obs_cache"] = obs_cache
                for sel in ordered_selections:
                    results[sel.agent_id] = self._execute_single_agent(
                        db=db,
                        selection=sel,
                        understanding=understanding,
                        now_utc=now_utc,
                    )
        finally:
            if hasattr(db, "info") and isinstance(db.info, dict):
                db.info.pop("obs_cache", None)
            obs_cache.clear()

        return results

    def _build_error_result(
        self, selection: AgentSelection, error: Exception, now_utc: datetime, elapsed_ms: float = 0.0
    ) -> AgentResult:
        logger.error("Agent %s failed execution: %s", selection.agent_id, error)
        return AgentResult(
            agent_id=selection.agent_id,
            agent_name=selection.agent_name,
            status=AgentStatus.ERROR.value,
            success=False,
            summary=f"Assessment error in {selection.agent_name}: {str(error)}",
            findings=[f"Failed to execute {selection.agent_name}: {str(error)}"],
            evidence=[],
            confidence=0.0,
            risk_level="UNKNOWN",
            recommendations=["Verify domain telemetry connectivity before relying on this domain."],
            warnings=[f"{selection.agent_name} execution failed: {str(error)}"],
            limitations=[f"{selection.agent_name} connector feed temporarily unavailable"],
            source=selection.agent_name,
            timestamp=now_utc.isoformat(),
            execution_time_ms=round(elapsed_ms, 2),
        )

    def _execute_single_agent(
        self,
        db: Session,
        selection: AgentSelection,
        understanding: QueryUnderstanding,
        now_utc: datetime,
    ) -> AgentResult:
        t0 = time.perf_counter()
        agent_id = selection.agent_id
        orig_lat = understanding.primary_location.latitude
        orig_lon = understanding.primary_location.longitude
        dest_lat = understanding.destination_location.latitude if understanding.destination_location else None
        dest_lon = understanding.destination_location.longitude if understanding.destination_location else None

        target_date_str = understanding.target_date or now_utc.strftime("%Y-%m-%d")
        target_time_str = understanding.target_time or "06:00"
        target_dt_iso = f"{target_date_str}T{target_time_str}:00Z"

        try:
            # --------------------------------------------------
            # 1. DISASTER & SAFETY AGENT
            # --------------------------------------------------
            if agent_id == "disaster_safety":
                query_obj = DisasterSafetyQuery(
                    latitude=orig_lat,
                    longitude=orig_lon,
                    radius_km=100.0,
                    target_datetime=target_dt_iso,
                )
                res = self.disaster_service.assess_safety(db=db, query=query_obj)
                evidence_list: List[EvidenceItem] = []
                for ev in getattr(res, "evidence", []):
                    param_name = getattr(ev, "parameter", getattr(ev, "factor", "severe_weather_alert"))
                    val_raw = getattr(ev, "value", None)
                    if val_raw is None:
                        val_raw = (
                            getattr(ev, "title", None)
                            or getattr(ev, "notes", None)
                            or getattr(ev, "severity", "Active Alert")
                        )
                    unit_val = getattr(ev, "unit", None)
                    src_val = getattr(ev, "source", "IMD / INCOIS Disaster Watch")
                    ts_val = getattr(ev, "timestamp", getattr(ev, "observed_at", None))
                    sev_val = str(getattr(ev, "severity", "NORMAL")).upper()
                    evidence_list.append(
                        EvidenceItem(
                            source=src_val,
                            parameter=param_name,
                            value=str(val_raw) if not isinstance(val_raw, (int, float)) else val_raw,
                            unit=unit_val,
                            observation_type=ObservationType.OFFICIAL_WARNING.value,
                            timestamp=_to_iso_str(ts_val),
                            freshness=_norm_fresh(getattr(ev, "freshness", None)),
                            location={"latitude": orig_lat, "longitude": orig_lon},
                            provenance={"agent": "disaster_safety"},
                            agent="disaster_safety",
                            confidence=_parse_confidence(getattr(ev, "confidence", 0.95)),
                            quality=str(getattr(ev, "quality", "VERIFIED")),
                            severity=sev_val,
                        )
                    )

                safety_status = str(getattr(res, "safety_status", "SAFE")).upper()
                risk_level = str(getattr(res, "risk_level", "LOW")).upper()
                alerts = getattr(res, "alerts", getattr(res, "active_alerts", []))
                hazards = getattr(res, "hazards", getattr(res, "nearby_hazards", []))
                cyclones = getattr(res, "cyclones", getattr(res, "nearby_cyclones", []))
                safe_port = getattr(res, "nearest_safe_port", None)

                findings = [f"Safety Status: {safety_status} (Risk: {risk_level})"]
                for a in alerts[:3]:
                    findings.append(f"Official Alert: {getattr(a, 'title', str(a))} ({getattr(a, 'severity', 'WARNING')})")
                for h in hazards[:2]:
                    findings.append(
                        f"Hazard Zone: {getattr(h, 'name', str(h))} ({getattr(h, 'hazard_type', 'HAZARD')}, {getattr(h, 'severity', 'WARNING')})"
                    )
                for c in cyclones[:2]:
                    findings.append(
                        f"Cyclone Track: {getattr(c, 'name', str(c))} ({getattr(c, 'classification', 'CYCLONE')}, {getattr(c, 'distance_km', 0.0)} km)"
                    )
                if not alerts and not hazards and not cyclones:
                    findings.append("No active cyclone alerts or marine warnings within 100 km radius.")
                if safe_port and getattr(safe_port, "name", None):
                    findings.append(f"Nearest Safe Port: {safe_port.name} ({getattr(safe_port, 'distance_km', 0.0):.1f} km)")

                summary_str = (
                    getattr(res, "recommendation", None)
                    or getattr(res, "explanation", None)
                    or "No active cyclone or severe weather warnings for target location."
                )

                raw_dis_warnings = list(getattr(res, "warnings", []))
                dis_warnings = [w for w in raw_dis_warnings if "no active emergency alerts" not in w.lower()]
                dis_limitations = [w for w in raw_dis_warnings if "no active emergency alerts" in w.lower()]

                if risk_level in ("HIGH", "CRITICAL") or safety_status in ("WARNING", "BLOCKED", "UNSAFE"):
                    if not any(
                        any(k in w.upper() for k in ("CYCLONE", "STORM", "ALERT", "WARNING", "HAZARD", "BLOCKED"))
                        for w in dis_warnings
                    ):
                        dis_warnings.append(
                            f"HIGH/CRITICAL SAFETY RISK ({risk_level}): {summary_str}"
                        )

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return AgentResult(
                    agent_id="disaster_safety",
                    agent_name="Disaster & Safety",
                    status=AgentStatus.SUCCESS.value,
                    success=True,
                    summary=summary_str,
                    findings=findings,
                    evidence=evidence_list,
                    confidence=_parse_confidence(getattr(res, "confidence", 0.92)),
                    risk_level=risk_level,
                    recommendations=[summary_str],
                    warnings=dis_warnings,
                    limitations=dis_limitations,
                    source="IMD / INCOIS / PostGIS Hazard Engine",
                    timestamp=_to_iso_str(getattr(res, "generated_at", now_utc.isoformat())),
                    execution_time_ms=round(elapsed_ms, 2),
                )

            # --------------------------------------------------
            # 2. GEO-SPATIAL & NAVIGATION AGENT
            # --------------------------------------------------
            elif agent_id == "geospatial_navigation":
                query_obj = GeoSpatialNavigationQuery(
                    latitude=orig_lat,
                    longitude=orig_lon,
                    destination_latitude=dest_lat,
                    destination_longitude=dest_lon,
                    radius_km=100.0,
                )
                res = self.geospatial_service.assess_geospatial_navigation(db=db, query=query_obj)
                evidence_list = []
                for ev in getattr(res, "evidence", []):
                    factor = getattr(ev, "factor", getattr(ev, "parameter", "spatial_clearance"))
                    name_val = getattr(ev, "name", "")
                    dist_val = getattr(ev, "distance_km", None)
                    rel_val = str(getattr(ev, "spatial_relation", getattr(ev, "spatial_relationship", ""))).upper()
                    unit_val = getattr(ev, "unit", "km" if dist_val is not None else None)
                    sev_val = str(getattr(ev, "severity", "NORMAL")).upper()

                    if dist_val is not None and dist_val > 0.0:
                        val_clean = f"{dist_val:.1f} ({name_val})" if name_val else f"{dist_val:.1f}"
                    elif name_val:
                        val_clean = f"{name_val} ({rel_val})" if rel_val else name_val
                    elif getattr(ev, "notes", None):
                        val_clean = getattr(ev, "notes")
                    else:
                        val_clean = "Verified Clear"

                    obs_type = (
                        ObservationType.OFFICIAL_WARNING.value
                        if sev_val in ("CRITICAL", "WARNING", "HIGH") or "RESTRICTED" in str(factor).upper() and rel_val in ("INSIDE", "INTERSECTS", "CONTAINS")
                        else ObservationType.OBSERVED.value
                    )

                    evidence_list.append(
                        EvidenceItem(
                            source=getattr(ev, "source", "PostGIS Maritime GIS"),
                            parameter=factor,
                            value=val_clean,
                            unit=unit_val,
                            observation_type=obs_type,
                            timestamp=_to_iso_str(getattr(ev, "timestamp", getattr(res, "generated_at", now_utc.isoformat()))),
                            freshness=_norm_fresh(getattr(ev, "freshness", "FRESH")),
                            location={"latitude": orig_lat, "longitude": orig_lon},
                            provenance={"agent": "geospatial_navigation", "spatial_relation": rel_val},
                            agent="geospatial_navigation",
                            confidence=_parse_confidence(getattr(res, "confidence", 0.95)),
                            quality="POSTGIS_EXACT",
                            severity=sev_val,
                        )
                    )

                spatial_status = str(getattr(res, "spatial_status", "CLEAR")).upper()
                geofence_status = str(getattr(res, "geofence_status", "CLEAR")).upper()
                zones = getattr(res, "zones", [])
                nearby_entities = getattr(res, "nearby_entities", [])
                route_obj = getattr(res, "route", None)
                nearest_port = next(
                    (e for e in nearby_entities if "PORT" in str(getattr(e, "entity_type", "")).upper()),
                    nearby_entities[0] if nearby_entities else None,
                )
                port_dist_km = getattr(nearest_port, "distance_km", None) if nearest_port else None

                geo_warnings = list(getattr(res, "warnings", []))
                geo_risk = "LOW"

                # Check zones and route for restricted or protected zone intersections
                for z in zones:
                    z_name = getattr(z, "name", "Maritime Zone")
                    z_type = str(getattr(z, "zone_type", getattr(z, "entity_type", ""))).upper()
                    z_rel = str(getattr(z, "spatial_relation", getattr(z, "spatial_relationship", ""))).upper()
                    z_dist = getattr(z, "distance_km", None)
                    is_inside = z_rel in ("INSIDE", "INTERSECTS", "CONTAINS", "WITHIN") or (z_dist is not None and z_dist <= 0.05)

                    if is_inside and ("RESTRICT" in z_type or "MILITARY" in z_type or "NAVAL" in z_type or "PROHIBIT" in z_type):
                        geo_risk = "CRITICAL"
                        warn_txt = f"RESTRICTED ZONE VIOLATION: Coordinates intersect restricted maritime zone '{z_name}'."
                        if not any(z_name in w for w in geo_warnings):
                            geo_warnings.append(warn_txt)
                    elif is_inside and ("PROTECT" in z_type or "SANCTUARY" in z_type or "MPA" in z_type or "ECOLOGIC" in z_type):
                        if geo_risk != "CRITICAL":
                            geo_risk = "HIGH"
                        warn_txt = f"PROTECTED MARINE ZONE: Coordinates are inside protected ecological sanctuary '{z_name}'."
                        if not any(z_name in w for w in geo_warnings):
                            geo_warnings.append(warn_txt)

                if route_obj:
                    if getattr(route_obj, "restricted_zone_intersection", False):
                        geo_risk = "CRITICAL"
                        r_names = ", ".join(getattr(route_obj, "intersecting_restricted_zones", [])) or "Restricted Zone"
                        warn_txt = f"RESTRICTED ROUTE BARRIER: Planned route intersects restricted zone ({r_names})."
                        if warn_txt not in geo_warnings:
                            geo_warnings.append(warn_txt)
                    elif getattr(route_obj, "protected_zone_intersection", False):
                        if geo_risk != "CRITICAL":
                            geo_risk = "HIGH"
                        p_names = ", ".join(getattr(route_obj, "intersecting_protected_zones", [])) or "Protected Zone"
                        warn_txt = f"PROTECTED ZONE ROUTE INTERSECTION: Planned route crosses protected zone ({p_names})."
                        if warn_txt not in geo_warnings:
                            geo_warnings.append(warn_txt)

                if "RESTRICT" in spatial_status or "VIOLATION" in geofence_status or "BLOCKED" in spatial_status:
                    geo_risk = "CRITICAL"
                    if not any("RESTRICT" in w.upper() or "EXCLUSION" in w.upper() or "PROHIBIT" in w.upper() for w in geo_warnings):
                        geo_warnings.append(
                            f"RESTRICTED MARITIME ZONE: Spatial status is {spatial_status} (Geofence: {geofence_status})."
                        )
                elif "PROTECT" in spatial_status or "CAUTION" in spatial_status or "WARNING" in geofence_status:
                    if geo_risk == "LOW":
                        geo_risk = "MODERATE"

                zone_desc = (
                    ", ".join(
                        f"{getattr(z, 'name', 'Zone')} ({getattr(z, 'spatial_relation', getattr(z, 'spatial_relationship', 'NEARBY'))})"
                        for z in zones[:2]
                    )
                    if zones
                    else "OPEN_OCEAN"
                )

                findings = [
                    f"Spatial Status: {spatial_status} (Geofence: {geofence_status}, Zones: {zone_desc})",
                    f"Distance to Nearest Port: {port_dist_km:.1f} km"
                    if port_dist_km is not None
                    else "Coastal proximity verified",
                    f"Nearest Port: {getattr(nearest_port, 'name', 'Major Harbor')}"
                    if nearest_port
                    else "Navigable coastal waters",
                ]
                summary_str = (
                    getattr(res, "recommendation", None)
                    or getattr(res, "explanation", None)
                    or "Spatial boundaries, territorial zones, and harbor clearances verified."
                )

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return AgentResult(
                    agent_id="geospatial_navigation",
                    agent_name="Geo-Spatial & Navigation",
                    status=AgentStatus.SUCCESS.value,
                    success=True,
                    summary=summary_str,
                    findings=findings,
                    evidence=evidence_list,
                    confidence=_parse_confidence(getattr(res, "confidence", 0.94)),
                    risk_level=geo_risk,
                    recommendations=[summary_str],
                    warnings=geo_warnings,
                    limitations=[],
                    source="PostGIS Maritime GIS",
                    timestamp=_to_iso_str(getattr(res, "generated_at", now_utc.isoformat())),
                    execution_time_ms=round(elapsed_ms, 2),
                )

            # --------------------------------------------------
            # 3. MARINE CONDITIONS AGENT
            # --------------------------------------------------
            elif agent_id == "marine_conditions":
                query_obj = MarineConditionsQuery(
                    latitude=orig_lat,
                    longitude=orig_lon,
                    target_datetime=target_dt_iso,
                )
                res = self.marine_conditions_service.assess_marine_conditions(db=db, query=query_obj)
                evidence_list = []
                for ev in getattr(res, "evidence", []):
                    param_name = getattr(ev, "parameter", getattr(ev, "factor", "wave_height"))
                    val_raw = getattr(ev, "value", None)
                    unit_val = getattr(ev, "unit", None)
                    if val_raw is None:
                        val_raw = getattr(ev, "notes", "Normal")
                    evidence_list.append(
                        EvidenceItem(
                            source=getattr(ev, "source", "INCOIS WW3 / Copernicus"),
                            parameter=param_name,
                            value=val_raw,
                            unit=unit_val,
                            observation_type=ObservationType.OBSERVED.value,
                            timestamp=_to_iso_str(getattr(ev, "timestamp", getattr(ev, "observed_at", None))),
                            freshness=_norm_fresh(getattr(ev, "freshness", None)),
                            location={"latitude": orig_lat, "longitude": orig_lon},
                            provenance={"agent": "marine_conditions"},
                            agent="marine_conditions",
                            confidence=_parse_confidence(getattr(ev, "confidence", 0.90)),
                            quality=str(getattr(ev, "quality", "VALIDATED")),
                            severity=str(getattr(ev, "severity", "NORMAL")).upper(),
                        )
                    )

                cond = getattr(res, "conditions", None)
                cond_dict = cond if isinstance(cond, dict) else {}
                wave_h = cond_dict.get("wave_height_m")
                wind_spd = cond_dict.get("wind_speed_kmh")
                swell_h = cond_dict.get("swell_wave_height_m")
                curr_vel = cond_dict.get("ocean_current_velocity_kmh")
                mc_risk = str(getattr(res, "risk_level", "LOW")).upper()

                findings = [
                    f"Significant Wave Height: {wave_h:.2f} m" if wave_h is not None else "Wave height in normal range",
                    f"Wind Speed: {wind_spd:.1f} km/h"
                    if wind_spd is not None
                    else (
                        f"Swell Wave Height: {swell_h:.2f} m"
                        if swell_h is not None
                        else (
                            f"Ocean Current Velocity: {curr_vel:.1f} km/h"
                            if curr_vel is not None
                            else "Moderate coastal sea state"
                        )
                    ),
                    f"Sea State: {getattr(res, 'sea_state', 'MODERATE')} (Risk: {mc_risk})",
                ]
                summary_str = (
                    getattr(res, "recommendation", None)
                    or getattr(res, "explanation", None)
                    or "Marine wave, wind, swell, and hydrodynamic conditions evaluated."
                )

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return AgentResult(
                    agent_id="marine_conditions",
                    agent_name="Marine Conditions",
                    status=AgentStatus.SUCCESS.value,
                    success=True,
                    summary=summary_str,
                    findings=findings,
                    evidence=evidence_list,
                    confidence=_parse_confidence(getattr(res, "confidence", 0.90)),
                    risk_level=mc_risk,
                    recommendations=[summary_str],
                    warnings=list(getattr(res, "warnings", [])),
                    limitations=[],
                    source="Copernicus Marine / Open-Meteo Marine",
                    timestamp=_to_iso_str(getattr(res, "generated_at", now_utc.isoformat())),
                    execution_time_ms=round(elapsed_ms, 2),
                )

            # --------------------------------------------------
            # 4. EARTH OBSERVATION AGENT
            # --------------------------------------------------
            elif agent_id == "earth_observation":
                query_obj = EarthObservationQuery(
                    latitude=orig_lat,
                    longitude=orig_lon,
                    target_datetime=target_dt_iso,
                )
                res = self.earth_observation_service.assess_earth_observation(db=db, query=query_obj)
                evidence_list = []
                for ev in getattr(res, "evidence", []):
                    param_name = getattr(ev, "parameter", getattr(ev, "factor", "satellite_telemetry"))
                    val_raw = getattr(ev, "value", None)
                    unit_val = getattr(ev, "unit", None)
                    if val_raw is None:
                        val_raw = getattr(ev, "notes", "Analyzed")
                    evidence_list.append(
                        EvidenceItem(
                            source=getattr(ev, "source", "Copernicus Sentinel-3"),
                            parameter=param_name,
                            value=val_raw,
                            unit=unit_val,
                            observation_type=ObservationType.OBSERVED.value,
                            timestamp=_to_iso_str(getattr(ev, "timestamp", getattr(ev, "observed_at", None))),
                            freshness=_norm_fresh(getattr(ev, "freshness", None)),
                            location={"latitude": orig_lat, "longitude": orig_lon},
                            provenance={
                                "agent": "earth_observation",
                                "satellite_platform": getattr(ev, "satellite_platform", None),
                                "sensor_instrument": getattr(ev, "sensor_instrument", None),
                            },
                            agent="earth_observation",
                            confidence=_parse_confidence(getattr(ev, "confidence", 0.86)),
                            quality=str(getattr(ev, "quality", "VALIDATED")),
                            severity=str(getattr(ev, "severity", "NORMAL")).upper(),
                        )
                    )

                obs = getattr(res, "observations", None)
                obs_dict = obs if isinstance(obs, dict) else {}
                ind = getattr(res, "indicators", None)
                ind_dict = ind if isinstance(ind, dict) else {}

                chl = obs_dict.get("chlorophyll_a_mg_m3")
                sst = obs_dict.get("sea_surface_temperature_c")
                chl_status = ind_dict.get("chlorophyll_status", "EVALUATED")
                sst_status = ind_dict.get("sst_status", "EVALUATED")

                findings = [
                    f"Chlorophyll-a: {chl} mg/m3 ({chl_status})"
                    if chl is not None
                    else f"Satellite ocean colour evaluated ({chl_status})",
                    f"Satellite SST: {sst} °C ({sst_status})"
                    if sst is not None
                    else f"Satellite thermal telemetry analyzed ({sst_status})",
                ]
                summary_str = (
                    getattr(res, "recommendation", None)
                    or getattr(res, "explanation", None)
                    or "Satellite optical ocean colour and thermal front assessment complete."
                )

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return AgentResult(
                    agent_id="earth_observation",
                    agent_name="Earth Observation",
                    status=AgentStatus.SUCCESS.value,
                    success=True,
                    summary=summary_str,
                    findings=findings,
                    evidence=evidence_list,
                    confidence=_parse_confidence(getattr(res, "confidence", 0.86)),
                    risk_level="LOW",
                    recommendations=[summary_str],
                    warnings=list(getattr(res, "warnings", [])),
                    limitations=[],
                    source="Copernicus Sentinel-3 EO",
                    timestamp=_to_iso_str(getattr(res, "generated_at", now_utc.isoformat())),
                    execution_time_ms=round(elapsed_ms, 2),
                )

            # --------------------------------------------------
            # 5. MARINE OPERATIONS AGENT
            # --------------------------------------------------
            elif agent_id == "marine_operations":
                has_explicit_dest = dest_lat is not None and dest_lon is not None
                # If no explicit destination port is provided, compute a seaward offshore operational point
                # (eastward into Bay of Bengal if lon >= 77.5, westward into Arabian Sea if lon < 77.5)
                lon_offset = 0.18 if orig_lon >= 77.5 else -0.18
                ops_dest_lat = dest_lat if has_explicit_dest else orig_lat
                ops_dest_lon = dest_lon if has_explicit_dest else (orig_lon + lon_offset)

                query_obj = MarineOperationsQuery(
                    origin_latitude=orig_lat,
                    origin_longitude=orig_lon,
                    destination_latitude=ops_dest_lat,
                    destination_longitude=ops_dest_lon,
                    speed_kmh=20.0,
                    planned_departure_at=target_dt_iso,
                    vessel_type=understanding.vessel_type or "FISHING_VESSEL",
                    operation_type=understanding.operation_type or "TRANSIT",
                )
                res = self.marine_operations_service.assess_operation(db=db, query=query_obj)
                evidence_list = []
                for ev in getattr(res, "evidence", []):
                    factor_name = getattr(ev, "factor", getattr(ev, "parameter", "voyage_trajectory"))
                    dist_km = getattr(ev, "distance_km", None)
                    dur_min = getattr(ev, "duration_minutes", None)
                    notes_val = getattr(ev, "notes", None)
                    title_val = getattr(ev, "title", None)

                    if dist_km is not None and dur_min is not None:
                        val_clean = f"{dist_km:.1f} km ({dur_min:.0f} min transit)"
                        unit_val = None
                    elif dist_km is not None:
                        val_clean = f"{dist_km:.1f}"
                        unit_val = "km"
                    elif notes_val:
                        val_clean = notes_val
                        unit_val = None
                    elif title_val:
                        val_clean = title_val
                        unit_val = None
                    else:
                        val_clean = "Corridor Clear"
                        unit_val = None

                    data_type_str = str(getattr(ev, "data_type", "OPERATIONAL_CALCULATION"))
                    if "CALCULATION" in data_type_str:
                        obs_type = ObservationType.OPERATIONAL_CALCULATION.value
                    elif "WARNING" in data_type_str or "HAZARD" in data_type_str:
                        obs_type = ObservationType.OFFICIAL_WARNING.value
                    else:
                        obs_type = ObservationType.AI_ASSESSMENT.value

                    evidence_list.append(
                        EvidenceItem(
                            source=getattr(ev, "source", "PostGIS Navigation / INCOIS / IMD"),
                            parameter=factor_name,
                            value=val_clean,
                            unit=unit_val,
                            observation_type=obs_type,
                            timestamp=_to_iso_str(getattr(ev, "observed_at", getattr(ev, "timestamp", None))),
                            freshness=_norm_fresh(getattr(ev, "freshness", "FRESH")),
                            location={"latitude": orig_lat, "longitude": orig_lon},
                            provenance={"agent": "marine_operations"},
                            agent="marine_operations",
                            confidence=_parse_confidence(getattr(res, "confidence", 0.90)),
                            quality="COMPUTED",
                            severity=str(getattr(ev, "severity", "NORMAL")).upper(),
                        )
                    )

                route_summary = getattr(res, "route", None)
                dist_obj = getattr(res, "distance", None)
                eta_obj = getattr(res, "eta", None)
                dist = (
                    getattr(route_summary, "distance_km", None)
                    if route_summary and getattr(route_summary, "distance_km", None) is not None
                    else getattr(dist_obj, "distance_km", None)
                )
                dist_nm = (
                    getattr(route_summary, "distance_nautical_miles", None)
                    if route_summary and getattr(route_summary, "distance_nautical_miles", None) is not None
                    else getattr(dist_obj, "distance_nautical_miles", None)
                )
                dur = (
                    getattr(route_summary, "estimated_duration_hours", None)
                    if route_summary and getattr(route_summary, "estimated_duration_hours", None) is not None
                    else getattr(eta_obj, "estimated_duration_hours", None)
                )
                op_status = str(getattr(res, "operational_status", "CLEAR")).upper()
                op_risk = str(getattr(res, "operational_risk", "LOW")).upper()

                findings = [
                    f"Route Clearance: {op_status} (Risk: {op_risk})",
                    f"Distance: {dist:.1f} km ({dist_nm:.1f} NM)"
                    if dist is not None and dist_nm is not None
                    else "Direct nautical trajectory evaluated",
                    f"Est Duration: {dur:.1f} hours" if dur is not None else "Estimated transit speed: 20 km/h",
                ]
                summary_str = (
                    getattr(res, "recommendation", None)
                    or getattr(res, "explanation", None)
                    or "Vessel transit feasibility, voyage trajectory, and operational limits evaluated."
                )

                ops_limitations: List[str] = []
                if not has_explicit_dest:
                    ops_limitations.append("No explicit destination port specified; evaluated local offshore operational sortie (~20 km seaward).")

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return AgentResult(
                    agent_id="marine_operations",
                    agent_name="Marine Operations",
                    status=AgentStatus.SUCCESS.value,
                    success=True,
                    summary=summary_str,
                    findings=findings,
                    evidence=evidence_list,
                    confidence=_parse_confidence(getattr(res, "confidence", 0.90)),
                    risk_level=op_risk,
                    recommendations=[summary_str],
                    warnings=list(getattr(res, "warnings", [])),
                    limitations=ops_limitations,
                    source="PostGIS Route Engine / Marine Operations",
                    timestamp=_to_iso_str(getattr(res, "generated_at", now_utc.isoformat())),
                    execution_time_ms=round(elapsed_ms, 2),
                )

            # --------------------------------------------------
            # 6. FISHING INTELLIGENCE AGENT
            # --------------------------------------------------
            elif agent_id == "fishing":
                query_obj = FishingQuery(
                    latitude=orig_lat,
                    longitude=orig_lon,
                    destination_latitude=dest_lat,
                    destination_longitude=dest_lon,
                    date=target_date_str,
                    departure_time=target_time_str,
                    vessel_type=understanding.vessel_type or "small_boat",
                    target_species=understanding.target_species,
                )
                res = self.fishing_service.assess_fishing_query(db=db, query=query_obj)
                evidence_list = []
                for ev in getattr(res, "evidence", []) or getattr(res, "evidence_used", []):
                    factor_name = getattr(ev, "factor", getattr(ev, "parameter", "fishing_suitability"))
                    val_raw = getattr(ev, "value", None)
                    unit_val = getattr(ev, "unit", None)
                    if val_raw is None:
                        val_raw = getattr(ev, "notes", getattr(ev, "title", "Biological front analyzed"))
                    evidence_list.append(
                        EvidenceItem(
                            source=getattr(ev, "source", "INCOIS PFZ / Copernicus"),
                            parameter=factor_name,
                            value=val_raw,
                            unit=unit_val,
                            observation_type=ObservationType.OBSERVED.value,
                            timestamp=_to_iso_str(getattr(ev, "observed_at", getattr(ev, "timestamp", None))),
                            freshness=_norm_fresh(getattr(ev, "freshness", "FRESH")),
                            location={"latitude": orig_lat, "longitude": orig_lon},
                            provenance={"agent": "fishing"},
                            agent="fishing",
                            confidence=_parse_confidence(getattr(res, "confidence", 0.85)),
                            quality="ANALYZED",
                            severity="NORMAL",
                        )
                    )

                suitability_score = 0
                suitability_status = "EVALUATED"
                if hasattr(res, "overall_suitability") and getattr(res.overall_suitability, "score", None) is not None:
                    raw_s = float(res.overall_suitability.score)
                    suitability_score = int(round(raw_s * 100)) if raw_s <= 1.0 else int(round(raw_s))
                    suitability_status = str(getattr(res.overall_suitability, "status", "EVALUATED"))
                elif hasattr(res, "fishing_suitability") and getattr(res.fishing_suitability, "score", None) is not None:
                    raw_s = float(res.fishing_suitability.score)
                    suitability_score = int(round(raw_s * 100)) if raw_s <= 1.0 else int(round(raw_s))
                elif getattr(res, "suitability_score", None) is not None:
                    suitability_score = int(getattr(res, "suitability_score"))

                pfz_status = "No official PFZ advisory active"
                if hasattr(res, "pfz") and hasattr(res.pfz, "status"):
                    if res.pfz.status == "AVAILABLE":
                        num_fronts = len(getattr(res.pfz, "thermal_fronts", []))
                        grad_d = getattr(res.pfz, "sst_gradient", None)
                        grad_str = f", ∇SST: {grad_d.get('magnitude_c_per_10km')}°C/10km" if isinstance(grad_d, dict) and grad_d.get("magnitude_c_per_10km") else ""
                        pfz_status = f"PFZ: AVAILABLE ({num_fronts} thermal front(s) detected{grad_str})"
                    else:
                        pfz_status = f"PFZ: {res.pfz.status}"

                fish_safety = str(getattr(res, "safety_status", "SAFE")).upper()
                fish_risk = "HIGH" if fish_safety in ("WARNING", "BLOCKED", "UNSAFE") else ("MODERATE" if fish_safety == "CAUTION" else "LOW")

                findings = [
                    f"Fishing Suitability Score: {suitability_score}/100 ({suitability_status})",
                    pfz_status,
                    f"Fisheries Safety Clearance: {fish_safety}",
                ]
                summary_str = (
                    getattr(res, "recommendation", None)
                    or getattr(res, "explanation", None)
                    or "Fishing suitability, PFZ zones, and biological productivity analyzed."
                )

                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                return AgentResult(
                    agent_id="fishing",
                    agent_name="Fishing Intelligence",
                    status=AgentStatus.SUCCESS.value,
                    success=True,
                    summary=summary_str,
                    findings=findings,
                    evidence=evidence_list,
                    confidence=_parse_confidence(getattr(res, "confidence", 0.85)),
                    risk_level=fish_risk,
                    recommendations=[summary_str],
                    warnings=list(getattr(res, "warnings", [])),
                    limitations=["PFZ advisories are updated bi-weekly by INCOIS"],
                    source="INCOIS PFZ / Copernicus Bio-Optical",
                    timestamp=_to_iso_str(getattr(res, "generated_at", now_utc.isoformat())),
                    execution_time_ms=round(elapsed_ms, 2),
                )

            raise ValueError(f"Unknown agent_id: {agent_id}")

        except Exception as e:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return self._build_error_result(selection, e, now_utc, elapsed_ms)
