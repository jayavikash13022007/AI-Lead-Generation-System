import logging
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from app.config import settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Determine if we should attempt MySQL or fallback to SQLite
db_url = settings.DATABASE_URL
engine = None
SessionLocal = None

# If MySQL fails to connect, fallback to SQLite automatically to ensure a working demo
try:
    if "mysql" in db_url:
        # Check if database needs to be created first
        try:
            base_url, db_name = db_url.rsplit("/", 1)
            temp_engine = create_engine(base_url, pool_pre_ping=True)
            with temp_engine.connect() as conn:
                conn.execute(f"CREATE DATABASE IF NOT EXISTS {db_name.split('?')[0]}")
            temp_engine.dispose()
            logger.info(f"Database {db_name.split('?')[0]} verified/created successfully.")
        except Exception as e:
            logger.warning(f"Could not pre-create MySQL database, attempting direct connection. Error: {e}")

    engine = create_engine(
        db_url,
        pool_pre_ping=True,
        pool_recycle=3600
    )
    # Test connection
    with engine.connect() as conn:
        pass
    logger.info("Successfully connected to configured database: %s", db_url.split(":", 1)[0])
except Exception as e:
    logger.error(f"Failed to connect to MySQL: {e}. Falling back to SQLite for local development...")
    fallback_url = "sqlite:///./leadsphere_nojournal.db"
    engine = create_engine(
        fallback_url,
        connect_args={"check_same_thread": False} # Needed for SQLite
    )
    @event.listens_for(engine, "connect")
    def configure_sqlite(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=OFF")
        cursor.close()
    logger.info("Successfully initiated SQLite database fallback.")

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

DISCOVERED_LEAD_COLUMNS = {
    "discovered_from": "VARCHAR(500)",
    "company_location": "VARCHAR(255)",
    "description": "TEXT",
    "recent_activity": "TEXT",
    "mutual_interests": "TEXT",
    "industry_match": "TEXT",
    "ai_score": "INTEGER",
    "priority": "VARCHAR(20)",
    "ai_reason": "TEXT",
    "ideal_customer_fit": "TEXT",
    "contact_quality": "VARCHAR(20)",
    "recommended_action": "TEXT",
    "connection_request_message": "TEXT",
    "first_outreach_message": "TEXT",
    "follow_up_message": "TEXT",
}

DISCOVERY_JOB_COLUMNS = {
    "job_title": "VARCHAR(100)",
    "company_size": "VARCHAR(100)",
}

def ensure_runtime_schema():
    inspector = inspect(engine)
    table_names = inspector.get_table_names()
    add_missing_columns(inspector, "discovery_jobs", DISCOVERY_JOB_COLUMNS, table_names)
    add_missing_columns(inspector, "discovered_leads", DISCOVERED_LEAD_COLUMNS, table_names)

def add_missing_columns(inspector, table_name, column_map, table_names):
    if table_name not in table_names:
        return

    existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
    missing_columns = [
        (column_name, column_type)
        for column_name, column_type in column_map.items()
        if column_name not in existing_columns
    ]
    if not missing_columns:
        return

    with engine.begin() as conn:
        for column_name, column_type in missing_columns:
            try:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}"))
                logger.info("Added missing %s.%s column.", table_name, column_name)
            except Exception as exc:
                logger.warning("Could not add %s.%s column: %s", table_name, column_name, exc)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
