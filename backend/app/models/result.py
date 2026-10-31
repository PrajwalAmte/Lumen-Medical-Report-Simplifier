from sqlalchemy import JSON, Boolean, Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB

from app.db.base import Base, utcnow


class Result(Base):
    __tablename__ = "results"

    id = Column(Integer, primary_key=True)
    job_id = Column(
        String,
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,  # exactly one result per job
    )
    # Native JSONB on PostgreSQL, generic JSON on SQLite (tests / local runs).
    result_json = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    confidence = Column(Float, default=0.0)
    processing_time = Column(Integer)
    llm_provider = Column(String)
    model = Column(String)
    cached = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
