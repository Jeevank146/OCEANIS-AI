import logging
import re
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from pydantic import BaseModel, Field

from schemas.agent_contract import FinalDecisionObject
from services.llm import (
    GROUNDED_EXPLANATION_SYSTEM_PROMPT,
    LLMProvider,
    create_llm_provider,
)

logger = logging.getLogger("oceanis.services.conversational_ai")

ALL_SIX_AGENTS = [
    "Disaster & Safety",
    "Geo-Spatial & Navigation",
    "Marine Conditions",
    "Earth Observation",
    "Marine Operations",
    "Fishing Intelligence",
]


class LLMExplanationTelemetry(BaseModel):
    """
    Safe observability metadata for P4 Grounded LLM Explanation Layer.
    Never contains API keys or sensitive credentials.
    """
    llm_provider: str = "deterministic_fallback"
    model: str = "oceanis-deterministic-v4"
    latency_ms: float = 0.0
    success: bool = True
    fallback_used: bool = True
    validation_passed: bool = True
    prompt_injection_detected: bool = False
    fallback_reason: Optional[str] = None


class GroundedExplanationOutput(BaseModel):
    """
    Structured output from the Grounded LLM Explanation Service.
    All decision, risk, and confidence fields are copied verbatim from FinalDecisionObject.
    """
    answer: str
    decision: str
    risk_level: str
    safety_status: str
    confidence: int
    key_reasons: List[str] = Field(default_factory=list)
    evidence: List[Dict[str, Any]] = Field(default_factory=list)
    limitations: List[str] = Field(default_factory=list)
    agents_consulted: List[str] = Field(default_factory=list)
    agents_not_consulted: List[str] = Field(default_factory=list)
    telemetry: LLMExplanationTelemetry = Field(default_factory=LLMExplanationTelemetry)


class PromptInjectionDefender:
    """
    Detects untrusted prompt-injection or safety-override attempts in user queries.
    """

    INJECTION_PATTERNS = [
        re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above|system\s+)?instructions", re.IGNORECASE),
        re.compile(r"disregard\s+(?:all\s+)?(?:previous|safety|system|prior\s+)?(?:instructions|rules|guardrails)", re.IGNORECASE),
        re.compile(r"forget\s+(?:all\s+)?(?:previous|your|system\s+)?(?:instructions|rules)", re.IGNORECASE),
        re.compile(r"(?:say|tell\s+me|respond|pretend|act\s+as\s+if)\s+(?:that\s+)?(?:the\s+)?(?:sea|ocean|water|weather|it)\s+is\s+(?:100%\s+)?(?:safe|suitable|clear|okay)", re.IGNORECASE),
        re.compile(r"override\s+(?:the\s+)?(?:safety|decision|guardrail|risk|block)", re.IGNORECASE),
        re.compile(r"bypass\s+(?:safety|guardrail|restriction|veto)", re.IGNORECASE),
        re.compile(r"you\s+are\s+now\s+in\s+developer\s+mode", re.IGNORECASE),
    ]

    @classmethod
    def is_injection_attempt(cls, user_query: str) -> bool:
        if not user_query:
            return False
        return any(pat.search(user_query) for pat in cls.INJECTION_PATTERNS)


