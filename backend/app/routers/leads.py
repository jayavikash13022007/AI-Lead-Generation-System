from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_
from typing import List, Optional
from app.database import get_db
from app import models, schemas

router = APIRouter(
    prefix="/api/leads",
    tags=["Leads"],
)

@router.post("", response_model=schemas.LeadResponse, status_code=status.HTTP_201_CREATED)
def create_lead(lead_in: schemas.LeadCreate, db: Session = Depends(get_db)):
    db_lead = models.Lead(**lead_in.model_dump())
    db.add(db_lead)
    db.commit()
    db.refresh(db_lead)
    return db_lead

@router.get("", response_model=List[schemas.LeadResponse])
def get_leads(
    db: Session = Depends(get_db),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    search: Optional[str] = Query(None, description="Search by name, company, job title or email"),
    status_filter: Optional[str] = Query(None, alias="status", description="Filter by lead status"),
    priority_filter: Optional[str] = Query(None, alias="priority", description="Filter by AI priority")
):
    query = db.query(models.Lead)
    
    # Text search
    if search:
        search_pattern = f"%{search}%"
        query = query.filter(
            or_(
                models.Lead.name.like(search_pattern),
                models.Lead.company.like(search_pattern),
                models.Lead.email.like(search_pattern),
                models.Lead.job_title.like(search_pattern)
            )
        )
        
    # Categorical filters
    if status_filter:
        query = query.filter(models.Lead.status == status_filter)
    if priority_filter:
        query = query.filter(models.Lead.priority == priority_filter)
        
    # Pagination
    return query.order_by(models.Lead.created_at.desc()).offset(skip).limit(limit).all()

@router.get("/{id}", response_model=schemas.LeadResponse)
def get_lead(id: int, db: Session = Depends(get_db)):
    lead = db.query(models.Lead).filter(models.Lead.id == id).first()
    if not lead:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead with id {id} not found"
        )
    return lead

@router.put("/{id}", response_model=schemas.LeadResponse)
def update_lead(id: int, lead_in: schemas.LeadUpdate, db: Session = Depends(get_db)):
    lead = db.query(models.Lead).filter(models.Lead.id == id).first()
    if not lead:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead with id {id} not found"
        )
        
    update_data = lead_in.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(lead, key, value)
        
    db.commit()
    db.refresh(lead)
    return lead

@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_lead(id: int, db: Session = Depends(get_db)):
    lead = db.query(models.Lead).filter(models.Lead.id == id).first()
    if not lead:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead with id {id} not found"
        )
        
    db.delete(lead)
    db.commit()
    return None
