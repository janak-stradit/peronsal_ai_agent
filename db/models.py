"""SQLAlchemy metadata for core tables (used by Alembic autogenerate)."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, Date, DateTime, Integer, Numeric, Text, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class CoreUser(Base):
    __tablename__ = "users"
    __table_args__ = {"schema": "core"}

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    full_name = Column(Text, nullable=False)
    email = Column(Text, nullable=False, unique=True)
    timezone = Column(Text, nullable=False, server_default="UTC")
    password_hash = Column(Text)
    role = Column(Text, nullable=False, server_default="user")
    status = Column(Text, nullable=False, server_default="active")
    email_verified_at = Column(DateTime(timezone=True))
    last_login_at = Column(DateTime(timezone=True))
    advisory_profile = Column(Text)
    allowed_use_cases = Column(ARRAY(Text))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class CoreUseCase(Base):
    __tablename__ = "use_cases"
    __table_args__ = {"schema": "core"}

    key = Column(Text, primary_key=True)
    name = Column(Text, nullable=False)
    description = Column(Text, nullable=False)
    sort_order = Column(Integer, nullable=False, server_default="0")


class CoreSection(Base):
    __tablename__ = "sections"
    __table_args__ = {"schema": "core"}

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    user_id = Column(UUID(as_uuid=True), nullable=False)
    use_case = Column(Text, nullable=False)
    title = Column(Text, nullable=False)
    settings = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    schedule_time = Column(Text, nullable=False)
    schedule_days = Column(ARRAY(Integer), nullable=False)
    channel = Column(Text, nullable=False, server_default="app")
    active = Column(Boolean, nullable=False, server_default=text("true"))
    next_run_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class CoreSectionRun(Base):
    __tablename__ = "section_runs"
    __table_args__ = {"schema": "core"}

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    section_id = Column(UUID(as_uuid=True), nullable=False)
    user_id = Column(UUID(as_uuid=True), nullable=False)
    trigger = Column(Text, nullable=False)
    status = Column(Text, nullable=False)
    provider = Column(Text)
    from_cache = Column(Boolean, nullable=False, server_default=text("false"))
    items_count = Column(Integer, nullable=False, server_default="0")
    summary_md = Column(Text)
    data = Column(JSONB)
    llm_model = Column(Text)
    tokens_in = Column(Integer, nullable=False, server_default="0")
    tokens_out = Column(Integer, nullable=False, server_default="0")
    cost_usd = Column(Numeric(12, 6), nullable=False, server_default="0")
    warnings = Column(ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"))
    error = Column(Text)
    delivered_via = Column(Text)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finished_at = Column(DateTime(timezone=True))


class CoreBudget(Base):
    __tablename__ = "budgets"
    __table_args__ = {"schema": "core"}

    agent = Column(Text, primary_key=True)
    monthly_cap_usd = Column(Numeric(12, 2), nullable=False)


class CoreCostLedger(Base):
    __tablename__ = "cost_ledger"
    __table_args__ = {"schema": "core"}

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    run_id = Column(UUID(as_uuid=True))
    agent = Column(Text, nullable=False)
    model = Column(Text, nullable=False)
    input_tokens = Column(Integer, nullable=False, server_default="0")
    output_tokens = Column(Integer, nullable=False, server_default="0")
    cache_read_tokens = Column(Integer, nullable=False, server_default="0")
    cache_write_tokens = Column(Integer, nullable=False, server_default="0")
    web_searches = Column(Integer, nullable=False, server_default="0")
    cost_usd = Column(Numeric(12, 6), nullable=False, server_default="0")
    occurred_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