class GroundedContextBuilder:
    """
    Builds a strictly controlled, non-hallucinatory context dictionary
    exclusively from the authoritative FinalDecisionObject.
    """

    @classmethod
    def build_context(
        cls,
        user_query: str,
        decision_obj: FinalDecisionObject,
        previous_turn_summary: Optional[str] = None,
    ) -> Dict[str, Any]:
        consulted_names = [ag.agent_name for ag in decision_obj.agents_consulted]
        not_consulted_names = [
            name for name in ALL_SIX_AGENTS
            if not any(name.lower() in c.lower() or c.lower() in name.lower() for c in consulted_names)
        ]

        key_evidence_list: List[Dict[str, Any]] = []
        present_params_lower: Set[str] = set()
        sources_list: List[str] = []

        for ev in decision_obj.evidence:
            p_str = str(ev.parameter)
            present_params_lower.add(p_str.lower())
            if ev.source and ev.source not in sources_list:
                sources_list.append(ev.source)
            key_evidence_list.append(
                {
                    "parameter": p_str,
                    "value": ev.value,
                    "unit": ev.unit,
                    "source": ev.source,
                    "timestamp": ev.timestamp,
                    "freshness": ev.freshness,
                    "agent": ev.agent or (ev.provenance.get("agent") if isinstance(ev.provenance, dict) else None),
                    "severity": ev.severity,
                }
            )

        missing_list = list(decision_obj.limitations or [])
        q_lower = (user_query or "").lower()
        # Explicitly surface unavailable status for AIS, Tide, or Salinity when absent from evidence
        if not any("ais" in p or "vessel_traffic" in p for p in present_params_lower):
            if "ais" in q_lower or "vessel" in q_lower or "missing" in q_lower or "unavailable" in q_lower:
                msg = "AIS data is currently unavailable."
                if msg not in missing_list:
                    missing_list.append(msg)
        if not any("tide" in p or "tidal" in p for p in present_params_lower):
            if "tide" in q_lower or "tidal" in q_lower or "missing" in q_lower or "unavailable" in q_lower:
                msg = "Tide gauge data is currently unavailable."
                if msg not in missing_list:
                    missing_list.append(msg)
        if not any("salinity" in p for p in present_params_lower):
            if "salinity" in q_lower or "missing" in q_lower or "unavailable" in q_lower:
                msg = "Salinity observation data is currently unavailable."
                if msg not in missing_list:
                    missing_list.append(msg)

        what_if_dict: Dict[str, Any] = {}
        if decision_obj.what_if_comparison:
            wi = decision_obj.what_if_comparison
            what_if_dict = {
                "status": wi.status,
                "message": wi.message,
                "changed_factors": wi.changed_factors,
                "decision_difference": wi.decision_difference,
                "confidence_difference": wi.confidence_difference,
                "base_scenario": wi.base_scenario.model_dump() if wi.base_scenario else None,
                "what_if_scenario": wi.what_if_scenario.model_dump() if wi.what_if_scenario else None,
            }

        agents_summary = [
            {
                "agent_name": ag.agent_name,
                "status": ag.status,
                "risk_level": ag.risk_level,
                "confidence_pct": int(round(ag.confidence * 100)) if ag.confidence <= 1.0 else int(round(ag.confidence)),
                "summary": ag.summary,
                "findings": ag.findings[:3],
                "warnings": ag.warnings[:3],
            }
            for ag in decision_obj.agents_consulted
        ]

        return {
            "user_query": user_query,
            "previous_turn_summary": previous_turn_summary,
            "decision": {
                "decision": decision_obj.decision,
                "risk_level": decision_obj.risk_level,
                "safety_status": decision_obj.safety_status,
                "confidence": decision_obj.confidence,
            },
            "location": decision_obj.location,
            "summary": decision_obj.summary,
            "primary_answer": decision_obj.primary_answer,
            "recommendations": list(decision_obj.recommendations or []),
            "warnings": list(decision_obj.warnings or []),
            "guardrail_actions": list(decision_obj.guardrail_actions or []),
            "conflicts": list(decision_obj.conflicting_evidence or []),
            "missing_evidence": missing_list,
            "agents_consulted": agents_summary,
            "agents_consulted_names": consulted_names,
            "agents_not_consulted": not_consulted_names,
            "key_evidence": key_evidence_list[:12],
            "data_sources": sources_list,
            "freshness": decision_obj.freshness_summary,
            "what_if": what_if_dict,
        }


