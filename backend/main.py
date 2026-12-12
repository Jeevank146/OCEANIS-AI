import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from database import close_database, test_database_connection
from ingestion.worker import BackgroundIngestionWorker
from api.v1.system import router as system_router
from api.v1.ingestion import router as ingestion_router
from api.v1.data_sources import router as data_sources_router
from api.v1.weather import router as weather_router
from api.v1.marine import router as marine_router
from api.v1.earth_observation import router as earth_observation_router
from api.v1.geospatial import router as geospatial_router
from api.v1.disaster import router as disaster_router
from api.v1.marine_operations import router as operations_router
from api.v1.fishing import router as fishing_router
from api.v1.agents import router as agents_router
from api.v1.agents.disaster_safety import router as disaster_safety_agent_router
from api.v1.agents.earth_observation import router as earth_observation_agent_router
from api.v1.agents.geospatial_navigation import router as geospatial_navigation_agent_router
from api.v1.agents.marine_conditions import router as marine_conditions_agent_router
from api.v1.agents.marine_operations import router as marine_operations_agent_router
from api.v1.orchestrator import router as orchestrator_router
from api.v1.conversation import router as conversation_router
from api.v1.location import router as location_router

logger = logging.getLogger(__name__)

DEV_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://localhost:5175",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5175",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8080",
    "http://127.0.0.1:8080",
]
PRODUCTION_FRONTEND_ORIGIN = "https://oceanis-ai.onrender.com"

ALLOWED_CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
ALLOWED_CORS_HEADERS = [
    "Authorization",
    "Content-Type",
    "Accept",
    "Origin",
    "X-Requested-With",
]


def resolve_cors_settings() -> dict:
    """Resolve environment-driven CORS settings without combining '*' and credentials."""
    environment = os.getenv("ENVIRONMENT", "development").strip().lower()
    origins = [PRODUCTION_FRONTEND_ORIGIN]
    if environment != "production":
        origins = list(DEV_CORS_ORIGINS) + origins

    configured = os.getenv("FRONTEND_ORIGIN") or os.getenv("ALLOWED_ORIGINS") or ""
    for raw_origin in configured.split(","):
        cleaned = raw_origin.strip().rstrip("/")
        if cleaned and cleaned not in origins:
            origins.append(cleaned)

    if "*" in origins:
        return {
            "allow_origins": ["*"],
            "allow_credentials": False,
            "allow_methods": ALLOWED_CORS_METHODS,
            "allow_headers": ALLOWED_CORS_HEADERS,
        }

    return {
        "allow_origins": origins,
        "allow_credentials": True,
        "allow_methods": ALLOWED_CORS_METHODS,
        "allow_headers": ALLOWED_CORS_HEADERS,
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Application startup: start background ingestion worker if enabled
    worker = BackgroundIngestionWorker.get_instance()
    worker.start()
    yield
    # Application shutdown: gracefully cancel tasks and dispose database engine
    await worker.stop()
    close_database()


app = FastAPI(
    title="OCEANIS API",
    description="Ocean Intelligence and Decision System",
    version="0.1.0",
    lifespan=lifespan,
)

cors_settings = resolve_cors_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_settings["allow_origins"],
    allow_credentials=cors_settings["allow_credentials"],
    allow_methods=cors_settings["allow_methods"],
    allow_headers=cors_settings["allow_headers"],
)

app.include_router(system_router, prefix="/api/v1")
app.include_router(location_router, prefix="/api/v1")
app.include_router(ingestion_router, prefix="/api/v1")
app.include_router(data_sources_router, prefix="/api/v1")
app.include_router(weather_router, prefix="/api/v1")
app.include_router(marine_router, prefix="/api/v1")
app.include_router(earth_observation_router, prefix="/api/v1")
app.include_router(geospatial_router, prefix="/api/v1")
app.include_router(disaster_router, prefix="/api/v1")
app.include_router(operations_router, prefix="/api/v1")
app.include_router(fishing_router, prefix="/api/v1")
app.include_router(marine_conditions_agent_router, prefix="/api/v1")
app.include_router(earth_observation_agent_router, prefix="/api/v1")
app.include_router(geospatial_navigation_agent_router, prefix="/api/v1")
app.include_router(disaster_safety_agent_router, prefix="/api/v1")
app.include_router(marine_operations_agent_router, prefix="/api/v1")
app.include_router(orchestrator_router, prefix="/api/v1")
app.include_router(conversation_router, prefix="/api/v1")
app.include_router(agents_router, prefix="/api/v1")


@app.get("/")
def root():
    return {
        "project": "OCEANIS",
        "status": "online",
        "message": "Ocean Intelligence and Decision System API",
    }


@app.get("/health")
@app.get("/api/v1/health")
def health():
    try:
        postgis_status = test_database_connection()
        return {
            "status": "healthy",
            "database": "connected",
            "postgis": postgis_status,
        }
    except Exception as error:
        logger.error("Health check database failure: %s", type(error).__name__)
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "database": "disconnected",
                "postgis": "unavailable",
                "message": "Database connectivity check failed",
            },
        )
