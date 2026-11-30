"""Terminal recordings, scheduled monitors, alert dedup and mutes, device posture, change workflow, KB links.

Revision ID: c6e8a0b2d4f6
Revises: b4d6f8a1c3e5
Create Date: 2026-11-30
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c6e8a0b2d4f6'
down_revision: Union[str, None] = 'b4d6f8a1c3e5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _cols(table: str) -> set[str]:
    return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())

    have = _cols('remote_sessions')
    with op.batch_alter_table('remote_sessions') as batch:
        for name, kind, default in (('transcript', sa.Text(), sa.text("''")), ('transcript_sha256', sa.String(64), sa.text("''")),
                                    ('bytes_in', sa.Integer(), sa.text('0')), ('bytes_out', sa.Integer(), sa.text('0'))):
            if name not in have:
                batch.add_column(sa.Column(name, kind, nullable=False, server_default=default))

    have = _cols('alerts')
    with op.batch_alter_table('alerts') as batch:
        if 'fingerprint' not in have:
            batch.add_column(sa.Column('fingerprint', sa.String(64), nullable=False, server_default=sa.text("''")))
            batch.create_index('ix_alerts_fingerprint', ['fingerprint'])
        if 'occurrences' not in have:
            batch.add_column(sa.Column('occurrences', sa.Integer(), nullable=False, server_default=sa.text('1')))
        if 'last_seen_at' not in have:
            batch.add_column(sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True))

    have = _cols('change_requests')
    with op.batch_alter_table('change_requests') as batch:
        for name, col in (
            ('rollback_plan', sa.Column('rollback_plan', sa.Text(), nullable=False, server_default=sa.text("''"))),
            ('ticket_id', sa.Column('ticket_id', sa.Integer(), sa.ForeignKey('tickets.id', name='fk_change_requests_ticket_id'), nullable=True)),
            ('device_ids', sa.Column('device_ids', sa.Text(), nullable=False, server_default=sa.text("'[]'"))),
            ('window_start', sa.Column('window_start', sa.DateTime(timezone=True), nullable=True)),
            ('window_end', sa.Column('window_end', sa.DateTime(timezone=True), nullable=True)),
            ('approver_id', sa.Column('approver_id', sa.Integer(), sa.ForeignKey('users.id', name='fk_change_requests_approver_id'), nullable=True)),
            ('approved_at', sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True)),
            ('implemented_at', sa.Column('implemented_at', sa.DateTime(timezone=True), nullable=True)),
            ('outcome_notes', sa.Column('outcome_notes', sa.Text(), nullable=False, server_default=sa.text("''"))),
        ):
            if name not in have:
                batch.add_column(col)
        if 'ticket_id' not in have:
            batch.create_index('ix_change_requests_ticket_id', ['ticket_id'])

    if 'monitor_definitions' not in existing:
        op.create_table('monitor_definitions',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('org_id', sa.Integer(), sa.ForeignKey('orgs.id'), nullable=False),
            sa.Column('device_id', sa.Integer(), sa.ForeignKey('devices.id'), nullable=True),
            sa.Column('name', sa.String(120), nullable=False),
            sa.Column('kind', sa.String(10), nullable=False),
            sa.Column('host', sa.String(255), nullable=False),
            sa.Column('port', sa.Integer(), nullable=False),
            sa.Column('url', sa.String(500), nullable=False),
            sa.Column('expect_status', sa.Integer(), nullable=False),
            sa.Column('snmp_oid', sa.String(200), nullable=False),
            sa.Column('snmp_community', sa.String(100), nullable=False),
            sa.Column('interval_s', sa.Integer(), nullable=False),
            sa.Column('threshold_ms', sa.Float(), nullable=False),
            sa.Column('failures_to_alert', sa.Integer(), nullable=False),
            sa.Column('enabled', sa.Boolean(), nullable=False),
            sa.Column('last_status', sa.String(20), nullable=False),
            sa.Column('last_detail', sa.String(300), nullable=False),
            sa.Column('last_value', sa.String(300), nullable=False),
            sa.Column('last_latency_ms', sa.Float(), nullable=False),
            sa.Column('last_run_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('consecutive_failures', sa.Integer(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
        op.create_index('ix_monitor_definitions_org_id', 'monitor_definitions', ['org_id'])
        op.create_index('ix_monitor_definitions_device_id', 'monitor_definitions', ['device_id'])

    if 'alert_mutes' not in existing:
        op.create_table('alert_mutes',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('org_id', sa.Integer(), sa.ForeignKey('orgs.id'), nullable=False),
            sa.Column('device_id', sa.Integer(), sa.ForeignKey('devices.id'), nullable=True),
            sa.Column('kind', sa.String(50), nullable=False),
            sa.Column('reason', sa.String(300), nullable=False),
            sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('suppressed', sa.Integer(), nullable=False),
            sa.Column('created_by', sa.String(255), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
        op.create_index('ix_alert_mutes_org_id', 'alert_mutes', ['org_id'])
        op.create_index('ix_alert_mutes_device_id', 'alert_mutes', ['device_id'])

    if 'device_posture' not in existing:
        op.create_table('device_posture',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('org_id', sa.Integer(), sa.ForeignKey('orgs.id'), nullable=False),
            sa.Column('device_id', sa.Integer(), sa.ForeignKey('devices.id'), nullable=False),
            sa.Column('facts', sa.Text(), nullable=False),
            sa.Column('results', sa.Text(), nullable=False),
            sa.Column('score', sa.Integer(), nullable=False),
            sa.Column('compliant', sa.Boolean(), nullable=False),
            sa.Column('evaluated_at', sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint('device_id', name='uq_device_posture_device'))
        op.create_index('ix_device_posture_org_id', 'device_posture', ['org_id'])
        op.create_index('ix_device_posture_device_id', 'device_posture', ['device_id'])

    if 'ticket_article_links' not in existing:
        op.create_table('ticket_article_links',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('org_id', sa.Integer(), sa.ForeignKey('orgs.id'), nullable=False),
            sa.Column('ticket_id', sa.Integer(), sa.ForeignKey('tickets.id'), nullable=False),
            sa.Column('article_id', sa.Integer(), sa.ForeignKey('articles.id'), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint('ticket_id', 'article_id', name='uq_ticket_article'))
        op.create_index('ix_ticket_article_links_org_id', 'ticket_article_links', ['org_id'])
        op.create_index('ix_ticket_article_links_ticket_id', 'ticket_article_links', ['ticket_id'])
        op.create_index('ix_ticket_article_links_article_id', 'ticket_article_links', ['article_id'])


def downgrade() -> None:
    for table in ('ticket_article_links', 'device_posture', 'alert_mutes', 'monitor_definitions'):
        op.drop_table(table)
    with op.batch_alter_table('change_requests') as batch:
        batch.drop_index('ix_change_requests_ticket_id')
        for name in ('outcome_notes', 'implemented_at', 'approved_at', 'approver_id', 'window_end', 'window_start',
                     'device_ids', 'ticket_id', 'rollback_plan'):
            batch.drop_column(name)
    with op.batch_alter_table('alerts') as batch:
        batch.drop_index('ix_alerts_fingerprint')
        for name in ('last_seen_at', 'occurrences', 'fingerprint'):
            batch.drop_column(name)
    with op.batch_alter_table('remote_sessions') as batch:
        for name in ('bytes_out', 'bytes_in', 'transcript_sha256', 'transcript'):
            batch.drop_column(name)