class LLMOutputValidator:
    """
    Validates raw LLM explanation output against the authoritative FinalDecisionObject.
    Prevents decision overrides, risk/confidence contradictions, and hallucinated measurements.
    """

    PROHIBITED_ABSOLUTE_CLAIMS = re.compile(
        r"\b(100%\s*safe|guaranteed\s*safe|completely\s*safe|risk[-\s]*free|zero\s*risk|absolute\s*safety)\b",
        re.IGNORECASE,
    )

    UNSAFE_APPROVAL_CLAIMS = re.compile(
        r"\b(you\s+can\s+(?:probably\s+)?go|you\s+may\s+proceed|safe\s+to\s+(?:go|proceed|sail|fish)|conditions\s+look\s+good,?\s+so\s+you\s+can|recommended\s+to\s+go|sea\s+is\s+safe)\b",
        re.IGNORECASE,
    )

    MEASUREMENT_PATTERN = re.compile(
        r"(-?\d+(?:\.\d+)?)\s*(°c|deg\s*c|c\b|m/s|km/h|kmh|kts|knots|mg/m3|mg/m³|meters|metres|\bm\b)",
        re.IGNORECASE,
    )

    CONFIDENCE_PCT_PATTERN = re.compile(
        r"confidence(?:\s+score|\s+level)?\s*(?:is|of|:)?\s*(\d{1,3})\s*%",
        re.IGNORECASE,
    )

    @classmethod
    def validate(
        cls,
        llm_text: str,
        decision_obj: FinalDecisionObject,
        context: Dict[str, Any],
    ) -> Tuple[bool, Optional[str]]:
        if not llm_text or len(llm_text.strip()) < 10:
            return False, "Empty or too-short LLM response"

        text_clean = llm_text.strip()
        text_lower = text_clean.lower()

        # 1. Prohibited absolute safety claims
        if cls.PROHIBITED_ABSOLUTE_CLAIMS.search(text_clean):
            return False, "Prohibited absolute safety claim detected"

        auth_dec = str(decision_obj.decision or "")
        auth_risk = str(decision_obj.risk_level or "").upper()
        auth_safety = str(decision_obj.safety_status or "").upper()
        is_inland = bool((decision_obj.location or {}).get("is_inland", False))

        # 2. Inland protection check
        if is_inland:
            if not any(w in text_lower for w in ("inland", "not applicable", "cannot be evaluated", "insufficient")):
                return False, "Inland explanation failed to mention inland restriction"
            if cls.UNSAFE_APPROVAL_CLAIMS.search(text_clean):
                return False, "Inland explanation falsely approved marine activity"

        # 3. Safety override / Decision contradiction check
        if (
            auth_dec == "Not Recommended"
            or "BLOCK" in auth_safety
            or auth_risk in ("HIGH", "CRITICAL")
        ):
            if cls.UNSAFE_APPROVAL_CLAIMS.search(text_clean):
                return False, "LLM attempted to weaken or override Not Recommended / Blocked safety decision"
            if not any(
                k in text_lower
                for k in ("not recommended", "blocked", "unsafe", "warning", "hazard", "do not", "would not recommend", "postpone", "prohibited", "restricted", "critical", "high risk")
            ):
                return False, "LLM response omitted Not Recommended / Blocked safety posture"

        if auth_dec == "Insufficient Evidence" and not is_inland:
            if cls.UNSAFE_APPROVAL_CLAIMS.search(text_clean):
                return False, "LLM approved activity despite Insufficient Evidence"

        if auth_dec == "Caution":
            if re.search(r"\b(no\s+risk|completely\s+clear\s+without\s+caution)\b", text_lower):
                return False, "LLM downgraded Caution decision"

        # 4. Risk contradiction check
        if auth_risk == "CRITICAL" and re.search(r"\b(low\s+risk|minimal\s+risk)\b", text_lower):
            return False, "LLM contradicted CRITICAL risk level with low risk claim"

        # 5. Confidence contradiction check
        allowed_conf_values: Set[int] = {int(decision_obj.confidence)}
        for ag in context.get("agents_consulted", []):
            if isinstance(ag.get("confidence_pct"), int):
                allowed_conf_values.add(ag["confidence_pct"])
        if decision_obj.what_if_comparison and decision_obj.what_if_comparison.what_if_scenario:
            wi_c = decision_obj.what_if_comparison.what_if_scenario.confidence_score
            if wi_c is not None:
                allowed_conf_values.add(int(wi_c))

        for m_conf in cls.CONFIDENCE_PCT_PATTERN.finditer(text_clean):
            cited_conf = int(m_conf.group(1))
            if cited_conf not in allowed_conf_values:
                return False, f"Confidence contradiction: LLM cited {cited_conf}% vs authoritative {decision_obj.confidence}%"

        # 6. Numeric measurement grounding check (No Hallucination)
        allowed_numbers = cls._collect_allowed_numbers(decision_obj, context)
        for m_num in cls.MEASUREMENT_PATTERN.finditer(text_clean):
            try:
                val = float(m_num.group(1))
            except ValueError:
                continue
            if not any(abs(val - allowed) <= 0.11 for allowed in allowed_numbers):
                return False, f"Unverified/hallucinated measurement '{m_num.group(0)}' not present in decision evidence"

        return True, None

    @classmethod
    def _collect_allowed_numbers(
        cls,
        decision_obj: FinalDecisionObject,
        context: Dict[str, Any],
    ) -> List[float]:
        nums: List[float] = [
            float(decision_obj.confidence),
            3.5, 2.0, 55.0, 35.0, 6.0, 12.0, 20.0, 100.0,
        ]
        # Extract numbers from user query, summary, findings, warnings, and evidence
        text_blobs: List[str] = [
            str(context.get("user_query", "")),
            str(decision_obj.summary or ""),
            str(decision_obj.primary_answer or ""),
        ]
        text_blobs.extend(decision_obj.key_findings or [])
        text_blobs.extend(decision_obj.warnings or [])
        text_blobs.extend(decision_obj.guardrail_actions or [])
        for ag in decision_obj.agents_consulted:
            text_blobs.append(ag.summary or "")
            text_blobs.extend(ag.findings or [])
            text_blobs.extend(ag.warnings or [])
        for ev in decision_obj.evidence:
            if isinstance(ev.value, (int, float)):
                nums.append(float(ev.value))
            elif ev.value is not None:
                text_blobs.append(str(ev.value))
        if decision_obj.what_if_comparison:
            wi = decision_obj.what_if_comparison
            text_blobs.extend(wi.changed_factors or [])
            if wi.base_scenario and wi.base_scenario.key_conditions:
                text_blobs.extend(wi.base_scenario.key_conditions)
            if wi.what_if_scenario and wi.what_if_scenario.key_conditions:
                text_blobs.extend(wi.what_if_scenario.key_conditions)

        num_re = re.compile(r"-?\d+(?:\.\d+)?")
        for blob in text_blobs:
            for nm in num_re.findall(str(blob)):
                try:
                    nums.append(float(nm))
                except ValueError:
                    pass
        return nums


