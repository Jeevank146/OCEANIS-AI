# 🌊 OCEANIS — Ocean Intelligence & Decision System

> **Turning Ocean Data into Intelligent Decisions.**

OCEANIS (Ocean Intelligence & Decision System) is an AI-powered Marine Intelligence and Decision Support Platform designed to transform complex ocean, weather, satellite, geospatial, fishing, and marine safety data into actionable, evidence-based maritime intelligence.

OCEANIS brings together real marine observations, satellite Earth Observation, oceanographic data, weather information, Potential Fishing Zone (PFZ) intelligence, geospatial information, disaster warnings, and operational constraints through a collaborative multi-agent architecture.

The platform is designed to support fishermen, maritime operators, rescue and safety teams, disaster-management authorities, fisheries stakeholders, researchers, and other marine decision-makers.

---

## 🏆 Mindsprint Hackathon 2026

- **Problem:** ORCA — Marine EcOsystem Reasoning with Collaborative Agents
- **Theme:** Disaster Management
- **Category:** Software
- **Project:** OCEANIS — Ocean Intelligence & Decision System

---

# 🎯 Problem Statement

Marine decision-making requires information from many different sources.

A fisherman, vessel operator, rescue team, or maritime authority may need to consider:

- Weather conditions
- Wind
- Rain
- Waves
- Swell
- Ocean currents
- Sea Surface Temperature (SST)
- Chlorophyll-a
- Satellite observations
- Potential Fishing Zones
- Cyclone and marine warnings
- Storm surge and hazard zones
- Maritime boundaries
- Restricted and protected areas
- Navigation routes
- Vessel operating conditions

These datasets are often distributed across different systems and are difficult to interpret together.

Traditional applications generally focus on one individual problem such as weather, maps, fishing, satellite imagery, or route planning.

OCEANIS addresses this limitation by creating a unified marine intelligence layer where multiple specialized AI agents collaborate with real marine data and a safety-aware decision engine.

---

# 💡 Proposed Solution

OCEANIS converts a user's natural-language marine question into an intelligent decision-support workflow.

The system understands:

- What the user is asking
- Where the user is operating
- Which marine domains are relevant
- Which data sources are required
- What evidence is available
- How fresh that evidence is
- How confident the system should be
- Whether safety constraints affect the decision
- Whether a What-If scenario should be simulated

The final response is generated from structured evidence rather than relying only on free-form AI generation.

---

# 🧠 OCEANIS Intelligence Workflow

```text
USER QUERY / LOCATION
        ↓
QUERY UNDERSTANDING
        ↓
INTENT + LOCATION RESOLUTION
        ↓
AGENT ORCHESTRATOR
        ↓
SIX DOMAIN AGENTS
        ↓
REAL MARINE DATA RETRIEVAL
        ↓
DOMAIN-SPECIFIC REASONING
        ↓
EVIDENCE FUSION
        ↓
DATA FRESHNESS ASSESSMENT
        ↓
CONFIDENCE / UNCERTAINTY
        ↓
SAFETY GUARDRAILS
        ↓
RISK / DECISION ENGINE
        ↓
WHAT-IF SIMULATION
        ↓
EXPLAINABLE RECOMMENDATION
```

```mermaid
flowchart TD
    A["User Query & Location"] --> B["Query Understanding & Location Resolution"]
    B --> C["AgentOrchestrator & Planner"]
    C --> D["Six Collaborative Domain Agents"]
    D --> E["Real Marine Data & PostGIS Retrieval"]
    E --> F["Evidence Fusion, Freshness & Conflict Check"]
    F --> G["Deterministic Risk Engine & Safety Guardrails"]
    G --> H["Grounded Gemini Explanation & Multilingual Output"]
```

---

## Six Collaborative Domain Agents

