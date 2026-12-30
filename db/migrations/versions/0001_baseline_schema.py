"""Baseline schema (core, auth, sections).

Revision ID: 0001_baseline
Revises:
"""
from __future__ import annotations

from pathlib import Path

from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None

DB_DIR = Path(__file__).resolve().parents[2]


def upgrade() -> None:
    for fname in ("schema.sql", "schema_auth.sql", "schema_sections.sql"):
        op.execute((DB_DIR / fname).read_text(encoding="utf-8"))


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS core CASCADE;")