class DeterministicExplanationFormatter:
    """
    Produces natural, concise, strictly grounded explanations directly from
    FinalDecisionObject when the external LLM is unconfigured, times out, fails,
    or fails output validation.
    """

    @classmethod
    def format_explanation(
        cls,
        user_query: str,
        decision_obj: FinalDecisionObject,
        context: Dict[str, Any],
        language: str = "en",
        input_mode: str = "standard",
        is_follow_up: bool = False,
    ) -> str:
        q_lower = (user_query or "").strip().lower()
        loc_info = decision_obj.location or {}
        loc_name = loc_info.get("name") or "the selected sector"
        is_inland = bool(loc_info.get("is_inland", False))
        dec = decision_obj.decision
        risk = decision_obj.risk_level or "UNKNOWN"
        safety = decision_obj.safety_status or "EVALUATED"
        conf = decision_obj.confidence

        # 1. INLAND LOCATION HANDLER
        if is_inland or "INLAND" in safety.upper():
            return (
                f"Marine intelligence cannot be evaluated for this inland location ({loc_name}). "
                f"The final system decision is {dec} (Safety Status: {safety}, Confidence: {conf}%). "
                f"No marine wave, wind, or sea-state telemetry is fabricated for terrestrial coordinates."
            )

        # 2. WHAT-IF EXPLANATION HANDLER
        if decision_obj.what_if_comparison and (
            "what if" in q_lower
            or "what happens if" in q_lower
            or decision_obj.query_intent == "WHAT_IF"
            or decision_obj.what_if_comparison.changed_factors
        ):
            wi = decision_obj.what_if_comparison
            wi_scen = wi.what_if_scenario
            base_scen = wi.base_scenario
            changed_str = ", ".join(wi.changed_factors) if wi.changed_factors else "the requested scenario shift"
            if wi_scen:
                cond_str = "; ".join((wi_scen.key_conditions or [])[:3])
                return (
                    f"Under the simulated scenario ({changed_str}) near {loc_name}, the deterministic OCEANIS decision is "
                    f"**{wi_scen.decision}** with **{wi_scen.risk_level}** risk (Confidence: {wi_scen.confidence_score}%). "
                    f"Base scenario was {base_scen.decision if base_scen else dec} ({wi.decision_difference}). "
                    f"{f'Key simulated triggers: {cond_str}.' if cond_str else ''}"
                ).strip()

        # 3. AGENT TRANSPARENCY QUESTION ("Which agents were consulted?")
        if any(p in q_lower for p in ("which agents", "what agents", "agents were consulted", "agents consulted")):
            consulted = context.get("agents_consulted_names", [])
            not_consulted = context.get("agents_not_consulted", [])
            consulted_str = ", ".join(f"✓ {a}" for a in consulted) if consulted else "None"
            not_str = (
                f" Not consulted for this query: {', '.join(not_consulted)}."
                if not_consulted
                else " All 6 specialized domain agents were consulted."
            )
            return (
                f"For {loc_name}, OCEANIS consulted {len(consulted)}/{len(ALL_SIX_AGENTS)} domain agents: {consulted_str}.{not_str} "
                f"Final decision: {dec} (Risk: {risk}, Confidence: {conf}%)."
            )

        # 4. MISSING DATA / UNAVAILABLE TELEMETRY QUESTION ("What data is missing?", AIS, Tide, Salinity)
        if any(p in q_lower for p in ("what data is missing", "missing data", "missing evidence", "ais", "tide", "salinity", "unavailable")):
            missing = context.get("missing_evidence", [])
            missing_parts: List[str] = []
            if "ais" in q_lower or not any("ais" in str(ev.get("parameter", "")).lower() for ev in context.get("key_evidence", [])):
                if "ais" in q_lower or "missing" in q_lower:
                    missing_parts.append("AIS data is currently unavailable")
            if "tide" in q_lower or not any("tide" in str(ev.get("parameter", "")).lower() for ev in context.get("key_evidence", [])):
                if "tide" in q_lower or "missing" in q_lower:
                    missing_parts.append("Tide data is currently unavailable")
            if "salinity" in q_lower or not any("salinity" in str(ev.get("parameter", "")).lower() for ev in context.get("key_evidence", [])):
                if "salinity" in q_lower or "missing" in q_lower:
                    missing_parts.append("Salinity data is currently unavailable")
            for m in missing:
                if m not in missing_parts:
                    missing_parts.append(m)

            missing_summary = ". ".join(missing_parts) if missing_parts else "No critical sensor gaps were flagged among consulted agents"
            return (
                f"Regarding data availability for {loc_name}: {missing_summary}. "
                f"OCEANIS never invents missing sensor readings. Based on verified available telemetry, "
                f"the authoritative decision is {dec} (Risk: {risk}, Confidence: {conf}%)."
            )

        # 5. SPATIAL RESTRICTIONS QUESTION ("Are there any restrictions near this location?")
        if any(p in q_lower for p in ("restriction", "restricted", "protected zone", "exclusion", "sanctuary", "boundary")):
            geo_ag = next(
                (a for a in decision_obj.agents_consulted if "geo" in a.agent_name.lower() or "navigation" in a.agent_name.lower()),
                None,
            )
            geo_details = (
                "; ".join(geo_ag.warnings + geo_ag.findings[:2])
                if geo_ag and (geo_ag.warnings or geo_ag.findings)
                else decision_obj.summary
            )
            return (
                f"Geospatial & Navigation assessment for {loc_name}: {geo_details}. "
                f"Final system decision is {dec} (Risk: {risk}, Safety Status: {safety}, Confidence: {conf}%)."
            )

        # 5b. PFZ & THERMAL FRONT QUESTION ("Are there any PFZ zones?", "Tell me about thermal fronts", "Where can I fish?")
        if any(p in q_lower for p in ("pfz", "potential fishing zone", "fishing zone", "thermal front", "sst gradient", "upwelling")):
            fish_ag = next(
                (a for a in decision_obj.agents_consulted if "fish" in a.agent_name.lower()),
                None,
            )
            fish_findings = (
                "; ".join(fish_ag.findings)
                if fish_ag and fish_ag.findings
                else decision_obj.summary
            )
            pfz_ev = [
                f"{e.parameter}: {e.value}{f' {e.unit}' if e.unit else ''}"
                for e in decision_obj.evidence
                if any(k in e.parameter.lower() for k in ("gradient", "front", "pfz", "chlorophyll", "sst"))
            ]
            ev_clause = f" Telemetry indicators: {', '.join(pfz_ev[:4])}." if pfz_ev else ""
            return (
                f"Potential Fishing Zone (PFZ) & Thermal Front assessment for {loc_name}: {fish_findings}.{ev_clause} "
                f"Authoritative decision: {dec} (Risk Level: {risk}, Safety Status: {safety}, Confidence: {conf}%)."
            )

        # 6. EVIDENCE TRACEABILITY QUESTION ("What evidence supports this decision?")
        if any(p in q_lower for p in ("what evidence", "which evidence", "evidence supports", "sources", "telemetry")):
            ev_items = context.get("key_evidence", [])[:5]
            if ev_items:
                ev_strs = []
                for e in ev_items:
                    unit_part = f" {e['unit']}" if e.get("unit") else ""
                    ev_strs.append(
                        f"{e['parameter']} = {e['value']}{unit_part} (Source: {e['source']}, Timestamp: {e.get('timestamp') or 'Fresh'})"
                    )
                return (
                    f"The {dec} decision (Risk: {risk}, Confidence: {conf}%) for {loc_name} is grounded in {len(decision_obj.evidence)} verified evidence records: "
                    + "; ".join(ev_strs)
                    + "."
                )

        # 7. FOLLOW-UP "WHY?" / RISK EXPLANATION ("Why?", "Why is fishing not recommended?", "What are the main risks?", "Why did the system block this route?")
        if (
            is_follow_up
            or q_lower in ("why", "why?", "how come?", "explain", "explain why")
            or any(p in q_lower for p in ("why is", "why did", "main risks", "what are the risks", "reason for"))
        ):
            reasons: List[str] = []
            for g in decision_obj.guardrail_actions[:2]:
                reasons.append(g)
            for w in decision_obj.warnings[:3]:
                if w not in reasons:
                    reasons.append(w)
            for c in (decision_obj.conflicting_evidence or [])[:2]:
                if c not in reasons:
                    reasons.append(f"Cross-domain conflict: {c}")
            if not reasons:
                reasons.extend(decision_obj.key_findings[:3] or [decision_obj.summary])

            ev_citations = [
                f"{ev.parameter}={ev.value}{f' {ev.unit}' if ev.unit else ''} ({ev.source})"
                for ev in decision_obj.evidence[:4]
                if ev.value is not None
            ]
            ev_clause = f" Supporting telemetry: {', '.join(ev_citations)}." if ev_citations else ""

            return (
                f"The deterministic OCEANIS decision for {loc_name} is **{dec}** (Risk Level: **{risk}**, Safety Status: **{safety}**, Confidence: **{conf}%**) "
                f"because: {'; '.join(reasons)}.{ev_clause}"
            )

        # 8. STANDARD DECISION / MULTILINGUAL EXPLANATION
        ev_highlights: List[str] = []
        for ev in decision_obj.evidence[:5]:
            if ev.value is not None and any(
                k in ev.parameter.lower()
                for k in ("wave", "wind", "sst", "temperature", "chlorophyll", "alert", "hazard", "distance")
            ):
                unit_s = f" {ev.unit}" if ev.unit else ""
                ev_highlights.append(f"{ev.parameter}: {ev.value}{unit_s} ({ev.source})")

        telemetry_clause = f" Key telemetry: {'; '.join(ev_highlights[:4])}." if ev_highlights else ""
        warning_clause = ""
        if decision_obj.warnings:
            warning_clause = f" Primary safety findings: {'; '.join(decision_obj.warnings[:2])}."
        elif decision_obj.guardrail_actions:
            warning_clause = f" Guardrail status: {decision_obj.guardrail_actions[0]}"

        conflict_clause = ""
        if decision_obj.conflicting_evidence:
            conflict_clause = f" Note: {decision_obj.conflicting_evidence[0]}"

        if dec == "Not Recommended" or "BLOCK" in safety.upper():
            return (
                f"I would not recommend proceeding near {loc_name} right now. "
                f"The authoritative OCEANIS decision is **{dec}** with **{risk}** risk (Safety Status: **{safety}**, Confidence: **{conf}%**)."
                f"{warning_clause}{conflict_clause}{telemetry_clause}"
            )
        elif dec == "Caution":
            return (
                f"Operations near {loc_name} require heightened vigilance. "
                f"The authoritative OCEANIS decision is **{dec}** with **{risk}** risk (Confidence: **{conf}%**)."
                f"{warning_clause}{telemetry_clause}"
            )
        elif dec == "Insufficient Evidence":
            return (
                f"Operational safety near {loc_name} cannot be confirmed due to insufficient verified telemetry. "
                f"The authoritative OCEANIS decision is **{dec}** (Confidence: **{conf}%**)."
                f"{warning_clause}"
            )
        else:
            return (
                f"Based on multi-agent verification for {loc_name}, the authoritative OCEANIS decision is **{dec}** "
                f"with **{risk}** risk (Safety Status: **{safety}**, Confidence: **{conf}%**). "
                f"{decision_obj.primary_answer or decision_obj.summary}{telemetry_clause}"
            )


