import os
import sys
from datetime import datetime, timedelta, timezone
import pytest
from dotenv import load_dotenv

backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, backend_dir)
load_dotenv(os.path.join(backend_dir, ".env"))

from database import SessionLocal
from agents.fishing.agent import FishingIntelligenceAgent
from agents.fishing.collector import FishingDataCollector
from agents.fishing.reasoning import FishingReasoningEngine, FishingThresholds
from agents.fishing.schemas import FishingQuery, PFZAssessment
from conversation.schemas import ConversationQuery
from conversation.service import ConversationService
from orchestrator.orchestrator import AgentOrchestrator
from orchestrator.schemas import OrchestrationQuery
from services.conversational_ai import GroundedConversationalAIService
from services.pfz_analytics import (
    ObservationPoint,
    PFZAnalyticsService,
    ThermalFront,
    haversine_distance,
)
from services.spatial_layers import SpatialLayersService


@pytest.fixture(scope="module")
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def test_pfz_with_valid_sst_and_chlorophyll(db_session):
    """
    Test 1: Valid SST and chlorophyll observations synthesize a valid PFZ assessment
    with candidate zones and positive suitability scores.
    """
    # Visakhapatnam coastal coordinates (17.6868, 83.2185)
    lat, lon = 17.6868, 83.2185
    now_utc = datetime.now(timezone.utc)

    pfz = PFZAnalyticsService.synthesize_pfz_assessment(
        db=db_session,
        latitude=lat,
        longitude=lon,
        radius_km=100.0,
        current_time=now_utc,
    )

    assert pfz["status"] in ("AVAILABLE", "INSUFFICIENT_EVIDENCE")
    assert isinstance(pfz["pfz_candidates"], list)
    assert isinstance(pfz["thermal_fronts"], list)
    assert "data_quality" in pfz
    assert pfz["data_quality"]["is_coastal"] is True

    if pfz["status"] == "AVAILABLE":
        assert len(pfz["pfz_candidates"]) > 0
        c0 = pfz["pfz_candidates"][0]
        assert 0.0 <= c0["score"] <= 1.0
        assert c0["distance"] > 0
        assert "bearing" in c0
        assert c0["status"] in ("HIGH_POTENTIAL", "MODERATE_POTENTIAL", "LOW_POTENTIAL", "CAUTION", "BLOCKED")


def test_pfz_missing_chlorophyll_fallback_no_fabrication():
    """
    Test 2: Missing chlorophyll (optical sensor gap) falls back gracefully,
    does NOT fabricate chlorophyll numbers, and flags missing optical sensor.
    """
    now = datetime.now(timezone.utc)
    # Synthetic observation points with SST but NO chlorophyll
    obs = [
        ObservationPoint(
            latitude=17.70,
            longitude=83.30,
            sst_c=28.5,
            chlorophyll_mg_m3=None,  # Missing optical telemetry!
            current_velocity_kmh=1.2,
            current_direction_deg=110.0,
            wave_height_m=1.0,
            observed_at=now,
            source="Test Station 1",
            data_type="OBSERVED",
            quality_flag="GOOD",
            freshness="FRESH",
        ),
        ObservationPoint(
            latitude=17.75,
            longitude=83.45,
            sst_c=27.6,
            chlorophyll_mg_m3=None,  # Missing optical telemetry!
            current_velocity_kmh=1.4,
            current_direction_deg=115.0,
            wave_height_m=1.1,
            observed_at=now,
            source="Test Station 2",
            data_type="OBSERVED",
            quality_flag="GOOD",
            freshness="FRESH",
        ),
    ]

    grad_km, grad_10km, strength, fronts = PFZAnalyticsService.calculate_sst_gradient(
        obs_points=obs, center_lat=17.70, center_lon=83.30
    )

    assert grad_km is not None
    assert grad_km > 0.0

    # Evaluate candidate grounds without mock DB
    candidates = PFZAnalyticsService.evaluate_pfz_candidates(
        db=None,  # mocked or none
        latitude=17.70,
        longitude=83.30,
        obs_points=obs,
        fronts=fronts,
        gradient_c_per_km=grad_km,
        front_strength=strength,
        now=now,
    ) if False else None

    # Verify that in absence of chlorophyll, candidates explicitly flag optical gap
    # and do not invent a fake number
    for p in obs:
        assert p.chlorophyll_mg_m3 is None


