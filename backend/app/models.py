from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), nullable=False)
    email = Column(String(100), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    discovery_jobs = relationship("DiscoveryJob", back_populates="user", cascade="all, delete-orphan")

class Lead(Base):
    __tablename__ = "leads"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    email = Column(String(100), nullable=True)
    phone = Column(String(20), nullable=True)
    company = Column(String(100), nullable=True)
    job_title = Column(String(100), nullable=True)
    industry = Column(String(100), nullable=True)
    company_size = Column(String(50), nullable=True)
    website = Column(String(255), nullable=True)
    linkedin_url = Column(String(255), nullable=True)
    source = Column(String(50), nullable=True)
    status = Column(String(50), default="New") # New, Contacted, Replied, Qualified, Converted, Lost
    score = Column(Integer, nullable=True)
    priority = Column(String(20), nullable=True) # Hot, Warm, Cold
    ai_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    reminders = relationship("Reminder", back_populates="lead", cascade="all, delete-orphan")
    emails = relationship("GeneratedEmail", back_populates="lead", cascade="all, delete-orphan")

class Reminder(Base):
    __tablename__ = "reminders"

    id = Column(Integer, primary_key=True, index=True)
    lead_id = Column(Integer, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    reminder_date = Column(DateTime, nullable=False)
    note = Column(Text, nullable=True)
    is_completed = Column(Boolean, default=False)

    # Relationships
    lead = relationship("Lead", back_populates="reminders")

class GeneratedEmail(Base):
    __tablename__ = "generated_emails"

    id = Column(Integer, primary_key=True, index=True)
    lead_id = Column(Integer, ForeignKey("leads.id", ondelete="CASCADE"), nullable=False)
    email_subject = Column(String(255), nullable=False)
    email_body = Column(Text, nullable=False)
    generated_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    lead = relationship("Lead", back_populates="emails")

class DiscoveryJob(Base):
    __tablename__ = "discovery_jobs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    industry = Column(String(100), nullable=True)
    location = Column(String(100), nullable=True)
    job_title = Column(String(100), nullable=True)
    company_size = Column(String(100), nullable=True)
    keywords = Column(String(255), nullable=True)
    seed_urls = Column(Text, nullable=True)
    max_results = Column(Integer, default=25)
    status = Column(String(30), default="queued") # queued, running, completed, failed
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)

    user = relationship("User", back_populates="discovery_jobs")
    results = relationship("DiscoveredLead", back_populates="job", cascade="all, delete-orphan")

class DiscoveredLead(Base):
    __tablename__ = "discovered_leads"

    id = Column(Integer, primary_key=True, index=True)
    job_id = Column(Integer, ForeignKey("discovery_jobs.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(100), nullable=True)
    email = Column(String(100), nullable=True)
    phone = Column(String(40), nullable=True)
    company = Column(String(100), nullable=True)
    job_title = Column(String(100), nullable=True)
    industry = Column(String(100), nullable=True)
    company_location = Column(String(255), nullable=True)
    description = Column(Text, nullable=True)
    recent_activity = Column(Text, nullable=True)
    mutual_interests = Column(Text, nullable=True)
    website = Column(String(255), nullable=True)
    linkedin_url = Column(String(255), nullable=True)
    source_url = Column(String(500), nullable=False)
    source_type = Column(String(50), default="website")
    discovered_from = Column(String(500), nullable=True)
    evidence = Column(Text, nullable=True)
    industry_match = Column(Text, nullable=True)
    ai_score = Column(Integer, nullable=True)
    priority = Column(String(20), nullable=True)
    ai_reason = Column(Text, nullable=True)
    ideal_customer_fit = Column(Text, nullable=True)
    contact_quality = Column(String(20), nullable=True)
    recommended_action = Column(Text, nullable=True)
    connection_request_message = Column(Text, nullable=True)
    first_outreach_message = Column(Text, nullable=True)
    follow_up_message = Column(Text, nullable=True)
    confidence = Column(Integer, default=50)
    imported_lead_id = Column(Integer, ForeignKey("leads.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    job = relationship("DiscoveryJob", back_populates="results")
    imported_lead = relationship("Lead")
