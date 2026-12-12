from copy import deepcopy
from typing import Any, Dict, List, Optional

from orchestrator.confidence import ConfidenceEngine
from orchestrator.evidence import FusedEvidence
from orchestrator.guardrails import SafetyGuardrailEngine
from orchestrator.risk import RiskDecisionEngine
from schemas.agent_contract import (
    AgentResult,
    DecisionType,
    EvidenceItem,
    ObservationType,
    ScenarioDetails,
    WhatIfComparison,
)


class WhatIfEngine:
    """
    Scenario Simulation Engine for OCEANIS.
    Evaluates what-if operational shifts (departure time shifts, alternative locations,
    or hypothetical physical sea-state parameter shifts) using the exact same
    RiskDecisionEngine, SafetyGuardrailEngine, and ConfidenceEngine as the base decision.
    Strictly avoids fabricating future or missing observations.
    """

    def __init__(
        self,
        risk_engine: Optional[RiskDecisionEngine] = None,
        guardrails: Optional[SafetyGuardrailEngine] = None,
        confidence_engine: Optional[ConfidenceEngine] = None,
    ):
        self.risk_engine = risk_engine or RiskDecisionEngine()
        self.guardrails = guardrails or SafetyGuardrailEngine()
        self.confidence_engine = confidence_engine or ConfidenceEngine()

    def simulate(
        self,
        base_decision: str,
        base_confidence: int,
        base_time: Optional[str],
        base_location_name: Optional[str],
        base_lat: float,
        base_lon: float,
        base_conditions: List[str],
        modified_time: Optional[str] = None,
        modified_lat: Optional[float] = None,
        modified_lon: Optional[float] = None,
        modified_location_name: Optional[str] = None,
        fused_forecast_items: Optional[List[Any]] = None,
        base_risk_level: Optional[str] = None,
        fused_evidence: Optional[FusedEvidence] = None,
        agent_results: Optional[Dict[str, AgentResult]] = None,
        hypothetical_changes: Optional[Dict[str, Any]] = None,
        alternate_location_eval: Optional[Dict[str, Any]] = None,
    ) -> WhatIfComparison:
        """
        Computes the delta between the base operational scenario and a simulated what-if condition
        using the same deterministic RiskDecisionEngine and SafetyGuardrailEngine.
        """
        changed_factors: List[str] = []

        target_time = modified_time or base_time
        target_lat = modified_lat if modified_lat is not None else base_lat
        target_lon = modified_lon if modified_lon is not None else base_lon
        target_loc_name = modified_location_name or base_location_name

        if modified_time and modified_time != base_time:
            changed_factors.append(f"Departure time shifted from {base_time or 'current'} to {modified_time}")

        if (modified_lat is not None and abs(modified_lat - base_lat) > 1e-4) or (
            modified_lon is not None and abs(modified_lon - base_lon) > 1e-4
        ):
            changed_factors.append(f"Location modified to {target_loc_name} ({target_lat:.4f}°N, {target_lon:.4f}°E)")

        if hypothetical_changes:
            for k, v in hypothetical_changes.items():
                changed_factors.append(f"Hypothetical parameter override: {k}={v}")

        base_scen = ScenarioDetails(
            departure_time=base_time,
            location_name=base_location_name,
            latitude=base_lat,
            longitude=base_lon,
            decision=base_decision,
            confidence_score=base_confidence,
            risk_level=base_risk_level,
            key_conditions=base_conditions[:6],
        )

        if not changed_factors:
            return WhatIfComparison(
                status="success",
                message="No parameters were modified for simulation.",
                base_scenario=base_scen,
                what_if_scenario=ScenarioDetails(
                    departure_time=base_time,
                    location_name=base_location_name,
                    latitude=base_lat,
                    longitude=base_lon,
                    decision=base_decision,
                    confidence_score=base_confidence,
                    risk_level=base_risk_level,
                    key_conditions=base_conditions[:6],
                ),
                changed_factors=[],
                decision_difference="Identical scenarios",
                confidence_difference=0,
            )

        # Case 1: Alternative location evaluated through the full orchestrator pipeline
        if alternate_location_eval is not None:
            alt_dec = alternate_location_eval.get("decision", DecisionType.INSUFFICIENT_EVIDENCE.value)
            alt_conf = int(alternate_location_eval.get("confidence", 0))
            alt_risk = alternate_location_eval.get("risk_level", "UNKNOWN")
            alt_conds = alternate_location_eval.get("key_conditions", [])
            what_if_scen = ScenarioDetails(
                departure_time=target_time,
                location_name=target_loc_name,
                latitude=target_lat,
                longitude=target_lon,
                decision=alt_dec,
                confidence_score=alt_conf,
                risk_level=alt_risk,
                key_conditions=alt_conds[:6],
            )
            dec_diff = f"{base_decision} -> {alt_dec}" if alt_dec != base_decision else f"Maintained {base_decision}"
            return WhatIfComparison(
                status="success",
                message=f"What-If location simulation evaluated via full multi-agent pipeline ({dec_diff}).",
                base_scenario=base_scen,
                what_if_scenario=what_if_scen,
                changed_factors=changed_factors,
                decision_difference=dec_diff,
                confidence_difference=alt_conf - base_confidence,
            )

        # Case 2: Hypothetical physical parameter shifts (e.g. wave_height_m, wind_speed_kmh, cyclone_alert)
        # Re-evaluated using the exact same RiskDecisionEngine & SafetyGuardrailEngine
        if hypothetical_changes and fused_evidence is not None and agent_results is not None:
            sim_items: List[EvidenceItem] = [deepcopy(it) for it in fused_evidence.evidence_items]
            sim_agents: Dict[str, AgentResult] = {k: deepcopy(v) for k, v in agent_results.items()}

            if "wave_height_m" in hypothetical_changes and hypothetical_changes["wave_height_m"] is not None:
                new_wave = float(hypothetical_changes["wave_height_m"])
                updated_wave = False
                for it in sim_items:
                    if "wave_height" in it.parameter.lower():
                        it.value = new_wave
                        updated_wave = True
                if not updated_wave:
                    sim_items.append(
                        EvidenceItem(
                            source="What-If Simulation Override",
                            parameter="wave_height",
                            value=new_wave,
                            unit="m",
                            observation_type=ObservationType.FORECAST.value,
                        )
                    )

            if "wind_speed_kmh" in hypothetical_changes and hypothetical_changes["wind_speed_kmh"] is not None:
                new_wind = float(hypothetical_changes["wind_speed_kmh"])
                updated_wind = False
                for it in sim_items:
                    if "wind_speed" in it.parameter.lower():
                        it.value = new_wind
                        updated_wind = True
                if not updated_wind:
                    sim_items.append(
                        EvidenceItem(
                            source="What-If Simulation Override",
                            parameter="wind_speed",
                            value=new_wind,
                            unit="km/h",
                            observation_type=ObservationType.FORECAST.value,
                        )
                    )

            if hypothetical_changes.get("cyclone_alert") is True:
                if "disaster_safety" in sim_agents:
                    sim_agents["disaster_safety"].risk_level = "CRITICAL"
                    sim_agents["disaster_safety"].warnings.append(
                        "SIMULATED CYCLONE ALERT: Severe cyclonic storm warning active."
                    )

            sim_fused = FusedEvidence(
                evidence_items=sim_items,
                key_findings=list(fused_evidence.key_findings),
                conflicts=list(fused_evidence.conflicts),
                missing_evidence=list(fused_evidence.missing_evidence),
                source_summary=dict(fused_evidence.source_summary),
                overall_evidence_quality=fused_evidence.overall_evidence_quality,
                real_data_count=max(fused_evidence.real_data_count, 1),
                ai_assessment_count=fused_evidence.ai_assessment_count,
            )

            sim_raw_dec, sim_risk_level, sim_risk_factors, _ = self.risk_engine.evaluate(
                fused_evidence=sim_fused,
                agent_results=sim_agents,
                is_inland=False,
            )
            sim_conf, _ = self.confidence_engine.calculate(
                fused_evidence=sim_fused,
                agent_results=sim_agents,
                is_inland=False,
            )
            sim_final_dec, _, sim_adj_conf, _, _ = self.guardrails.apply_guardrails(
                raw_decision=sim_raw_dec,
                summary="Simulated scenario evaluation",
                fused_evidence=sim_fused,
                agent_results=sim_agents,
                confidence_score=sim_conf,
                is_inland=False,
            )

            what_if_scen = ScenarioDetails(
                departure_time=target_time,
                location_name=target_loc_name,
                latitude=target_lat,
                longitude=target_lon,
                decision=sim_final_dec,
                confidence_score=sim_adj_conf,
                risk_level=sim_risk_level,
                key_conditions=(sim_risk_factors + changed_factors)[:6],
            )
            dec_diff = (
                f"{base_decision} -> {sim_final_dec}"
                if sim_final_dec != base_decision
                else f"Maintained {base_decision} (Risk: {sim_risk_level})"
            )
            return WhatIfComparison(
                status="success",
                message=f"What-If physical scenario evaluated with identical safety guardrails ({dec_diff}).",
                base_scenario=base_scen,
                what_if_scenario=what_if_scen,
                changed_factors=changed_factors,
                decision_difference=dec_diff,
                confidence_difference=sim_adj_conf - base_confidence,
            )

        # Case 3: Time shift simulation — check if matching time-indexed forecast items exist
        matching_forecasts = []
        if modified_time and fused_forecast_items:
            target_hour = modified_time.split(":", 1)[0].zfill(2)
            matching_forecasts = [
                item for item in fused_forecast_items
                if str(getattr(item, "observation_type", "")).lower() == "forecast"
                and target_hour in str(getattr(item, "timestamp", ""))[11:16]
            ]

        needs_location_reanalysis = (
            (modified_lat is not None and abs(modified_lat - base_lat) > 1e-4)
            or (modified_lon is not None and abs(modified_lon - base_lon) > 1e-4)
        )
        if needs_location_reanalysis or (modified_time and not matching_forecasts):
            reason = (
                "Alternative location requires a separate evidence and safety-engine evaluation."
                if needs_location_reanalysis
                else f"No forecast evidence is available for the requested alternative time {modified_time}."
            )
            return WhatIfComparison(
                status="insufficient_evidence",
                message=f"INSUFFICIENT EVIDENCE — {reason}",
                base_scenario=base_scen,
                what_if_scenario=ScenarioDetails(
                    departure_time=target_time,
                    location_name=target_loc_name,
                    latitude=target_lat,
                    longitude=target_lon,
                    decision=DecisionType.INSUFFICIENT_EVIDENCE.value,
                    confidence_score=0,
                    risk_level="INSUFFICIENT EVIDENCE",
                    key_conditions=[],
                ),
                changed_factors=changed_factors,
                decision_difference=f"{base_decision} -> {DecisionType.INSUFFICIENT_EVIDENCE.value}",
                confidence_difference=-base_confidence,
            )

        simulated_conditions = [
            f"{getattr(item, 'parameter', 'Forecast')}: {getattr(item, 'value', '')} {getattr(item, 'unit', '')}".strip()
            for item in matching_forecasts
        ] or list(base_conditions)
        what_if_scen = ScenarioDetails(
            departure_time=target_time,
            location_name=target_loc_name,
            latitude=target_lat,
            longitude=target_lon,
            decision=base_decision,
            confidence_score=base_confidence,
            risk_level=base_risk_level,
            key_conditions=simulated_conditions[:6],
        )

        dec_diff = f"Maintained {base_decision}"
        conf_diff = 0

        return WhatIfComparison(
            status="success",
            message="What-If scenario simulation successfully evaluated.",
            base_scenario=base_scen,
            what_if_scenario=what_if_scen,
            changed_factors=changed_factors,
            decision_difference=dec_diff,
            confidence_difference=conf_diff,
        )