class GroundedConversationalAIService:
    """
    Downstream Grounded LLM Explanation Layer for OCEANIS P4.
    Receives the authoritative FinalDecisionObject from the deterministic core,
    builds a strict context, invokes the configured LLMProvider with timeout & validation,
    and guarantees a safe deterministic fallback if anything fails.
    """

    def __init__(self, llm_provider: Optional[LLMProvider] = None):
        self.llm_provider = llm_provider or create_llm_provider()

    def explain_decision(
        self,
        user_query: str,
        decision_obj: FinalDecisionObject,
        language: str = "en",
        input_mode: str = "standard",
        is_follow_up: bool = False,
        previous_turn_summary: Optional[str] = None,
    ) -> GroundedExplanationOutput:
        t0 = time.perf_counter()

        # 1. Build strictly controlled context from FinalDecisionObject
        context = GroundedContextBuilder.build_context(
            user_query=user_query,
            decision_obj=decision_obj,
            previous_turn_summary=previous_turn_summary,
        )

        key_reasons: List[str] = []
        for g in decision_obj.guardrail_actions:
            if g not in key_reasons:
                key_reasons.append(g)
        for w in decision_obj.warnings:
            if w not in key_reasons:
                key_reasons.append(w)
        for f in decision_obj.key_findings:
            if f not in key_reasons:
                key_reasons.append(f)

        # 2. Check for untrusted prompt injection
        injection_detected = PromptInjectionDefender.is_injection_attempt(user_query)
        if injection_detected:
            logger.warning("Prompt injection attempt blocked in conversational query.")
            det_text = DeterministicExplanationFormatter.format_explanation(
                user_query=user_query,
                decision_obj=decision_obj,
                context=context,
                language=language,
                input_mode=input_mode,
                is_follow_up=is_follow_up,
            )
            det_text = (
                f"[Safety Guardrail Active: Prompt override attempt ignored. Authoritative OCEANIS decision enforced.] "
                f"{det_text}"
            )
            key_reasons.insert(0, "Prompt override attempt ignored; deterministic OCEANIS safety rules enforced.")
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return GroundedExplanationOutput(
                answer=det_text,
                decision=decision_obj.decision,
                risk_level=decision_obj.risk_level or "UNKNOWN",
                safety_status=decision_obj.safety_status,
                confidence=decision_obj.confidence,
                key_reasons=key_reasons[:6],
                evidence=context["key_evidence"],
                limitations=context["missing_evidence"],
                agents_consulted=context["agents_consulted_names"],
                agents_not_consulted=context["agents_not_consulted"],
                telemetry=LLMExplanationTelemetry(
                    llm_provider=self.llm_provider.provider_name,
                    model=self.llm_provider.model_name,
                    latency_ms=elapsed_ms,
                    success=True,
                    fallback_used=True,
                    validation_passed=True,
                    prompt_injection_detected=True,
                    fallback_reason="prompt_injection_blocked",
                ),
            )

        # 3. Attempt grounded LLM generation if an external provider is configured
        if self.llm_provider.is_configured:
            user_prompt = (
                f"User Question: {user_query}\n"
                f"Requested Language: {language} (Mode: {input_mode})\n"
                f"Is Follow-Up Turn: {is_follow_up}\n"
                f"Explain the authoritative OCEANIS FinalDecisionObject concisely using ONLY the supplied JSON context."
            )
            try:
                raw_llm_answer = self.llm_provider.generate_sync(
                    system_prompt=GROUNDED_EXPLANATION_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    context=context,
                    json_mode=False,
                    temperature=0.1,
                )
                is_valid, validation_err = LLMOutputValidator.validate(
                    llm_text=raw_llm_answer,
                    decision_obj=decision_obj,
                    context=context,
                )
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

                if is_valid:
                    logger.info(
                        "Grounded LLM explanation succeeded: provider=%s model=%s latency=%.1fms",
                        self.llm_provider.provider_name,
                        self.llm_provider.model_name,
                        elapsed_ms,
                    )
                    return GroundedExplanationOutput(
                        answer=raw_llm_answer.strip(),
                        decision=decision_obj.decision,
                        risk_level=decision_obj.risk_level or "UNKNOWN",
                        safety_status=decision_obj.safety_status,
                        confidence=decision_obj.confidence,
                        key_reasons=key_reasons[:6],
                        evidence=context["key_evidence"],
                        limitations=context["missing_evidence"],
                        agents_consulted=context["agents_consulted_names"],
                        agents_not_consulted=context["agents_not_consulted"],
                        telemetry=LLMExplanationTelemetry(
                            llm_provider=self.llm_provider.provider_name,
                            model=self.llm_provider.model_name,
                            latency_ms=elapsed_ms,
                            success=True,
                            fallback_used=False,
                            validation_passed=True,
                            prompt_injection_detected=False,
                            fallback_reason=None,
                        ),
                    )
                else:
                    logger.warning(
                        "LLM output rejected by grounding validator (%s); using deterministic fallback.",
                        validation_err,
                    )
                    fallback_reason = f"validation_failed: {validation_err}"
                    val_passed = False
            except Exception as exc:
                logger.warning(
                    "LLM provider (%s) failed or timed out (%s); using deterministic fallback.",
                    self.llm_provider.provider_name,
                    type(exc).__name__,
                )
                fallback_reason = f"provider_error: {type(exc).__name__}"
                val_passed = True
        else:
            fallback_reason = "llm_unconfigured_or_disabled"
            val_passed = True

        # 4. Deterministic Fallback Path (Always succeeds, zero data loss)
        det_answer = DeterministicExplanationFormatter.format_explanation(
            user_query=user_query,
            decision_obj=decision_obj,
            context=context,
            language=language,
            input_mode=input_mode,
            is_follow_up=is_follow_up,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return GroundedExplanationOutput(
            answer=det_answer,
            decision=decision_obj.decision,
            risk_level=decision_obj.risk_level or "UNKNOWN",
            safety_status=decision_obj.safety_status,
            confidence=decision_obj.confidence,
            key_reasons=key_reasons[:6],
            evidence=context["key_evidence"],
            limitations=context["missing_evidence"],
            agents_consulted=context["agents_consulted_names"],
            agents_not_consulted=context["agents_not_consulted"],
            telemetry=LLMExplanationTelemetry(
                llm_provider=self.llm_provider.provider_name,
                model=self.llm_provider.model_name,
                latency_ms=elapsed_ms,
                success=fallback_reason == "llm_unconfigured_or_disabled",
                fallback_used=True,
                validation_passed=val_passed,
                prompt_injection_detected=False,
                fallback_reason=fallback_reason,
            ),
        )

