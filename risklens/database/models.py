from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Project(Base):
    __tablename__ = 'projects'
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    repository: Mapped[str] = mapped_column(Text, nullable=False)
    repository_key: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)


class Analysis(Base):
    __tablename__ = 'analyses'
    __table_args__ = (
        CheckConstraint('score IS NULL OR score BETWEEN 0 AND 100', name='ck_risk_score'),
        Index('ix_analyses_project_date', 'project_id', 'created_at', 'id'),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey('projects.id', ondelete='CASCADE'), nullable=False)
    project_name: Mapped[str] = mapped_column(String(120), nullable=False)
    repository: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    base_ref: Mapped[str] = mapped_column(String(120), nullable=False)
    head_ref: Mapped[str] = mapped_column(String(120), nullable=False)
    base_commit: Mapped[str] = mapped_column(String(64), nullable=False)
    head_commit: Mapped[str] = mapped_column(String(64), nullable=False)
    app_version: Mapped[str] = mapped_column(String(30), nullable=False)
    report_schema: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    report: Mapped[dict] = mapped_column(JSON, nullable=False)