1. **`disaster_safety`** — Evaluates active cyclone tracks, hazard zones, and marine safety alerts.
2. **`earth_observation`** — Retrieves Sentinel-3 chlorophyll-a, sea surface temperature (SST), and optical satellite telemetry.
3. **`fishing`** — Synthesizes Potential Fishing Zone (PFZ) suitability from oceanographic and bio-optical evidence.
4. **`geospatial_navigation`** — Evaluates coastal/inland classification, refuge ports, and restricted/protected zone intersections via PostGIS.
5. **`marine_conditions`** — Assesses wave, swell, wind-wave, ocean current, and SST observations.
6. **`marine_operations`** — Performs route-wide operational risk assessment (`risk_level`, `evidence_status`, `risk_dimensions`, `provider_conflicts`).

---

## Technology Stack

- **Frontend:** React 19, TypeScript, Vite, React Router, Leaflet, `@auth0/auth0-react`
- **Backend:** Python, FastAPI, SQLAlchemy, Pydantic, `pyjwt[crypto]`, `redis`
- **Database:** PostgreSQL + PostGIS (`postgis/postgis:17-3.5`)
- **AI & Orchestration:** Custom Python `AgentOrchestrator`, `RequestObservationCache`, Google Gemini (`gemini-2.5-flash`)

---

## Data Sources and Integrations

- **INCOIS:** RSMC THREDDS / OPeNDAP (HYCOM currents/SST, WW3 wave/swell) — *Implemented & verified*
- **Copernicus Marine (CMEMS):** Ocean physics (`uo`, `vo`, `thetao`, `so`) — *Implemented & verified*
- **Sentinel-3 / Earth Observation:** OLCI chlorophyll-a & ancillary SST — *Implemented & verified*
- **Open-Meteo (Fallback):** Marine & weather forecast fallback — *Implemented & verified*
- **IMD:** Regional weather/cyclone bulletins — *Implemented; live endpoint currently returns HTTP 403 (credentials pending)*
- **GIS / PostGIS:** Ports, restricted zones, protected zones, hazard zones — *Implemented & verified*

> **Note:** External provider availability depends on upstream connectivity and credentials. OCEANIS does not replace official marine or meteorological warnings.

---

## Key Platform Capabilities

- Dynamic coordinate-based marine intelligence (`LocationContext` + `/api/v1/marine/conditions-dynamic`)
- Evidence-based Marine Risk Engine with per-dimension status (`ASSESSED`, `UNAVAILABLE`, `STALE`, `CONFLICTED`, `NOT_APPLICABLE`)
- Six-agent parallel orchestration with failure isolation and request-scoped observation caching
- SSRF-validated data-source management, sanitized API errors, and `owner_sub` operation isolation
- Multilingual UI & voice support (English, తెలుగు, हिन्दी, தமிழ்) with request cancellation and progressive loading

---

## Project Architecture

- `frontend/` — React + TypeScript + Vite SPA (`src/pages/`, `src/context/`, `src/services/api.ts`)
- `backend/` — FastAPI application (`api/v1/`, `agents/`, `orchestrator/`, `connectors/`, `services/`, `models/`, `schemas/`, `ingestion/`)
- `docs/` — Setup and audit documentation

---

## Developer Setup

See [`docs/DEVELOPMENT_SETUP.md`](docs/DEVELOPMENT_SETUP.md) for backend, frontend, environment, and test commands.

---

## Restructuring Audit

See [`docs/RESTRUCTURE_AUDIT.md`](docs/RESTRUCTURE_AUDIT.md) for the safe-cleanup scope, preserved artifacts, static checks, and remaining runtime verification.

---

## Current Limitations and Future Scope

- **Deferred Production Infrastructure:** Live Auth0 tenant provisioning and Redis distributed rate-limiting store are wired in code and verified with mocks, awaiting production credentials/infrastructure.
- **IMD Live Authorization:** Institutional credentials are required to resolve HTTP `403` on the live IMD bulletin endpoint.
- **Additional Telemetry:** GEBCO bathymetry, live external cyclone-track ingestion, and persisted visibility observations are not yet implemented.
- **Browser E2E:** Full 11-module automated browser E2E verification is pending Chrome DevTools remote-debugging setup.
