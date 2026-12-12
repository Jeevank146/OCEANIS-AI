import logging
from typing import Any, Dict, List, Optional, Tuple
from orchestrator.evidence import FusedEvidence
from schemas.agent_contract import (
    AgentResult,
    AgentStatus,
    DecisionType,
    EvidenceItem,
    ObservationType,
    QueryIntent,
)

logger = logging.getLogger("oceanis.orchestrator.risk")


class RiskDecisionEngine:
    """
    Deterministic Multi-Tier Decision Engine for OCEANIS.
    Evaluates fused evidence strictly according to the hierarchical safety priority:
    
    0. INLAND LOCATION PROTECTION
           ↓
    1. OFFICIAL WARNING / SPATIAL RESTRICTION (Highest Authority - Strict Veto)
           ↓
    2. CRITICAL SAFETY HAZARD (Physical Sea-State / Storm Danger)
           ↓
    3. CRITICAL AGENT FAILURE / INSUFFICIENT CRITICAL EVIDENCE
           ↓
    4. MARINE & SPATIAL CAUTION CONDITIONS (Wind, Swell, Currents, Buffer Zones)
           ↓
    5. FAVORABLE OPERATIONAL & SUPPORTING EVIDENCE
    """

    CRITICAL_WAVE_HEIGHT_M = 3.5
    CAUTION_WAVE_HEIGHT_M = 2.0

    CRITICAL_WIND_SPEED_KMH = 55.0
    CAUTION_WIND_SPEED_KMH = 35.0

    CRITICAL_CURRENT_SPEED_KMH = 6.0
    CAUTION_CURRENT_SPEED_KMH = 3.5

    def evaluate(
        self,
        fused_evidence: FusedEvidence,
        agent_results: Dict[str, AgentResult],
        is_inland: bool = False,
        intent: Optional[str] = None,
    ) -> Tuple[str, str, List[str], List[str]]:
        """
        Executes deterministic multi-tier risk evaluation.
        Returns:
            decision: "Suitable", "Caution", "Not Recommended", "Insufficient Evidence"
            risk_level: "LOW", "MODERATE", "HIGH", "CRITICAL", "UNKNOWN"
            risk_factors: List of identified risk triggers
            recommendation_points: Concrete operational guidelines
        """
        risk_factors: List[str] = []
        recommendation_points: List[str] = []

        # -------------------------------------------------------------
        # TIER 0: INLAND PROTECTION CHECK
        # -------------------------------------------------------------
        if is_inland:
            return (
                DecisionType.INSUFFICIENT_EVIDENCE.value,
                "UNKNOWN",
                ["Selected coordinates are inland; marine navigation and ocean telemetry are not applicable."],
                ["Please select a coastal port or offshore marine location."],
            )

        # -------------------------------------------------------------
        # TIER 1: OFFICIAL WARNINGS & SPATIAL RESTRICTIONS (VETO POWER)
        # -------------------------------------------------------------
        disaster_result = agent_results.get("disaster_safety")
        if disaster_result:
            dis_risk = str(disaster_result.risk_level or "").upper()
            if dis_risk in ("HIGH", "CRITICAL"):
                risk_factors.append(f"Disaster & Safety Risk Level: {dis_risk} — {disaster_result.summary}")
            for w in disaster_result.warnings:
                if any(
                    k in w.upper()
                    for k in ("CYCLONE", "STORM", "RED ALERT", "ORANGE ALERT", "EMERGENCY", "BLOCKED", "HIGH-SEVERITY", "HAZARD")
                ):
                    msg = f"Official Warning: {w}"
                    if msg not in risk_factors:
                        risk_factors.append(msg)

        geospatial_result = agent_results.get("geospatial_navigation")
        if geospatial_result:
            geo_risk = str(geospatial_result.risk_level or "").upper()
            if geo_risk == "CRITICAL":
                risk_factors.append(f"Spatial Exclusion Violation: {geospatial_result.summary}")
            for w in geospatial_result.warnings:
                if any(
                    k in w.upper()
                    for k in ("RESTRICTED", "EXCLUSION", "MILITARY", "PROHIBITED", "BARRIER", "VIOLATION")
                ):
                    msg = f"Spatial Restriction: {w}"
                    if msg not in risk_factors:
                        risk_factors.append(msg)
                elif any(k in w.upper() for k in ("INSIDE PROTECTED", "PROTECTED MARINE ZONE")) and (
                    "fishing" in agent_results or intent == QueryIntent.DECISION.value
                ):
                    msg = f"Protected Marine Sanctuary Restriction: {w}"
                    if msg not in risk_factors:
                        risk_factors.append(msg)

        ops_result = agent_results.get("marine_operations")
        if ops_result and intent == QueryIntent.ROUTE.value:
            ops_risk = str(ops_result.risk_level or "").upper()
            if ops_risk in ("HIGH", "CRITICAL") or any("BLOCKED" in f.upper() for f in ops_result.findings):
                risk_factors.append(f"Route Operation Blocked: {ops_result.summary}")

        # -------------------------------------------------------------
        # TIER 2: CRITICAL PHYSICAL SAFETY HAZARDS
        # -------------------------------------------------------------
        physical_critical = False
        for item in fused_evidence.evidence_items:
            p_low = item.parameter.lower()
            if "wave_height" in p_low and isinstance(item.value, (int, float)):
                if float(item.value) >= self.CRITICAL_WAVE_HEIGHT_M:
                    physical_critical = True
                    risk_factors.append(
                        f"Dangerous Wave Height: {item.value} m (Critical threshold >= {self.CRITICAL_WAVE_HEIGHT_M} m)"
                    )
            elif "wind_speed" in p_low and isinstance(item.value, (int, float)):
                if float(item.value) >= self.CRITICAL_WIND_SPEED_KMH:
                    physical_critical = True
                    risk_factors.append(
                        f"Dangerous Wind Speed: {item.value} km/h (Critical threshold >= {self.CRITICAL_WIND_SPEED_KMH} km/h)"
                    )
            elif "current" in p_low and ("speed" in p_low or "velocity" in p_low) and isinstance(item.value, (int, float)):
                if float(item.value) >= self.CRITICAL_CURRENT_SPEED_KMH:
                    physical_critical = True
                    risk_factors.append(
                        f"Dangerous Ocean Current: {item.value} km/h (Critical threshold >= {self.CRITICAL_CURRENT_SPEED_KMH} km/h)"
                    )

        if risk_factors:
            is_critical = physical_critical or any(
                "CRITICAL" in r.upper() or "RESTRICTED" in r.upper() or "EXCLUSION" in r.upper() or "CYCLONE" in r.upper()
                for r in risk_factors
            )
            if physical_critical:
                recommendation_points.append(
                    "Hazardous physical sea state detected. Postpone small-craft operations and non-essential transits."
                )
            else:
                recommendation_points.append(
                    "All non-essential maritime and fishing operations must be suspended due to official safety warnings or spatial restrictions."
                )
            return (
                DecisionType.NOT_RECOMMENDED.value,
                "CRITICAL" if is_critical else "HIGH",
                risk_factors,
                recommendation_points,
            )

        # -------------------------------------------------------------
        # TIER 3: CRITICAL AGENT FAILURE & INSUFFICIENT EVIDENCE CHECK
        # -------------------------------------------------------------
        critical_safety_failed = [
            ag.agent_name
            for ag_id, ag in agent_results.items()
            if ag_id in ("disaster_safety", "geospatial_navigation")
            and ag.status in (AgentStatus.ERROR.value, AgentStatus.UNAVAILABLE.value)
        ]
        if critical_safety_failed and intent in (
            QueryIntent.DECISION.value,
            QueryIntent.SAFETY.value,
            QueryIntent.ROUTE.value,
            None,
        ):
            return (
                DecisionType.INSUFFICIENT_EVIDENCE.value,
                "UNKNOWN",
                [f"Critical safety/spatial verification unavailable ({', '.join(critical_safety_failed)})."],
                ["Do not assume safe clearance when disaster safety or geospatial boundary verification is offline."],
            )

        if fused_evidence.real_data_count == 0 or fused_evidence.overall_evidence_quality == "INSUFFICIENT":
            return (
                DecisionType.INSUFFICIENT_EVIDENCE.value,
                "UNKNOWN",
                ["Insufficient verified observations or active forecast telemetry to safely authorize operation."],
                ["Verify local harbor radar and maritime VHF broadcasts before departure."],
            )

        # -------------------------------------------------------------
        # TIER 4: MODERATE MARINE CONDITIONS (CAUTION TIER)
        # -------------------------------------------------------------
        caution_factors: List[str] = []
        for item in fused_evidence.evidence_items:
            p_low = item.parameter.lower()
            if "wave_height" in p_low and isinstance(item.value, (int, float)):
                if self.CAUTION_WAVE_HEIGHT_M <= float(item.value) < self.CRITICAL_WAVE_HEIGHT_M:
                    caution_factors.append(
                        f"Moderate Sea State: Wave height {item.value} m ({self.CAUTION_WAVE_HEIGHT_M}-{self.CRITICAL_WAVE_HEIGHT_M} m caution band)"
                    )
            elif "wind_speed" in p_low and isinstance(item.value, (int, float)):
                if self.CAUTION_WIND_SPEED_KMH <= float(item.value) < self.CRITICAL_WIND_SPEED_KMH:
                    caution_factors.append(
                        f"Fresh Breeze: Wind speed {item.value} km/h ({self.CAUTION_WIND_SPEED_KMH}-{self.CRITICAL_WIND_SPEED_KMH} km/h caution band)"
                    )
            elif "current" in p_low and ("speed" in p_low or "velocity" in p_low) and isinstance(item.value, (int, float)):
                if self.CAUTION_CURRENT_SPEED_KMH <= float(item.value) < self.CRITICAL_CURRENT_SPEED_KMH:
                    caution_factors.append(
                        f"Strong Tidal Current: {item.value} km/h ({self.CAUTION_CURRENT_SPEED_KMH}-{self.CRITICAL_CURRENT_SPEED_KMH} km/h caution band)"
                    )

        if geospatial_result and geospatial_result.warnings:
            for w in geospatial_result.warnings:
                if any(k in w.upper() for k in ("PROTECTED", "SANCTUARY", "BUFFER", "ECOLOGICALLY SENSITIVE")):
                    caution_factors.append(f"Environmental Buffer: {w}")

        if disaster_result and str(disaster_result.risk_level or "").upper() == "MODERATE":
            caution_factors.append(f"Moderate Safety Advisory: {disaster_result.summary}")

        if caution_factors:
            recommendation_points.append(
                "Conditions permissible with heightened operational vigilance, life-saving gear, and active VHF monitoring."
            )
            return (
                DecisionType.CAUTION.value,
                "MODERATE",
                caution_factors,
                recommendation_points,
            )

        # -------------------------------------------------------------
        # TIER 5: FAVORABLE OPERATIONAL & SUPPORTING CONDITIONS
        # -------------------------------------------------------------
        recommendation_points.append(
            "All observed marine, atmospheric, and spatial parameters are within normal operational clearance thresholds."
        )
        return (
            DecisionType.SUITABLE.value,
            "LOW",
            ["Calm to moderate sea state", "No active official warnings", "Clear spatial passage"],
            recommendation_points,
        )
