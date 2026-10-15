from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from app.database import get_db
from app import models, schemas
from app.services import ai_service

router = APIRouter(
    prefix="/api/ai",
    tags=["AI Features"],
)

@router.post("/score-lead/{lead_id}", response_model=schemas.LeadResponse)
def score_lead(lead_id: int, db: Session = Depends(get_db)):
    # 1. Fetch the lead from database
    lead = db.query(models.Lead).filter(models.Lead.id == lead_id).first()
    if not lead:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead with id {lead_id} not found"
        )
        
    # 2. Call the AI service to score the lead based on company, title, industry, and size
    try:
        ai_results = ai_service.analyze_and_score_lead(
            company=lead.company,
            job_title=lead.job_title,
            industry=lead.industry,
            company_size=lead.company_size,
            website=lead.website,
            email=lead.email,
            phone=lead.phone,
            linkedin_url=lead.linkedin_url,
            evidence=lead.ai_reason,
            source_url=lead.website,
        )
    except ai_service.GeminiMissingKeyError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except ai_service.GeminiQualificationError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    
    # 3. Save results in database
    lead.score = ai_results["score"]
    lead.priority = ai_results["priority"]
    lead.ai_reason = ai_results["reason"]
    
    db.commit()
    db.refresh(lead)
    
    return lead
