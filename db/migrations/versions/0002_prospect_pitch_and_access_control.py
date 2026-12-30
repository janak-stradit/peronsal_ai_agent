"""Add advisory_profile, allowed_use_cases, prospect_brief, and thirty_sec_pitch.

Revision ID: 0002_prospect_pitch
Revises: 0001_baseline
"""
from __future__ import annotations

from alembic import op

revision = "0002_prospect_pitch"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE core.users ADD COLUMN IF NOT EXISTS advisory_profile text;")
    op.execute("ALTER TABLE core.users ADD COLUMN IF NOT EXISTS allowed_use_cases text[];")
    op.execute("""
        INSERT INTO core.use_cases (key, name, description, sort_order) VALUES
          ('prospect_brief', 'Prospect intel brief',
           'One-page brief in under 90 seconds: strategy priorities, recent news, pain points, offer and first-line hook.', 15),
          ('thirty_sec_pitch', 'Say it in 30 seconds',
           'Turns any deck, email or idea into an elevator pitch of 30 seconds or less.', 18)
        ON CONFLICT (key) DO NOTHING;
    """)


def downgrade() -> None:
    op.execute("DELETE FROM core.use_cases WHERE key IN ('prospect_brief', 'thirty_sec_pitch');")
    op.execute("ALTER TABLE core.users DROP COLUMN IF EXISTS allowed_use_cases;")
    op.execute("ALTER TABLE core.users DROP COLUMN IF EXISTS advisory_profile;")
