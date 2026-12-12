from datetime import datetime, timezone
import logging
from typing import Any, Dict, List, Optional, Set, Tuple
from schemas.agent_contract import (
    AgentResult,
    AgentStatus,
    DataFreshness,
    EvidenceItem,
    ObservationType,
)

logger = logging.getLogger("oceanis.orchestrator.evidence")


class FusedEvidence:
    """
    Consolidated multi-agent evidence container with deduplication,
    provenance tracking, conflict detection, and real vs AI classification.
    """

    def __init__(
        self,
        evidence_items: List[EvidenceItem],
        key_findings: List[str],
        conflicts: List[Dict[str, Any]],
        missing_evidence: List[str],
        source_summary: Dict[str, int],
        overall_evidence_quality: str,
        real_data_count: int,
        ai_assessment_count: int,
        supporting_evidence: Optional[List[str]] = None,
        conflicting_evidence: Optional[List[str]] = None,
        safety_critical_evidence: Optional[List[str]] = None,
        strongest_evidence: Optional[List[str]] = None,
    ):
        self.evidence_items = evidence_items
        self.key_findings = key_findings
        self.conflicts = conflicts
        self.missing_evidence = missing_evidence
        self.source_summary = source_summary
        self.overall_evidence_quality = overall_evidence_quality
        self.real_data_count = real_data_count
        self.ai_assessment_count = ai_assessment_count
        self.supporting_evidence = supporting_evidence or []
        self.conflicting_evidence = conflicting_evidence or [
            c.get("description", "") for c in conflicts if c.get("description")
        ]
        self.safety_critical_evidence = safety_critical_evidence or []
        self.strongest_evidence = strongest_evidence or []


