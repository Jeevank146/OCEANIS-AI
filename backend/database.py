import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker


# ============================================================
# ENVIRONMENT CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env", override=False)


# ============================================================
# DATABASE CONFIGURATION
# ============================================================

def resolve_database_url() -> str:
    """
    Resolve and normalize the PostgreSQL/PostGIS connection URL from environment
    variables without falling back to hardcoded credentials.
    """
    raw_url = (os.getenv("DATABASE_URL") or "").strip()

    if not raw_url:
        pg_user = (os.getenv("POSTGRES_USER") or "").strip()
        pg_password = (os.getenv("POSTGRES_PASSWORD") or "").strip()
        pg_host = (os.getenv("POSTGRES_HOST") or "localhost").strip()
        pg_port = (os.getenv("POSTGRES_PORT") or "5432").strip()
        pg_db = (os.getenv("POSTGRES_DB") or "oceanis").strip()

        if pg_user and pg_password:
            raw_url = (
                f"postgresql+psycopg://{pg_user}:{pg_password}"
                f"@{pg_host}:{pg_port}/{pg_db}"
            )
        else:
            raise RuntimeError(
                "DATABASE_URL environment variable is not configured. "
                "Set DATABASE_URL (or POSTGRES_USER and POSTGRES_PASSWORD) in backend/.env."
            )

    if raw_url.startswith("postgres://"):
        return raw_url.replace("postgres://", "postgresql+psycopg://", 1)

    if raw_url.startswith("postgresql://") and not raw_url.startswith("postgresql+"):
        return raw_url.replace("postgresql://", "postgresql+psycopg://", 1)

    return raw_url


DATABASE_URL = resolve_database_url()


# ============================================================
# SQLALCHEMY ENGINE
# ============================================================

def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


engine = create_engine(
    DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
    pool_size=_env_int("DB_POOL_SIZE", 5),
    max_overflow=_env_int("DB_MAX_OVERFLOW", 10),
    pool_recycle=1800,
    connect_args={
        "connect_timeout": 10
    }
)


# ============================================================
# DATABASE SESSION
# ============================================================

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)


# ============================================================
# DATABASE DEPENDENCY
# ============================================================

def get_db():
    db = SessionLocal()

    try:
        yield db

    finally:
        db.close()


# ============================================================
# DATABASE CONNECTION TEST
# ============================================================

def test_database_connection() -> str:
    """
    Verify PostgreSQL connectivity and PostGIS availability without returning
    internal server or extension version banners.
    """
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT PostGIS_Version();"))
            return "enabled"
    except Exception as e:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1;"))
                return "unavailable"
        except Exception:
            raise e


# ============================================================
# INITIALIZE DATABASE TABLES
# ============================================================

def init_db():

    from models import Base

    Base.metadata.create_all(
        bind=engine
    )


# ============================================================
# DATABASE SHUTDOWN
# ============================================================

def close_database():

    engine.dispose()