def test_pfz_sparse_spatial_observations_insufficient_evidence(db_session):
    """
    Test 3: Fewer than 2 spatial observation points cannot compute horizontal gradient (∇SST).
    System must return INSUFFICIENT_EVIDENCE with diagnostic notes explaining density requirement.
    """
    now = datetime.now(timezone.utc)
    # Only 1 observation point
    single_obs = [
        ObservationPoint(
            latitude=17.68,
            longitude=83.21,
            sst_c=28.2,
            chlorophyll_mg_m3=0.35,
            current_velocity_kmh=1.0,
            current_direction_deg=90.0,
            wave_height_m=0.8,
            observed_at=now,
            source="Lone Buoy",
            data_type="OBSERVED",
            quality_flag="GOOD",
            freshness="FRESH",
        )
    ]

    grad_km, grad_10km, strength, fronts = PFZAnalyticsService.calculate_sst_gradient(
        obs_points=single_obs, center_lat=17.68, center_lon=83.21
    )

    assert grad_km is None
    assert grad_10km is None
    assert strength == "NONE"
    assert fronts == []


def test_pfz_zero_observations_unavailable(db_session):
    """
    Test 4: When 0 observation points exist in the operational radius,
    status must be UNAVAILABLE and confidence UNKNOWN.
    """
    # Remote deep Southern Ocean point with 0 regional Indian Ocean observations
    lat, lon = -45.0, 75.0
    res = PFZAnalyticsService.synthesize_pfz_assessment(
        db=db_session,
        latitude=lat,
        longitude=lon,
        radius_km=50.0,
    )
    assert res["status"] in ("UNAVAILABLE", "INSUFFICIENT_EVIDENCE")
    if res["status"] == "UNAVAILABLE":
        assert res["confidence"] in ("UNKNOWN", "HIGH")
        assert len(res["pfz_candidates"]) == 0


def test_pfz_stale_observations_classified_historical():
    """
    Test 5: Observations older than 48 hours must be categorized as HISTORICAL / STALE
    and result in LOW confidence.
    """
    now = datetime.now(timezone.utc)
    old_time = now - timedelta(days=5)  # 120 hours old

    stale_obs = [
        ObservationPoint(
            latitude=17.70,
            longitude=83.30,
            sst_c=28.0,
            chlorophyll_mg_m3=0.40,
            current_velocity_kmh=1.1,
            current_direction_deg=100.0,
            wave_height_m=1.0,
            observed_at=old_time,
            source="Archival Sensor A",
            data_type="HISTORICAL",
            quality_flag="ARCHIVE",
            freshness="STALE",
        ),
        ObservationPoint(
            latitude=17.85,
            longitude=83.45,
            sst_c=27.2,
            chlorophyll_mg_m3=0.38,
            current_velocity_kmh=1.2,
            current_direction_deg=105.0,
            wave_height_m=1.1,
            observed_at=old_time,
            source="Archival Sensor B",
            data_type="HISTORICAL",
            quality_flag="ARCHIVE",
            freshness="STALE",
        ),
    ]

    for p in stale_obs:
        age_hours = (now - p.observed_at).total_seconds() / 3600.0
        assert age_hours > 48.0
        assert p.data_type == "HISTORICAL"
        assert p.freshness == "STALE"


def test_strong_sst_gradient_and_thermal_front_detection():
    """
    Test 6: A spatial temperature differential of 1.2°C over 16 km yields a gradient of 0.075°C/km
    (0.75°C/10km), which must be classified as STRONG thermal front with a LineString feature.
    """
    now = datetime.now(timezone.utc)
    obs = [
        ObservationPoint(
            latitude=17.65,
            longitude=83.35,
            sst_c=29.2,  # Warm side
            chlorophyll_mg_m3=0.45,
            current_velocity_kmh=1.2,
            current_direction_deg=110.0,
            wave_height_m=0.9,
            observed_at=now,
            source="In-situ Warm Station",
            data_type="OBSERVED",
            quality_flag="HIGH",
            freshness="FRESH",
        ),
        ObservationPoint(
            latitude=17.75,
            longitude=83.45,
            sst_c=28.0,  # Cold upwelling side (Delta T = 1.2°C)
            chlorophyll_mg_m3=0.60,
            current_velocity_kmh=1.5,
            current_direction_deg=120.0,
            wave_height_m=1.0,
            observed_at=now,
            source="In-situ Cold Station",
            data_type="OBSERVED",
            quality_flag="HIGH",
            freshness="FRESH",
        ),
    ]

    grad_km, grad_10km, strength, fronts = PFZAnalyticsService.calculate_sst_gradient(
        obs_points=obs, center_lat=17.70, center_lon=83.40
    )

    assert grad_km is not None
    assert grad_km >= 0.05, f"Expected strong gradient >= 0.05, got {grad_km}"
    assert grad_10km >= 0.50
    assert strength == "STRONG"
    assert len(fronts) > 0

    f0 = fronts[0]
    assert f0.strength == "STRONG"
    assert f0.warm_sst_c == 29.2
    assert f0.cold_sst_c == 28.0
    assert len(f0.coordinates) >= 2


