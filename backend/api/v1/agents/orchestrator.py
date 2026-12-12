from typing import Any, Dict, List

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from agents.fishing.schemas import ConfidenceAssessment, EvidenceItem
from database import get_db
from orchestrator.models import (
    AgentQueryRequest,
    AgentSelection as ModelAgentSelection,
    ExecutionPlan,
    ExtractedEntities,
    LocationEntity,
    OrchestratorQueryResponse,
)
from orchestrator.orchestrator import AgentOrchestrator
from orchestrator.schemas import OrchestrationQuery

router = APIRouter(prefix="/agents", tags=["Agent Orchestrator"])
orchestrator = AgentOrchestrator()


@router.post(
    "/query",
    response_model=OrchestratorQueryResponse,
    status_code=status.HTTP_200_OK,
    summary="Process natural-language ocean inquiry through Agent Orchestrator",
    description=(
        "Central intelligence routing layer that parses user intent and entities (location, "
        "time, activity, species), dynamically constructs a multi-agent execution plan, "
        "coordinates domain agents (Fishing, Disaster & Safety, Marine Operations, Weather, "
        "Marine Conditions, Earth Observation, Geo-Spatial), fuses evidence, and enforces strict "
        "safety-first decision overrides."
    ),
)
def process_agent_query(
    payload: AgentQueryRequest,
    db: Session = Depends(get_db),
) -> Any:
    """
    Submits a natural language or structured query to the OCEANIS Agent Orchestrator.
    """
    orch_query = OrchestrationQuery(
        query=payload.query,
        latitude=payload.latitude,
        longitude=payload.longitude,
        destination_latitude=payload.destination_latitude,
        destination_longitude=payload.destination_longitude,
        target_datetime=payload.target_datetime,
        vessel_type=payload.vessel_type,
        target_species=payload.target_species,
        language=payload.language,
        context=payload.context or {},
    )
    orch_res = orchestrator.orchestrate(db=db, query=orch_query)

    loc_dict = orch_res.location or {}
    origin_loc = None
    if loc_dict.get("latitude") is not None and loc_dict.get("longitude") is not None:
        origin_loc = LocationEntity(
            name=loc_dict.get("name"),
            latitude=float(loc_dict["latitude"]),
            longitude=float(loc_dict["longitude"]),
            is_port=bool(loc_dict.get("is_port", False)),
            port_name=loc_dict.get("name") if loc_dict.get("is_port") else None,
        )

    dest_loc = None
    if payload.destination_latitude is not None and payload.destination_longitude is not None:
        dest_loc = LocationEntity(
            name="Destination",
            latitude=payload.destination_latitude,
            longitude=payload.destination_longitude,
            is_port=False,
        )

    extracted = ExtractedEntities(
        locations=[origin_loc] if origin_loc else [],
        origin_location=origin_loc,
        destination_location=dest_loc,
        target_date=orch_res.target_time,
        target_time=orch_res.target_time,
        activity_type=payload.context.get("operation_type") if payload.context else None,
        target_species=payload.target_species,
        vessel_type=payload.vessel_type,
        comparison_mode=bool(orch_res.comparison_results),
    )

    model_selections = [ModelAgentSelection(**s.model_dump()) for s in orch_res.selected_agents]
    plan = ExecutionPlan(
        plan_id=f"PLAN_{orch_res.generated_at.strftime('%Y%m%d%H%M%S')}",
        primary_intent=orch_res.intent,
        detected_intents=[orch_res.intent],
        selected_agents=model_selections,
        execution_steps=[
            f"Step {s.execution_order}: Execute {s.agent_name} ({s.domain})"
            for s in orch_res.selected_agents
        ],
        planner_type="DETERMINISTIC_RULES",
        notes=orch_res.reasoning_summary,
    )

    agent_results_map: Dict[str, Any] = {
        c.agent_id: c.model_dump() for c in orch_res.agent_contributions
    }

    evidence_items: List[EvidenceItem] = [
        EvidenceItem(
            factor=ev.factor,
            value=ev.value,
            unit=ev.unit,
            source=ev.source,
            data_type=ev.data_type,
            observed_at=ev.observed_at,
            freshness=ev.freshness,
            assessment=(
                "FAVORABLE"
                if orch_res.decision in ("FAVORABLE", "CLEAR")
                else ("UNFAVORABLE" if orch_res.decision in ("WARNING", "BLOCKED") else "NEUTRAL")
            ),
            notes=ev.notes,
        )
        for ev in orch_res.evidence
    ]

    safety_status = "SAFE" if orch_res.decision in ("FAVORABLE", "CLEAR") else orch_res.decision
    conf_level = orch_res.confidence if orch_res.confidence in ("HIGH", "MEDIUM", "LOW") else "UNKNOWN"
    fresh_val = orch_res.freshness if orch_res.freshness in ("FRESH", "AGING", "STALE") else "UNKNOWN"

    return OrchestratorQueryResponse(
        query=orch_res.query,
        interpreted_query=orch_res.query,
        detected_intent=orch_res.intent,
        extracted_entities=extracted,
        location=loc_dict,
        target_time=orch_res.target_time,
        selected_agents=model_selections,
        execution_plan=plan,
        agent_results=agent_results_map,
        evidence=evidence_items,
        safety_status=safety_status,
        risk_level=orch_res.risk_level,
        confidence=ConfidenceAssessment(
            level=conf_level,
            reasons=[orch_res.reasoning_summary],
        ),
        recommendation=orch_res.reasoning_summary,
        explanation=orch_res.reasoning_summary,
        warnings=orch_res.warnings,
        data_freshness=fresh_val,
        generated_at=orch_res.generated_at,
    )
