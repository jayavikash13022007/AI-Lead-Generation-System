import json
from typing import List

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app import models, schemas
from app.database import get_db
from app.services import discovery_service

LOCAL_USER_EMAIL = "local-demo@leadsphere.dev"

router = APIRouter(
    prefix="/api/discovery",
    tags=["Lead Discovery"],
)


@router.post("/jobs", response_model=schemas.DiscoveryJobResponse, status_code=status.HTTP_201_CREATED)
def create_discovery_job(
    job_in: schemas.DiscoveryJobCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    current_user = get_local_user(db)
    seed_urls = sanitize_seed_urls(job_in.seed_urls)

    job = models.DiscoveryJob(
        user_id=current_user.id,
        industry=job_in.industry,
        location=job_in.location,
        job_title=job_in.job_title,
        company_size=job_in.company_size,
        keywords=job_in.keywords,
        seed_urls=json.dumps(seed_urls),
        max_results=job_in.max_results,
        status="queued",
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    background_tasks.add_task(discovery_service.run_discovery_job, job.id)
    return job_response(job)


@router.get("/jobs", response_model=List[schemas.DiscoveryJobResponse])
def list_discovery_jobs(
    db: Session = Depends(get_db),
):
    current_user = get_local_user(db)
    jobs = (
        db.query(models.DiscoveryJob)
        .filter(models.DiscoveryJob.user_id == current_user.id)
        .order_by(models.DiscoveryJob.created_at.desc())
        .all()
    )
    return [job_response(job) for job in jobs]


@router.get("/jobs/{job_id}", response_model=schemas.DiscoveryJobDetailResponse)
def get_discovery_job(
    job_id: int,
    db: Session = Depends(get_db),
):
    current_user = get_local_user(db)
    job = get_owned_job(job_id, current_user.id, db)
    return job_response(job, include_results=True)


@router.get("/jobs/{job_id}/results", response_model=List[schemas.DiscoveredLeadResponse])
def list_discovery_results(
    job_id: int,
    db: Session = Depends(get_db),
):
    current_user = get_local_user(db)
    get_owned_job(job_id, current_user.id, db)
    return (
        db.query(models.DiscoveredLead)
        .filter(models.DiscoveredLead.job_id == job_id)
        .order_by(models.DiscoveredLead.ai_score.desc(), models.DiscoveredLead.created_at.desc())
        .all()
    )


@router.post("/results/{result_id}/import", response_model=schemas.DiscoveryImportResponse)
def import_discovery_result(
    result_id: int,
    db: Session = Depends(get_db),
):
    current_user = get_local_user(db)
    result = get_owned_result(result_id, current_user.id, db)
    lead = import_result_to_lead(result, db)
    return {"discovered_lead": result, "lead": lead}


@router.post("/jobs/{job_id}/import", response_model=List[schemas.DiscoveryImportResponse])
def import_discovery_job_results(
    job_id: int,
    db: Session = Depends(get_db),
):
    current_user = get_local_user(db)
    job = get_owned_job(job_id, current_user.id, db)
    responses = []

    for result in job.results:
        lead = import_result_to_lead(result, db)
        responses.append({"discovered_lead": result, "lead": lead})

    return responses


def get_local_user(db: Session) -> models.User:
    user = db.query(models.User).filter(models.User.email == LOCAL_USER_EMAIL).first()
    if user:
        return user

    user = models.User(
        username="Local Demo",
        email=LOCAL_USER_EMAIL,
        hashed_password="auth-disabled",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def import_result_to_lead(result: models.DiscoveredLead, db: Session) -> models.Lead:
    if result.ai_score is None or not result.priority or not result.ai_reason:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot import this result because it has not been qualified by Gemini.",
        )

    if result.imported_lead_id:
        existing = db.query(models.Lead).filter(models.Lead.id == result.imported_lead_id).first()
        if existing:
            return existing

    lead = None
    if result.email:
        lead = db.query(models.Lead).filter(models.Lead.email == result.email).first()
    if not lead and result.linkedin_url:
        lead = db.query(models.Lead).filter(models.Lead.linkedin_url == result.linkedin_url).first()

    if not lead:
        lead = models.Lead(
            name=result.name or result.company or "Discovered Lead",
            email=result.email,
            phone=result.phone,
            company=result.company,
            job_title=result.job_title,
            industry=result.industry,
            company_size=result.job.company_size if result.job else None,
            website=result.website,
            linkedin_url=result.linkedin_url,
            source="LinkedIn",
            status="New",
        )
        lead.score = result.ai_score
        lead.priority = result.priority
        lead.ai_reason = result.ai_reason
        db.add(lead)
        db.commit()
        db.refresh(lead)
    else:
        lead.name = lead.name or result.name or result.company or "Discovered Lead"
        lead.email = lead.email or result.email
        lead.phone = lead.phone or result.phone
        lead.company = lead.company or result.company
        lead.job_title = lead.job_title or result.job_title
        lead.industry = lead.industry or result.industry
        lead.company_size = lead.company_size or (result.job.company_size if result.job else None)
        lead.website = lead.website or result.website
        lead.linkedin_url = lead.linkedin_url or result.linkedin_url
        lead.source = lead.source or "LinkedIn"
        lead.score = result.ai_score
        lead.priority = result.priority
        lead.ai_reason = result.ai_reason
        db.commit()
        db.refresh(lead)

    result.imported_lead_id = lead.id
    db.commit()
    db.refresh(result)
    return lead


def get_owned_job(job_id: int, user_id: int, db: Session) -> models.DiscoveryJob:
    job = (
        db.query(models.DiscoveryJob)
        .filter(models.DiscoveryJob.id == job_id, models.DiscoveryJob.user_id == user_id)
        .first()
    )
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Discovery job with id {job_id} not found",
        )
    return job


def get_owned_result(result_id: int, user_id: int, db: Session) -> models.DiscoveredLead:
    result = (
        db.query(models.DiscoveredLead)
        .join(models.DiscoveryJob)
        .filter(models.DiscoveredLead.id == result_id, models.DiscoveryJob.user_id == user_id)
        .first()
    )
    if not result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Discovery result with id {result_id} not found",
        )
    return result


def job_response(job: models.DiscoveryJob, include_results: bool = False):
    payload = {
        "id": job.id,
        "industry": job.industry,
        "location": job.location,
        "job_title": job.job_title,
        "company_size": job.company_size,
        "keywords": job.keywords,
        "seed_urls": parse_seed_urls(job.seed_urls),
        "max_results": job.max_results,
        "status": job.status,
        "error": job.error,
        "created_at": job.created_at,
        "completed_at": job.completed_at,
    }
    if include_results:
        payload["results"] = job.results
        return schemas.DiscoveryJobDetailResponse(**payload)
    return schemas.DiscoveryJobResponse(**payload)


def parse_seed_urls(value: str) -> List[str]:
    if not value:
        return []
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed]


def sanitize_seed_urls(seed_urls: List[str]) -> List[str]:
    return discovery_service.sanitize_seed_urls(seed_urls)
