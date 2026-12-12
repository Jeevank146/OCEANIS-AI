import os
import sys
import pytest
from sqlalchemy import text
from dotenv import load_dotenv

backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, backend_dir)
load_dotenv(os.path.join(backend_dir, ".env"))

from database import SessionLocal
from orchestrator.executor import AgentExecutor
from orchestrator.orchestrator import AgentOrchestrator
from orchestrator.schemas import OrchestrationQuery
from schemas.agent_contract import AgentResult, AgentStatus, DecisionType, FinalDecisionObject


@pytest.fixture(scope="module")
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def test_scenario_a_coastal_fishing_visakhapatnam(db_session):
    """
    SCENARIO A — COASTAL FISHING (Visakhapatnam offshore/coastal area)
    Verifies:
    - Multiple domain agents respond
    - Fishing and Marine Conditions are consulted and contribute real evidence
    - Confidence is evidence-based (< 100%)
    - Agent contribution trace is populated
    """
    orchestrator = AgentOrchestrator()
    query = OrchestrationQuery(
        query="Can I go fishing 30 km offshore from Visakhapatnam today?",
        latitude=17.6868,
        longitude=83.2185,
    )
    res = orchestrator.decide(db=db_session, query=query)

    assert isinstance(res, FinalDecisionObject)
    consulted_names = [a.agent_name for a in res.agents_consulted]
    assert "Fishing Intelligence" in consulted_names
    assert "Marine Conditions" in consulted_names
    assert "Earth Observation" in consulted_names
    assert "Geo-Spatial & Navigation" in consulted_names
    assert "Disaster & Safety" in consulted_names
    assert 0 < res.confidence < 100
    assert len(res.agent_contribution_trace) >= 5
    assert "Fishing Intelligence" in res.agent_contribution_trace
    assert "Marine Conditions" in res.agent_contribution_trace
    assert len(res.evidence) > 0


def test_scenario_b_inland_hyderabad_rejected(db_session):
    """
    SCENARIO B — INLAND (Hyderabad 17.3850, 78.4867)
    Verifies:
    - Location is rejected as inland
    - Marine operation is not recommended (Insufficient Evidence / Blocked)
    - Safety guardrail is activated with 0% confidence
    """
    orchestrator = AgentOrchestrator()
    query = OrchestrationQuery(
        query="Can I go ocean fishing in Hyderabad?",
        latitude=17.3850,
        longitude=78.4867,
    )
    res = orchestrator.decide(db=db_session, query=query)

    assert res.location is not None
    assert res.location.get("is_inland") is True
    assert res.decision == DecisionType.INSUFFICIENT_EVIDENCE.value
    assert res.confidence == 0
    assert "INLAND" in res.safety_status.upper() or "INLAND" in res.summary.upper()
    assert any("inland" in g.lower() for g in res.guardrail_actions)


def test_scenario_c_restricted_area_postgis(db_session):
    """
    SCENARIO C — RESTRICTED AREA (Actual PostGIS restricted_zones centroid)
    Verifies:
    - Geospatial agent detects the restriction
    - Final decision is Not Recommended
    - Guardrail explanation appears
    """
    row = db_session.execute(
        text(
            "SELECT name, ST_Y(ST_Centroid(geometry)) AS lat, ST_X(ST_Centroid(geometry)) AS lon "
            "FROM restricted_zones LIMIT 1"
        )
    ).fetchone()
    assert row is not None, "Expected at least one restricted zone in PostGIS"
    zone_name, r_lat, r_lon = row[0], float(row[1]), float(row[2])

    orchestrator = AgentOrchestrator()
    query = OrchestrationQuery(
        query=f"Can I go fishing at {r_lat:.4f}, {r_lon:.4f} today?",
        latitude=r_lat,
        longitude=r_lon,
    )
    res = orchestrator.decide(db=db_session, query=query)

    assert res.decision == DecisionType.NOT_RECOMMENDED.value
    assert res.risk_level in ("HIGH", "CRITICAL")
    geo_agent = next((a for a in res.agents_consulted if "Geo-Spatial" in a.agent_name), None)
    assert geo_agent is not None
    assert any(
        "restrict" in w.lower() or "exclusion" in w.lower() or "violation" in w.lower()
        for w in (geo_agent.warnings + res.warnings + res.guardrail_actions)
    )


