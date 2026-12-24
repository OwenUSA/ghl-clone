"""WhatsApp groups an admin chose to save, and their messages

Revision ID: a7c2e4f81b36
Revises: f4b7d0e92a16
Create Date: 2026-12-23

Two new tables. No DROP, no UPDATE of existing data.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'a7c2e4f81b36'
down_revision: str | Sequence[str] | None = 'f4b7d0e92a16'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _flag(name: str, default) -> sa.Column:
    return sa.Column(name, sa.Boolean(), nullable=False, server_default=default)


def upgrade() -> None:
    op.create_table(
        'whatsapp_groups',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('wa_id', sa.String(120), nullable=False, unique=True),
        sa.Column('name', sa.String(300), nullable=False),
        sa.Column('kind', sa.String(12), nullable=False),
        _flag('active', sa.true()),
        _flag('private', sa.false()),
        sa.Column('job_uid', sa.String(64)),
        sa.Column('created_by_id', sa.Integer()),
        sa.Column('last_synced_at', sa.DateTime(timezone=True)),
        _now('created_at'),
    )
    op.create_table(
        'whatsapp_messages',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('group_id', sa.Integer(), sa.ForeignKey('whatsapp_groups.id'), nullable=False),
        sa.Column('wa_id', sa.String(200), nullable=False),
        sa.Column('sender_id', sa.String(120)),
        sa.Column('sender_name', sa.String(200)),
        sa.Column('sender_phone', sa.String(20)),
        _flag('from_me', sa.false()),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('body', sa.Text()),
        sa.Column('sent_at', sa.DateTime(timezone=True), nullable=False),
        _flag('edited', sa.false()),
        _flag('deleted', sa.false()),
        sa.Column('quoted_wa_id', sa.String(200)),
        sa.Column('job_uid', sa.String(64)),
        sa.Column('job_how', sa.String(12)),
        sa.Column('suggested_job_uid', sa.String(64)),
        sa.Column('media_state', sa.String(10)),
        sa.Column('media_detail', sa.String(200)),
        sa.Column('media_type', sa.String(80)),
        sa.Column('media_name', sa.String(200)),
        sa.Column('media_size', sa.Integer()),
        sa.Column('media_sha', sa.String(64)),
        _now('created_at'),
        sa.UniqueConstraint('group_id', 'wa_id', name='uq_whatsapp_messages_group_wa'),
    )
    op.create_index('ix_whatsapp_messages_group_sent', 'whatsapp_messages', ['group_id', 'sent_at'])
    op.create_index('ix_whatsapp_messages_sent_at', 'whatsapp_messages', ['sent_at'])
    op.create_index('ix_whatsapp_messages_job_uid', 'whatsapp_messages', ['job_uid'])


def downgrade() -> None:
    op.drop_table('whatsapp_messages')
    op.drop_table('whatsapp_groups')
