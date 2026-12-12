import logging
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from database import test_database_connection

logger = logging.getLogger("oceanis.api.system")

router = APIRouter(
    prefix="/system",
    tags=["System"],
)


@router.get("/health")
@router.get("/status")
def system_health():
    try:
        postgis_status = test_database_connection()

        return {
            "status": "healthy",
            "database": "connected",
            "postgis": postgis_status,
        }

    except Exception as error:
        logger.warning("System health check failed (%s)", type(error).__name__)
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "database": "disconnected",
                "postgis": "unavailable",
                "message": "Database connectivity check failed",
            },
        )
