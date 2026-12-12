import logging
from typing import Any, Dict, List, Tuple
from orchestrator.evidence import FusedEvidence
from schemas.agent_contract import (
    AgentResult,
    AgentStatus,
    DataFreshness,
    EvidenceItem,
)

logger = logging.getLogger("oceanis.orchestrator.confidence")


class ConfidenceEngine:
    """
    Explainable, deterministic confidence calculation engine for OCEANIS decisions.
    Produces a composite score (0-100%) and transparent diagnostic justification
    based on agent execution success weighted by domain confidence, timestamp-verified
    telemetry freshness, observational completeness, authoritative source provenance,
    and penalties for cross-domain conflicts or missing data.
    """

    def calculate(
        self,
        fused_evidence: FusedEvidence,
        agent_results: Dict[str, AgentResult],
        is_inland: bool = False,
    ) -> Tuple[int, List[str]]:
        """
        Computes the composite confidence score and explainable reasons.
        Returns:
            confidence_score: int (0 to 100)
            confidence_reasons: List[str]
        """
        if is_inland:
            return 0, ["Inland location: Marine oceanographic confidence not applicable."]

        reasons: List[str] = []
        score = 0.0

        # -------------------------------------------------------------
        # 1. AGENT EXECUTION & DOMAIN CONFIDENCE (Max 35 Points)
        # -------------------------------------------------------------
        total_agents = len(agent_results)
        successful_results = [
            res for res in agent_results.values()
            if res and res.status in (AgentStatus.SUCCESS.value, AgentStatus.PARTIAL.value)
        ]
        successful_agents = len(successful_results)

        agent_ratio = (successful_agents / total_agents) if total_agents > 0 else 0.0
        mean_agent_conf = (
            sum(max(0.0, min(1.0, float(r.confidence))) for r in successful_results) / successful_agents
            if successful_agents > 0
            else 0.0
        )
        agent_points = agent_ratio * mean_agent_conf * 35.0
        score += agent_points

        if successful_agents == total_agents and total_agents > 0:
            reasons.append(
                f"Multi-agent execution succeeded across {successful_agents}/{total_agents} consulted domain agents "
                f"(mean domain confidence {int(round(mean_agent_conf * 100))}%, +{int(round(agent_points))}%)."
            )
        elif successful_agents > 0:
            reasons.append(
                f"Partial agent coverage: {successful_agents}/{total_agents} domain agents responded "
                f"(mean domain confidence {int(round(mean_agent_conf * 100))}%, +{int(round(agent_points))}%)."
            )
        else:
            reasons.append("Zero domain agents succeeded; confidence degraded (0%).")

        # -------------------------------------------------------------
        # 2. TIMESTAMP-VERIFIED DATA FRESHNESS (Max 25 Points)
        # -------------------------------------------------------------
        items = fused_evidence.evidence_items
        if items:
            total_items = len(items)
            weighted_fresh_sum = 0.0
            fresh_count = 0
            stale_count = 0
            for it in items:
                if it.freshness == DataFreshness.FRESH.value:
                    fresh_count += 1
                    weighted_fresh_sum += 1.0 if it.timestamp else 0.80
                elif it.freshness == DataFreshness.AGING.value:
                    weighted_fresh_sum += 0.50
                elif it.freshness == DataFreshness.STALE.value:
                    stale_count += 1
                    weighted_fresh_sum += 0.15

            freshness_score = weighted_fresh_sum / total_items
            freshness_points = freshness_score * 25.0
            score += freshness_points

            if fresh_count / total_items >= 0.7:
                reasons.append(
                    f"High observational freshness: {fresh_count}/{total_items} evidence records are Fresh (+{int(round(freshness_points))}%)."
                )
            elif stale_count > 0:
                reasons.append(
                    f"Data freshness degradation: {stale_count}/{total_items} records are Stale (+{int(round(freshness_points))}%)."
                )
            else:
                reasons.append(
                    f"Moderate freshness coverage across {total_items} evidence records (+{int(round(freshness_points))}%)."
                )
        else:
            reasons.append("No telemetry evidence available to evaluate freshness (0%).")

        # -------------------------------------------------------------
        # 3. DATA COMPLETENESS FOR CONSULTED DOMAINS (Max 25 Points)
        # -------------------------------------------------------------
        present_params = {it.parameter.lower() for it in items}
        completeness_checks: List[Tuple[str, bool]] = []
        if "marine_conditions" in agent_results or not agent_results:
            completeness_checks.append(("wave", any("wave" in p for p in present_params)))
            completeness_checks.append(("wind", any("wind" in p for p in present_params)))
        if "earth_observation" in agent_results or "marine_conditions" in agent_results:
            completeness_checks.append(("sst", any("temperature" in p or "sst" in p for p in present_params)))
        if "disaster_safety" in agent_results:
            dis_ok = (
                any("alert" in p or "warning" in p or "hazard" in p or "cyclone" in p for p in present_params)
                or agent_results["disaster_safety"].status == AgentStatus.SUCCESS.value
            )
            completeness_checks.append(("alerts", dis_ok))
        if "geospatial_navigation" in agent_results:
            geo_ok = (
                any("zone" in p or "port" in p or "boundary" in p or "spatial" in p or "distance" in p for p in present_params)
                or agent_results["geospatial_navigation"].status == AgentStatus.SUCCESS.value
            )
            completeness_checks.append(("spatial", geo_ok))

        if not completeness_checks:
            completeness_checks = [("telemetry", len(items) > 0)]

        passed_checks = sum(1 for _, ok in completeness_checks if ok)
        completeness_points = (passed_checks / len(completeness_checks)) * 25.0
        score += completeness_points

        if passed_checks == len(completeness_checks):
            reasons.append(
                f"Environmental telemetry verified across {', '.join(k.upper() for k, _ in completeness_checks)} (+{int(round(completeness_points))}%)."
            )
        else:
            missing_names = [name.upper() for name, ok in completeness_checks if not ok]
            reasons.append(
                f"Telemetry missing key parameters ({', '.join(missing_names)}) (+{int(round(completeness_points))}%)."
            )

        # -------------------------------------------------------------
        # 4. AUTHORITATIVE SOURCE PROVENANCE (Max 15 Points, realistic cap 12)
        # -------------------------------------------------------------
        sources = fused_evidence.source_summary
        official_authorities = set()
        for s in sources:
            s_up = s.upper()
            if "COPERNICUS" in s_up or "SENTINEL" in s_up:
                official_authorities.add("Copernicus Marine/EO")
            if "INCOIS" in s_up:
                official_authorities.add("INCOIS")
            if "IMD" in s_up:
                official_authorities.add("IMD")
            if "POSTGIS" in s_up:
                official_authorities.add("PostGIS Maritime GIS")
            if "OPEN-METEO" in s_up:
                official_authorities.add("Open-Meteo Marine")

        if official_authorities:
            prov_points = min(len(official_authorities) * 2.5, 11.0)
            score += prov_points
            reasons.append(
                f"Backed by {len(official_authorities)} authoritative marine/spatial sources ({', '.join(sorted(official_authorities))}) (+{int(round(prov_points))}%)."
            )

        # -------------------------------------------------------------
        # 5. PENALTIES (Conflicts, Missing Evidence, & Agent Errors)
        # -------------------------------------------------------------
        if fused_evidence.conflicts:
            conflict_penalty = min(len(fused_evidence.conflicts) * 6.0, 15.0)
            score = max(score - conflict_penalty, 5.0)
            reasons.append(
                f"Deducted {int(round(conflict_penalty))}% due to {len(fused_evidence.conflicts)} cross-domain/source conflict signal(s)."
            )

        if fused_evidence.missing_evidence:
            missing_penalty = min(len(fused_evidence.missing_evidence) * 5.0, 20.0)
            score = max(score - missing_penalty, 5.0)
            reasons.append(
                f"Deducted {int(round(missing_penalty))}% due to missing evidence ({len(fused_evidence.missing_evidence)} gap(s))."
            )

        failed_agents = [
            res.agent_name
            for res in agent_results.values()
            if res and res.status in (AgentStatus.ERROR.value, AgentStatus.UNAVAILABLE.value)
        ]
        if failed_agents:
            fail_penalty = min(len(failed_agents) * 8.0, 24.0)
            score = max(score - fail_penalty, 5.0)
            reasons.append(
                f"Deducted {int(round(fail_penalty))}% due to unavailable/failed agent(s): {', '.join(failed_agents)}."
            )

        # Cap at 96% to reflect inherent physical ocean/weather uncertainty (never claim 100% certainty)
        final_score = int(round(max(min(score, 96.0), 0.0)))
        logger.info("ConfidenceEngine computed confidence=%d%% (%d reasons)", final_score, len(reasons))
        return final_score, reasons