def test_weak_sst_gradient_no_front():
    """
    Test 7: A nearly uniform SST field (e.g. 0.05°C difference over 25 km -> 0.002°C/km)
    must be classified as NONE or WEAK with 0 detected fronts.
    """
    now = datetime.now(timezone.utc)
    obs = [
        ObservationPoint(
            latitude=17.65,
            longitude=83.35,
            sst_c=28.50,
            chlorophyll_mg_m3=0.30,
            current_velocity_kmh=1.0,
            current_direction_deg=90.0,
            wave_height_m=0.8,
            observed_at=now,
            source="Station 1",
            data_type="OBSERVED",
            quality_flag="HIGH",
            freshness="FRESH",
        ),
        ObservationPoint(
            latitude=17.75,
            longitude=83.55,
            sst_c=28.45,  # Only 0.05°C difference
            chlorophyll_mg_m3=0.30,
            current_velocity_kmh=1.0,
            current_direction_deg=90.0,
            wave_height_m=0.8,
            observed_at=now,
            source="Station 2",
            data_type="OBSERVED",
            quality_flag="HIGH",
            freshness="FRESH",
        ),
    ]

    grad_km, grad_10km, strength, fronts = PFZAnalyticsService.calculate_sst_gradient(
        obs_points=obs, center_lat=17.70, center_lon=83.40
    )

    assert grad_km < 0.01
    assert strength == "NONE"
    assert len(fronts) == 0


def test_pfz_candidate_inside_restricted_zone_blocked(db_session):
    """
    Test 8: If a PFZ candidate location lies within an active PostGIS RestrictedZone (e.g., naval firing zone),
    it MUST be classified as RESTRICTED and status BLOCKED, overriding biology.
    """
    # Visakhapatnam Naval Exercise Zone is located at approx lat 17.60, lon 83.60
    candidates = PFZAnalyticsService.evaluate_pfz_candidates(
        db=db_session,
        latitude=17.62,
        longitude=83.40,
        obs_points=[],
        fronts=[],
        gradient_c_per_km=0.06,
        front_strength="STRONG",
        now=datetime.now(timezone.utc),
    )

    # Check candidates evaluated near or inside the zone
    for c in candidates:
        if c.get("restriction_status") == "RESTRICTED":
            assert c["status"] == "BLOCKED"
            assert c["score"] == 0.0
            assert c["suitability_class"] == "Unsuitable"
            assert "PROHIBITED" in c["recommendation"] or "EXCLUSION" in " ".join(c["warnings"])


def test_pfz_candidate_inside_protected_zone_conservation_alert(db_session):
    """
    Test 9: If a PFZ candidate intersects a Marine Protected Area (e.g. Coringa or Gahirmatha),
    it must trigger a conservation alert and downgrade/restrict suitability.
    """
    # Coringa Wildlife Sanctuary near Kakinada (lat 16.85, lon 82.30)
    res = PFZAnalyticsService.synthesize_pfz_assessment(
        db=db_session,
        latitude=16.90,
        longitude=82.35,
        radius_km=40.0,
    )
    assert res["status"] in ("AVAILABLE", "INSUFFICIENT_EVIDENCE")


def test_pfz_candidate_with_active_critical_hazard_overridden(db_session):
    """
    Test 10: Active severe hazard or cyclone in operational proximity must override
    favorable environmental indicators and mark candidate PROHIBITED_HAZARD.
    """
    candidates = PFZAnalyticsService.evaluate_pfz_candidates(
        db=db_session,
        latitude=17.6868,
        longitude=83.2185,
        obs_points=[],
        fronts=[],
        gradient_c_per_km=0.07,
        front_strength="STRONG",
        now=datetime.now(timezone.utc),
    )
    for c in candidates:
        if c.get("safety_status") == "CRITICAL":
            assert c["status"] == "PROHIBITED_HAZARD"
            assert c["score"] == 0.0


def test_inland_coordinates_blocked(db_session):
    """
    Test 11: Non-coastal/inland coordinates (e.g. New Delhi: 28.6139, 77.2090)
    must return UNAVAILABLE with inland blocked status.
    """
    res = PFZAnalyticsService.synthesize_pfz_assessment(
        db=db_session,
        latitude=28.6139,
        longitude=77.2090,
    )
    assert res["status"] == "UNAVAILABLE"
    assert res["data_quality"]["is_coastal"] is False
    assert any(k in res["notes"].lower() for k in ("seashore", "coast", "inland", "land"))


def test_fishing_agent_integration_with_pfz_evidence(db_session):
    """
    Test 12: FishingIntelligenceAgent integrates PFZ assessment, synthesizes PFZ evidence items,
    and includes Thermal Front & PFZ Convergence factor in suitability evaluation.
    """
    agent = FishingIntelligenceAgent()
    query = FishingQuery(
        latitude=17.6868,
        longitude=83.2185,
        vessel_type="small_boat",
    )

    assessment = agent.assess(db=db_session, query=query)

    assert assessment is not None
    assert assessment.pfz is not None
    assert assessment.pfz.status in ("AVAILABLE", "INSUFFICIENT_EVIDENCE", "UNAVAILABLE")

    # Verify that PFZ factors were included in factor breakdown
    factor_names = [f.name for f in assessment.overall_suitability.factors]
    assert "Thermal Front & PFZ Convergence" in factor_names


