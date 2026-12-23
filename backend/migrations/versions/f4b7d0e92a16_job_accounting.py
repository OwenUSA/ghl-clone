"""Job accounting: what each Zuper job's lines and technician pay should be, with the proof

Revision ID: f4b7d0e92a16
Revises: e3a9c51d7f42
Create Date: 2026-12-23

Three new tables. No DROP, no UPDATE of existing data.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'f4b7d0e92a16'
down_revision: str | Sequence[str] | None = 'e3a9c51d7f42'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

J = sa.JSON().with_variant(postgresql.JSONB(), 'postgresql')


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def upgrade() -> None:
    op.create_table(
        'job_accounts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('job_uid', sa.String(64), nullable=False),
        sa.Column('job_number', sa.String(40)),
        sa.Column('customer_name', sa.String(200)),
        sa.Column('board', sa.String(120)),
        sa.Column('stage', sa.String(120)),
        sa.Column('state', sa.String(12), nullable=False, server_default='waiting'),
        *(sa.Column(n, J) for n in ('facts', 'person_facts', 'proof_questions')),
        sa.Column('summary', sa.Text()),
        sa.Column('evidence', sa.Text()),
        *(sa.Column(n, J) for n in ('pages_read', 'zuper', 'expected', 'differences', 'questions')),
        sa.Column('fingerprint', sa.String(64)),
        sa.Column('error', sa.Text()),
        *(sa.Column(n, sa.DateTime(timezone=True))
          for n in ('asked_at', 'read_at', 'checked_at', 'approved_at')),
        sa.Column('approved_by_id', sa.Integer()),
        sa.Column('approved_hash', sa.String(64)),
        _now('created_at'),
    )
    op.create_index('ix_job_accounts_job_uid', 'job_accounts', ['job_uid'], unique=True)
    op.create_index('ix_job_accounts_job_number', 'job_accounts', ['job_number'])
    op.create_index('ix_job_accounts_state', 'job_accounts', ['state'])
    op.create_table(
        'job_account_inputs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('job_number', sa.String(40), nullable=False),
        sa.Column('source', sa.String(12), nullable=False, server_default='note'),
        sa.Column('text', sa.Text()),
        sa.Column('file_name', sa.String(200)),
        sa.Column('content_type', sa.String(40)),
        sa.Column('sha256', sa.String(64)),
        sa.Column('created_by_id', sa.Integer()),
        _now('created_at'),
        sa.Column('removed', sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index('ix_job_account_inputs_job_number', 'job_account_inputs', ['job_number'])
    op.create_table(
        'job_account_events',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('account_id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('user_id', sa.Integer()),
        sa.Column('detail', J),
        _now('created_at'),
    )
    op.create_index('ix_job_account_events_account_id', 'job_account_events', ['account_id'])


def downgrade() -> None:
    op.drop_table('job_account_events')
    op.drop_table('job_account_inputs')
    op.drop_table('job_accounts')