def test_scenario_d_marine_operations_route_visakhapatnam_to_kakinada(db_session):
    """
    SCENARIO D — MARINE OPERATIONS (Origin: Visakhapatnam, Destination: Kakinada)
    Verifies:
    - Marine Operations agent is consulted
    - Route assessment is returned
    - Geospatial & Safety evidence are considered
    - Fishing agent is NOT unnecessarily invoked for a pure transit route query
    """
    orchestrator = AgentOrchestrator()
    query = OrchestrationQuery(
        query="Is it safe to travel from Visakhapatnam to Kakinada today?",
        latitude=17.6868,
        longitude=83.2185,
        destination_latitude=16.9891,
        destination_longitude=82.2475,
    )
    res = orchestrator.decide(db=db_session, query=query)

    assert res.query_intent == "ROUTE"
    consulted_names = [a.agent_name for a in res.agents_consulted]
    assert "Marine Operations" in consulted_names
    assert "Geo-Spatial & Navigation" in consulted_names
    assert "Disaster & Safety" in consulted_names
    assert "Marine Conditions" in consulted_names
    assert "Fishing Intelligence" not in consulted_names
    assert "Marine Operations" in res.agent_contribution_trace


def test_scenario_e_conflicting_evidence_safety_precedence(db_session):
    """
    SCENARIO E — CONFLICTING EVIDENCE
    In Visakhapatnam (17.6868, 83.2185), Fishing suitability is high (~88/100) and local wave
    height is calm (~0.96 m), while Disaster & Safety / Hazard zones report HIGH risk.
    Verifies:
    - Cross-domain conflict is detected in `conflicting_evidence`
    - Safety restriction takes strict precedence (`Not Recommended`)
    """
    orchestrator = AgentOrchestrator()
    query = OrchestrationQuery(
        query="Can I go fishing from Visakhapatnam today?",
        latitude=17.6868,
        longitude=83.2185,
    )
    res = orchestrator.decide(db=db_session, query=query)

    fish_ag = next((a for a in res.agents_consulted if a.agent_name == "Fishing Intelligence"), None)
    dis_ag = next((a for a in res.agents_consulted if a.agent_name == "Disaster & Safety"), None)
    assert fish_ag is not None
    assert dis_ag is not None

    if str(dis_ag.risk_level).upper() in ("HIGH", "CRITICAL") or len(dis_ag.warnings) > 0:
        assert res.decision == DecisionType.NOT_RECOMMENDED.value
        assert len(res.conflicting_evidence) > 0


def test_what_if_consistency_with_hypothetical_hazard_increase(db_session):
    """
    PHASE 14 — WHAT-IF CONSISTENCY
    Verifies that increasing wave height / wind speed to critical levels in What-If simulation
    uses the exact same RiskDecisionEngine and SafetyGuardrailEngine and results in Not Recommended.
    """
    orchestrator = AgentOrchestrator()
    query = OrchestrationQuery(
        query="What if wave height increases to 4.2m and wind reaches 65 km/h near Chennai?",
        latitude=13.0827,
        longitude=80.2707,
        context={
            "hypothetical_changes": {
                "wave_height_m": 4.2,
                "wind_speed_kmh": 65.0,
            }
        },
    )
    res = orchestrator.decide(db=db_session, query=query)

    assert res.what_if_comparison is not None
    assert res.what_if_comparison.status == "success"
    assert res.what_if_comparison.what_if_scenario.decision == DecisionType.NOT_RECOMMENDED.value
    assert res.what_if_comparison.what_if_scenario.risk_level == "CRITICAL"


def test_critical_safety_agent_failure_does_not_assume_safe(db_session):
    """
    PHASE 18 — ERROR HANDLING
    Verifies that if a critical safety agent (`disaster_safety`) fails with an exception,
    the orchestrator does NOT silently return Suitable or high confidence.
    """
    class FailingDisasterService:
        def assess_safety(self, db, query):
            raise RuntimeError("Simulated IMD/INCOIS safety service outage")

    executor = AgentExecutor(disaster_service=FailingDisasterService(), parallel_execution=False)
    orchestrator = AgentOrchestrator(executor=executor)

    query = OrchestrationQuery(
        query="Can I go fishing near Chennai today?",
        latitude=13.0827,
        longitude=80.2707,
    )
    res = orchestrator.decide(db=db_session, query=query)

    dis_ag = next((a for a in res.agents_consulted if a.agent_name == "Disaster & Safety"), None)
    assert dis_ag is not None
    assert dis_ag.status == AgentStatus.ERROR.value
    assert dis_ag.success is False
    assert res.decision != DecisionType.SUITABLE.value
    assert res.confidence <= 45

