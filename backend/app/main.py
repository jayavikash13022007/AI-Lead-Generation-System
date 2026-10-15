from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.database import engine, Base, ensure_runtime_schema
from app.routers import auth as auth_router, debug as debug_router, leads as leads_router, ai as ai_router, discovery as discovery_router, linkedin_discovery as linkedin_discovery_router, csv_sync as csv_sync_router, messages as messages_router, conversations as conversations_router
# Import models to ensure they are registered on the Base metadata
from app import models

# Create database tables
Base.metadata.create_all(bind=engine)
ensure_runtime_schema()

app = FastAPI(
    title="AI Lead Generation & CRM System API",
    description="Backend API for CRM platform with AI scoring, personal emails, pipeline, and reminders",
    version="1.0.0"
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.FRONTEND_ORIGINS,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers
app.include_router(auth_router.router)
app.include_router(debug_router.router)
app.include_router(leads_router.router)
app.include_router(ai_router.router)
app.include_router(discovery_router.router)
app.include_router(linkedin_discovery_router.router)
app.include_router(csv_sync_router.router)
app.include_router(messages_router.router)
app.include_router(conversations_router.router)

@app.get("/")
def read_root():
    return {
        "message": "Welcome to the AI Lead Generation & CRM System API!",
        "status": "online",
        "documentation": "/docs"
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.PORT, reload=True)