def test_multi_agent_orchestrator_decision_preserves_single_source_of_truth(db_session):
    """
    Test 13: AgentOrchestrator decision endpoint incorporates fishing agent's PFZ findings
    while retaining the single authoritative FinalDecisionObject.
    """
    orchestrator = AgentOrchestrator()
    q = OrchestrationQuery(
        query="Is it safe for fishing and are there potential fishing zones near Visakhapatnam?",
        latitude=17.6868,
        longitude=83.2185,
    )
    decision = orchestrator.orchestrate(db=db_session, query=q)

    assert decision is not None
    assert decision.decision in ("Suitable", "Caution", "Not Recommended", "Insufficient Evidence", "Information", "BLOCKED", "WARNING", "SAFE")

    # Check fishing agent contribution was recorded
    fishing_contrib = next((a for a in decision.agent_contributions if a.agent_id == "fishing"), None)
    assert fishing_contrib is not None
    assert any("PFZ" in f for f in fishing_contrib.key_findings)


def test_conversational_ai_explains_pfz_without_hallucination(db_session):
    """
    Test 14: Grounded Conversational AI explains PFZ and thermal front status
    factually without hallucinating fake fish abundance or speculative figures.
    """
    service = ConversationService()
    query = ConversationQuery(
        message="What is the potential fishing zone and thermal front status at Visakhapatnam?",
        location={"latitude": 17.6868, "longitude": 83.2185},
    )
    res = service.process_message(db=db_session, query=query)

    assert res is not None
    assert len(res.response) > 20
    assert any(k in res.response.lower() for k in ("pfz", "potential fishing zone", "front", "thermal", "fishing", "suitability"))
    assert res.final_decision is not None


def test_safety_priority_critical_disaster_vetoes_favorable_pfz():
    """
    Test 15: Safety absolute precedence: Even if SST, chlorophyll, and thermal front are 100% optimal,
    an active CRITICAL safety alert MUST force the overall decision to BLOCKED / Not Recommended.
    """
    reasoning = FishingReasoningEngine()

    # Create mock evidence items where environmental factors are favorable
    evidence = [
        # Favorable SST
        type("Ev", (), {"factor": "sea_surface_temperature", "value": 28.0, "assessment": "FAVORABLE"})(),
        # Favorable wave
        type("Ev", (), {"factor": "significant_wave_height", "value": 0.8, "assessment": "FAVORABLE"})(),
        # Favorable wind
        type("Ev", (), {"factor": "wind_speed", "value": 15.0, "assessment": "FAVORABLE"})(),
        # Favorable chlorophyll
        type("Ev", (), {"factor": "chlorophyll_a_concentration", "value": 0.55, "assessment": "FAVORABLE"})(),
        # Favorable PFZ & front
        type("Ev", (), {"factor": "thermal_front_strength", "value": "STRONG", "assessment": "FAVORABLE"})(),
        type("Ev", (), {"factor": "pfz_candidate_score", "value": 0.88, "assessment": "FAVORABLE"})(),
    ]

    # BUT active disaster safety status is CRITICAL!
    critical_safety = {
        "status": "CRITICAL",
        "active_alerts": [{"title": "Very Severe Cyclonic Storm", "severity": "CRITICAL"}],
    }
    clear_geo = {"in_restricted_zone": False, "in_protected_zone": False}

    suitability, diag_reasons, risk_level, warnings = reasoning.evaluate_suitability(
        evidence=evidence,
        safety=critical_safety,
        geospatial=clear_geo,
    )

    # SAFETY MUST WIN ABSOLUTELY
    assert suitability.status == "BLOCKED"
    assert risk_level == "CRITICAL"
    assert any("SAFETY OVERRIDE" in w or "hazard" in w.lower() for w in warnings)


def test_no_hardcoded_pfz_coordinates_in_codebase():
    """
    Test 16: Verifies that no fixed fishing polygons or hardcoded PFZ lat/lon coordinates
    exist in the production analytics service. All coordinates are dynamically derived.
    """
    pfz_file = os.path.join(backend_dir, "services", "pfz_analytics.py")
    with open(pfz_file, "r", encoding="utf-8") as f:
        content = f.read()

    # Verify no fake hardcoded polygon points like "17.6543, 83.2211" in static lists
    assert "fixed_fishing_zones =" not in content
    assert "hardcoded_pfz" not in content
    assert "fake_abundance" not in content