class EvidenceFusionEngine:
    """
    OCEANIS Evidence Fusion Engine.
    Merges, normalizes, deduplicates, and validates evidence from all six domain agents.
    Maintains rigorous provenance, identifies supporting/conflicting/safety-critical evidence,
    and strictly distinguishes REAL DATA from AI ASSESSMENTS.
    """

    CRITICAL_PARAMETERS = {
        "wave_height",
        "wind_speed",
        "sea_surface_temperature",
        "marine_alert",
        "restricted_zone",
    }

    def fuse(
        self,
        agent_results: Dict[str, AgentResult],
    ) -> FusedEvidence:
        """
        Consolidates evidence from all domain agent results into a unified, conflict-aware FusedEvidence.
        """
        fused_items: List[EvidenceItem] = []
        seen_keys: Set[str] = set()
        key_findings: List[str] = []
        source_summary: Dict[str, int] = {}
        real_data_count = 0
        ai_assessment_count = 0
        supporting_evidence: List[str] = []
        safety_critical_evidence: List[str] = []
        strongest_evidence: List[str] = []

        # Collect and deduplicate evidence items
        for agent_id, result in agent_results.items():
            if not result:
                continue

            # Gather findings
            for finding in result.findings:
                if finding and finding not in key_findings:
                    key_findings.append(finding)

            # Process evidence items
            for item in result.evidence:
                param = item.parameter
                source = item.source
                ts = item.timestamp or ""
                val_str = str(item.value)

                dedup_key = f"{source}:{param}:{val_str}:{ts}"
                if dedup_key in seen_keys:
                    continue
                seen_keys.add(dedup_key)

                obs_type = self._normalize_observation_type(item.observation_type, source)
                freshness_val = self._normalize_freshness(item.freshness, item.timestamp)
                orig_agent = item.agent or (
                    item.provenance.get("agent") if isinstance(item.provenance, dict) else agent_id
                )

                normalized_item = EvidenceItem(
                    source=source,
                    parameter=param,
                    value=item.value,
                    unit=item.unit,
                    observation_type=obs_type,
                    timestamp=item.timestamp,
                    freshness=freshness_val,
                    location=item.location,
                    provenance=item.provenance or {"agent": orig_agent},
                    agent=orig_agent,
                    confidence=item.confidence if item.confidence is not None else result.confidence,
                    quality=item.quality,
                    severity=item.severity,
                )
                fused_items.append(normalized_item)

                unit_str = f" {item.unit}" if item.unit else ""
                ev_summary = f"[{source}] {param.replace('_', ' ').title()}: {item.value}{unit_str}"

                if (
                    obs_type == ObservationType.OFFICIAL_WARNING.value
                    or str(item.severity or "").upper() in ("CRITICAL", "HIGH", "WARNING")
                    or any(k in param.lower() for k in ("alert", "warning", "hazard", "cyclone", "restricted"))
                ):
                    if ev_summary not in safety_critical_evidence:
                        safety_critical_evidence.append(ev_summary)
                else:
                    if ev_summary not in supporting_evidence:
                        supporting_evidence.append(ev_summary)

                if freshness_val == DataFreshness.FRESH.value and (normalized_item.confidence or 0.0) >= 0.88:
                    if ev_summary not in strongest_evidence:
                        strongest_evidence.append(ev_summary)

                source_summary[source] = source_summary.get(source, 0) + 1
                if obs_type == ObservationType.AI_ASSESSMENT.value:
                    ai_assessment_count += 1
                else:
                    real_data_count += 1

        # Conflict Detection (both intra-parameter and cross-agent domain conflicts)
        conflicts = self._detect_conflicts(fused_items, agent_results)
        conflicting_descriptions = [c.get("description", "") for c in conflicts if c.get("description")]

        # Missing Evidence Identification
        missing_evidence = self._identify_missing_evidence(fused_items, agent_results)

        # Overall Evidence Quality Rating
        evidence_quality = self._evaluate_quality(fused_items, agent_results, conflicts, missing_evidence)

        logger.info(
            "EvidenceFusionEngine fused %d items (%d real, %d AI) across %d agents: quality=%s, conflicts=%d, missing=%d",
            len(fused_items),
            real_data_count,
            ai_assessment_count,
            len(agent_results),
            evidence_quality,
            len(conflicts),
            len(missing_evidence),
        )

        return FusedEvidence(
            evidence_items=fused_items,
            key_findings=key_findings,
            conflicts=conflicts,
            missing_evidence=missing_evidence,
            source_summary=source_summary,
            overall_evidence_quality=evidence_quality,
            real_data_count=real_data_count,
            ai_assessment_count=ai_assessment_count,
            supporting_evidence=supporting_evidence[:12],
            conflicting_evidence=conflicting_descriptions,
            safety_critical_evidence=safety_critical_evidence,
            strongest_evidence=strongest_evidence[:8],
        )

    def _normalize_observation_type(self, raw_type: Optional[str], source: str) -> str:
        if not raw_type:
            if "AI" in source or "Engine" in source or "Model" in source:
                return ObservationType.AI_ASSESSMENT.value
            return ObservationType.OBSERVED.value

        upper = raw_type.upper()
        if "WARN" in upper or "ALERT" in upper:
            return ObservationType.OFFICIAL_WARNING.value
        elif "FORECAST" in upper or "MODEL" in upper:
            return ObservationType.FORECAST.value
        elif "AI" in upper or "REASON" in upper or "SYNTHESIS" in upper or "CALCULATION" in upper:
            return ObservationType.AI_ASSESSMENT.value
        return ObservationType.OBSERVED.value

    def _normalize_freshness(self, raw_freshness: Optional[str], timestamp: Optional[str]) -> str:
        if not timestamp and (not raw_freshness or raw_freshness.upper() == "UNKNOWN"):
            return DataFreshness.UNAVAILABLE.value
        if not raw_freshness:
            return DataFreshness.FRESH.value
        upper = raw_freshness.upper()
        if "FRESH" in upper:
            return DataFreshness.FRESH.value
        elif "AGING" in upper:
            return DataFreshness.AGING.value
        elif "STALE" in upper:
            return DataFreshness.STALE.value
        return DataFreshness.UNAVAILABLE.value

    def _detect_conflicts(
        self,
        items: List[EvidenceItem],
        agent_results: Optional[Dict[str, AgentResult]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Identifies factual or operational discrepancies across merged evidence items
        and cross-domain agent assessments (e.g., favorable fishing vs high safety risk or restricted zone).
        """
        conflicts: List[Dict[str, Any]] = []

        # 1. Wind speed discrepancies across sources
        wind_readings = [it for it in items if "wind" in it.parameter.lower() and isinstance(it.value, (int, float))]
        if len(wind_readings) >= 2:
            speeds = [float(it.value) for it in wind_readings]
            if max(speeds) - min(speeds) > 25.0:
                conflicts.append({
                    "parameter": "wind_speed",
                    "description": f"Significant variance in wind speed observations ({min(speeds):.1f} to {max(speeds):.1f} km/h) across sources",
                    "sources": [it.source for it in wind_readings],
                })

        # 2. SST discrepancies across satellite EO and marine model sources
        sst_readings = [
            it for it in items
            if ("sst" in it.parameter.lower() or "sea_surface_temperature" in it.parameter.lower())
            and isinstance(it.value, (int, float))
        ]
        if len(sst_readings) >= 2:
            temps = [float(it.value) for it in sst_readings]
            if max(temps) - min(temps) > 3.0:
                conflicts.append({
                    "parameter": "sea_surface_temperature",
                    "description": f"SST discrepancy ({min(temps):.1f}°C vs {max(temps):.1f}°C) between satellite EO and oceanographic model",
                    "sources": [it.source for it in sst_readings],
                })

        # 3. Official warning active while sea state reported calm
        warnings = [it for it in items if it.observation_type == ObservationType.OFFICIAL_WARNING.value]
        calm_sea = [
            it for it in items
            if "wave_height" in it.parameter.lower()
            and isinstance(it.value, (int, float))
            and float(it.value) < 1.5
        ]
        if warnings and calm_sea:
            conflicts.append({
                "parameter": "warning_vs_sea_state",
                "description": "Active official hazard/safety alert coexists with calm-to-moderate local wave height (< 1.5 m); safety warning takes precedence",
                "sources": list(dict.fromkeys([w.source for w in warnings] + [c.source for c in calm_sea])),
            })

        # 4. Cross-Agent Domain Conflicts
        if agent_results:
            fish_ag = agent_results.get("fishing")
            mc_ag = agent_results.get("marine_conditions")
            dis_ag = agent_results.get("disaster_safety")
            geo_ag = agent_results.get("geospatial_navigation")
            ops_ag = agent_results.get("marine_operations")

            fish_favorable = False
            if fish_ag and fish_ag.findings:
                for f in fish_ag.findings:
                    if "Suitability Score:" in f:
                        try:
                            sc_str = f.split("Suitability Score:")[1].split("/")[0].strip()
                            if int(sc_str) >= 65:
                                fish_favorable = True
                        except Exception:
                            pass

            mc_favorable = bool(
                mc_ag and str(mc_ag.risk_level or "LOW").upper() == "LOW" and not mc_ag.warnings
            )

            dis_high_risk = bool(
                dis_ag and (
                    str(dis_ag.risk_level or "").upper() in ("HIGH", "CRITICAL")
                    or len(dis_ag.warnings) > 0
                )
            )

            geo_restricted = bool(
                geo_ag and (
                    str(geo_ag.risk_level or "").upper() in ("HIGH", "CRITICAL")
                    or any(
                        any(k in w.upper() for k in ("RESTRICTED", "EXCLUSION", "PROHIBITED", "VIOLATION", "PROTECTED"))
                        for w in geo_ag.warnings
                    )
                )
            )

            ops_blocked = bool(
                ops_ag and (
                    str(ops_ag.risk_level or "").upper() in ("HIGH", "CRITICAL")
                    or any("BLOCKED" in f.upper() for f in ops_ag.findings)
                )
            )

            if (fish_favorable or mc_favorable) and dis_high_risk:
                conflicts.append({
                    "parameter": "fishing_suitability_vs_disaster_safety",
                    "description": "Domain conflict: Biological fishing/sea-state indicators are favorable, but Disaster & Safety reports elevated hazard risk; safety restriction overrides suitability",
                    "sources": ["Fishing Intelligence / Marine Conditions", "Disaster & Safety"],
                })

            if (fish_favorable or mc_favorable) and geo_restricted:
                conflicts.append({
                    "parameter": "marine_conditions_vs_geospatial_restriction",
                    "description": "Domain conflict: Environmental conditions are favorable, but Geo-Spatial & Navigation detected a restricted/protected maritime zone intersection; spatial restriction takes precedence",
                    "sources": ["Marine Conditions / Fishing Intelligence", "Geo-Spatial & Navigation"],
                })

            if mc_favorable and ops_blocked:
                conflicts.append({
                    "parameter": "marine_conditions_vs_route_operations",
                    "description": "Domain conflict: Local sea state is moderate, but Marine Operations route clearance is BLOCKED due to corridor hazards",
                    "sources": ["Marine Conditions", "Marine Operations"],
                })

        return conflicts

    def _identify_missing_evidence(
        self,
        items: List[EvidenceItem],
        agent_results: Dict[str, AgentResult],
    ) -> List[str]:
        """
        Identifies critical marine or environmental parameters absent from fused evidence.
        """
        present_params = {item.parameter.lower() for item in items}
        missing: List[str] = []

        if "marine_conditions" in agent_results:
            if not any("wave" in p for p in present_params):
                missing.append("Wave / Swell Height Observations")
            if not any("wind" in p for p in present_params):
                missing.append("Wind Speed / Direction Telemetry")

        if "earth_observation" in agent_results or "marine_conditions" in agent_results:
            if not any("temperature" in p or "sst" in p for p in present_params):
                missing.append("Sea Surface Temperature (SST)")

        if "disaster_safety" in agent_results:
            dis_res = agent_results["disaster_safety"]
            if (
                not any("alert" in p or "hazard" in p or "cyclone" in p for p in present_params)
                and dis_res.status not in (AgentStatus.SUCCESS.value, AgentStatus.PARTIAL.value)
            ):
                missing.append("Disaster & Cyclone Tracking Verification")

        for agent_id, res in agent_results.items():
            if res.status in (AgentStatus.UNAVAILABLE.value, AgentStatus.ERROR.value):
                missing.append(f"{res.agent_name} data feed ({res.status})")

        return missing

    def _evaluate_quality(
        self,
        items: List[EvidenceItem],
        agent_results: Dict[str, AgentResult],
        conflicts: List[Dict[str, Any]],
        missing_evidence: List[str],
    ) -> str:
        """
        Evaluates overall evidence quality rating based on coverage, freshness, and conflicts.
        """
        successful_agents = sum(1 for res in agent_results.values() if res.status == AgentStatus.SUCCESS.value)
        total_agents = max(len(agent_results), 1)
        coverage_ratio = successful_agents / total_agents

        stale_items = sum(1 for it in items if it.freshness == DataFreshness.STALE.value)
        stale_ratio = stale_items / max(len(items), 1)

        if coverage_ratio >= 0.8 and not conflicts and len(missing_evidence) == 0 and stale_ratio < 0.2:
            return "HIGH"
        elif coverage_ratio >= 0.5 and len(missing_evidence) <= 2:
            return "MODERATE"
        elif coverage_ratio >= 0.3:
            return "LOW"
        return "INSUFFICIENT"
