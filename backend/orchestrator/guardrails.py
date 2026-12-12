import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from orchestrator.evidence import FusedEvidence
from schemas.agent_contract import (
    AgentResult,
    AgentStatus,
    DataFreshness,
    DecisionType,
    EvidenceItem,
    ObservationType,
    QueryIntent,
)

logger = logging.getLogger("oceanis.orchestrator.guardrails")


class SafetyGuardrailEngine:
    """
    Authoritative Safety Guardrail Layer for OCEANIS.
    Enforces non-negotiable maritime safety policies, inland location blocking,
    official regulatory warnings, spatial exclusion zones, critical agent failure handling,
    and claim sanitization against ungrounded safety or catch guarantees.
    """

    PROHIBITED_SAFETY_CLAIMS = re.compile(
        r"(100%\s*safe|guaranteed\s*safe|completely\s*safe|risk[-\s]*free|zero\s*risk|absolute\s*safety|never\s*in\s*danger)",
        re.IGNORECASE,
    )

    PROHIBITED_FISHING_CLAIMS = re.compile(
        r"(guaranteed\s*catch|100%\s*catch|guaranteed\s*fish|certain\s*catch|guaranteed\s*bounty)",
        re.IGNORECASE,
    )

    def apply_guardrails(
        self,
        raw_decision: str,
        summary: str,
        fused_evidence: FusedEvidence,
        agent_results: Dict[str, AgentResult],
        confidence_score: int,
        is_inland: bool = False,
        intent: Optional[str] = None,
    ) -> Tuple[str, str, int, str, List[str]]:
        """
        Applies safety guardrail policies with final authority over recommendations.
        Returns:
            final_decision: (Guaranteed non-overridden decision)
            sanitized_summary: (Sanitized natural language narrative)
            adjusted_confidence: (Confidence adjusted for safety/staleness)
            safety_status: (Overall safety guardrail state)
            guardrail_actions: (List of actions applied by guardrails)
        """
        guardrail_actions: List[str] = []
        final_decision = raw_decision
        sanitized_summary = summary
        adjusted_confidence = confidence_score

        # -------------------------------------------------------------
        # 0. INLAND LOCATION AUTHORITY GUARDRAIL
        # -------------------------------------------------------------
        if is_inland:
            guardrail_actions.append(
                "Inland location guardrail activated — marine operations and oceanographic recommendations blocked."
            )
            logger.info("SafetyGuardrailEngine enforced INLAND block.")
            return (
                DecisionType.INSUFFICIENT_EVIDENCE.value,
                sanitized_summary,
                0,
                "INLAND_LOCATION_BLOCKED",
                guardrail_actions,
            )

        # -------------------------------------------------------------
        # 1. OFFICIAL WARNING & HIGH/CRITICAL SAFETY VETO POLICY
        # -------------------------------------------------------------
        disaster_result = agent_results.get("disaster_safety")
        if disaster_result:
            dis_risk = str(disaster_result.risk_level or "").upper()
            has_severe_warning = dis_risk in ("HIGH", "CRITICAL") or any(
                any(k in w.upper() for k in ("CYCLONE", "STORM", "RED ALERT", "ORANGE ALERT", "EMERGENCY", "BLOCKED", "HIGH-SEVERITY", "HAZARD"))
                for w in disaster_result.warnings
            )
            if has_severe_warning and intent != QueryIntent.INFORMATION.value:
                final_decision = DecisionType.NOT_RECOMMENDED.value
                guardrail_actions.append(
                    "Official severe weather / hazard warning detected — Deterministic NOT_RECOMMENDED enforced (positive suitability overridden)."
                )

        # -------------------------------------------------------------
        # 2. SPATIAL RESTRICTION & PROTECTED AREA ENFORCEMENT
        # -------------------------------------------------------------
        geospatial_result = agent_results.get("geospatial_navigation")
        if geospatial_result:
            geo_risk = str(geospatial_result.risk_level or "").upper()
            has_barrier = geo_risk == "CRITICAL" or any(
                any(k in w.upper() for k in ("RESTRICTED", "EXCLUSION", "MILITARY", "PROHIBITED", "BARRIER", "VIOLATION"))
                for w in geospatial_result.warnings
            )
            if has_barrier and intent != QueryIntent.INFORMATION.value:
                final_decision = DecisionType.NOT_RECOMMENDED.value
                guardrail_actions.append(
                    "Maritime restricted exclusion zone intersection detected — Deterministic NOT_RECOMMENDED enforced."
                )
            else:
                has_protected = geo_risk == "HIGH" or any(
                    any(k in w.upper() for k in ("PROTECTED MARINE ZONE", "INSIDE PROTECTED"))
                    for w in geospatial_result.warnings
                )
                if has_protected and ("fishing" in agent_results or intent == QueryIntent.DECISION.value):
                    final_decision = DecisionType.NOT_RECOMMENDED.value
                    guardrail_actions.append(
                        "Protected marine sanctuary / MPA intersection detected — Extractive/fishing operation blocked."
                    )

        # -------------------------------------------------------------
        # 3. CRITICAL SAFETY AGENT FAILURE GUARDRAIL
        # -------------------------------------------------------------
        failed_critical = [
            ag.agent_name
            for ag_id, ag in agent_results.items()
            if ag_id in ("disaster_safety", "geospatial_navigation")
            and ag.status in (AgentStatus.ERROR.value, AgentStatus.UNAVAILABLE.value)
        ]
        if failed_critical and intent != QueryIntent.INFORMATION.value:
            if final_decision == DecisionType.SUITABLE.value:
                final_decision = DecisionType.INSUFFICIENT_EVIDENCE.value
            adjusted_confidence = min(adjusted_confidence, 45)
            guardrail_actions.append(
                f"Critical safety verification unavailable ({', '.join(failed_critical)}) — Blocked Suitable recommendation and capped confidence."
            )

        # -------------------------------------------------------------
        # 4. CRITICAL STALENESS & INSUFFICIENT EVIDENCE CONFIDENCE CAP
        # -------------------------------------------------------------
        stale_critical = [
            it for it in fused_evidence.evidence_items
            if it.freshness == DataFreshness.STALE.value
            and any(k in it.parameter.lower() for k in ("wave", "wind", "cyclone", "alert"))
        ]
        if stale_critical:
            adjusted_confidence = max(adjusted_confidence - 10, 5)
            guardrail_actions.append(
                f"Reduced confidence by 10% due to {len(stale_critical)} stale critical safety parameters."
            )

        if final_decision == DecisionType.INSUFFICIENT_EVIDENCE.value and adjusted_confidence > 45:
            adjusted_confidence = 40
            guardrail_actions.append(
                "Capped confidence at 40% due to Insufficient Evidence status."
            )

        # -------------------------------------------------------------
        # 5. SANITIZE UNGROUNDED CLAIMS (Absolute Safety & Guaranteed Fishing)
        # -------------------------------------------------------------
        if self.PROHIBITED_SAFETY_CLAIMS.search(sanitized_summary):
            sanitized_summary = self.PROHIBITED_SAFETY_CLAIMS.sub("normal operational parameters", sanitized_summary)
            guardrail_actions.append("Sanitized prohibited absolute safety claim into standard operational terminology.")

        if self.PROHIBITED_FISHING_CLAIMS.search(sanitized_summary):
            sanitized_summary = self.PROHIBITED_FISHING_CLAIMS.sub("favorable bio-optical potential", sanitized_summary)
            guardrail_actions.append("Sanitized prohibited guaranteed fishing catch claim into bio-optical indicator terminology.")

        # -------------------------------------------------------------
        # 6. DETERMINE SAFETY STATUS
        # -------------------------------------------------------------
        if final_decision == DecisionType.NOT_RECOMMENDED.value:
            safety_status = "RESTRICTED / HIGH HAZARD"
        elif final_decision == DecisionType.CAUTION.value:
            safety_status = "CAUTION / HEIGHTENED VIGILANCE"
        elif final_decision == DecisionType.INSUFFICIENT_EVIDENCE.value:
            safety_status = "UNVERIFIED / INSUFFICIENT DATA"
        else:
            safety_status = "NORMAL OPERATIONAL PARAMETERS"

        if not guardrail_actions:
            guardrail_actions.append(
                "No overriding official warnings or spatial barriers detected; operational parameters validated."
            )

        logger.info(
            "SafetyGuardrailEngine complete: raw=%s -> final=%s, safety_status=%s, conf=%d",
            raw_decision,
            final_decision,
            safety_status,
            adjusted_confidence,
        )

        return (
            final_decision,
            sanitized_summary,
            adjusted_confidence,
            safety_status,
            guardrail_actions,
        )
