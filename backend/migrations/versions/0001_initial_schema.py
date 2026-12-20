"""Initial schema: identity, queues and intents, tickets, knowledge base with pgvector chunks, ML evidence,
notifications, audit log, outbox, idempotency and report jobs.

Revision ID: 0001
Revises:
Create Date: 2026-12-21 03:26:31.210959
"""

from collections.abc import Sequence

import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0001'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    op.create_table('bias_analysis',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('run_id', sa.String(length=64), nullable=False),
    sa.Column('model_name', sa.String(length=32), nullable=False),
    sa.Column('slice', sa.String(length=40), nullable=False),
    sa.Column('group_name', sa.String(length=80), nullable=False),
    sa.Column('metric', sa.String(length=40), nullable=False),
    sa.Column('sample_count', sa.Integer(), nullable=False),
    sa.Column('estimate', sa.Float(), nullable=False),
    sa.Column('ci_low', sa.Float(), nullable=True),
    sa.Column('ci_high', sa.Float(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_bias_analysis'))
    )
    op.create_index('ix_bias_analysis_run', 'bias_analysis', ['run_id'], unique=False)
    op.create_table('failed_jobs',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('task_name', sa.String(length=64), nullable=False),
    sa.Column('task_id', sa.String(length=64), nullable=True),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('error', sa.String(length=2000), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('replayed_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_failed_jobs'))
    )
    op.create_table('model_registry',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('task', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=64), nullable=False),
    sa.Column('version', sa.String(length=80), nullable=False),
    sa.Column('artifact_uri', sa.String(length=300), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('data_hash', sa.String(length=64), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_model_registry')),
    sa.UniqueConstraint('version', name=op.f('uq_model_registry_version'))
    )
    op.create_table('outbox',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('event_type', sa.String(length=40), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('dedup_key', sa.String(length=120), nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_error', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_outbox')),
    sa.UniqueConstraint('dedup_key', name=op.f('uq_outbox_dedup_key'))
    )
    op.create_index('ix_outbox_unpublished', 'outbox', ['id'], unique=False, postgresql_where=sa.text('published_at IS NULL'))
    op.create_table('permissions',
    sa.Column('id', sa.SmallInteger(), nullable=False),
    sa.Column('code', sa.String(length=64), nullable=False),
    sa.Column('description', sa.String(length=200), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_permissions')),
    sa.UniqueConstraint('code', name=op.f('uq_permissions_code'))
    )
    op.create_table('queues',
    sa.Column('id', sa.SmallInteger(), nullable=False),
    sa.Column('code', sa.String(length=24), nullable=False),
    sa.Column('name', sa.String(length=80), nullable=False),
    sa.Column('first_response_minutes', sa.Integer(), nullable=False),
    sa.Column('resolution_hours', sa.Integer(), nullable=False),
    sa.Column('customer_selectable', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.CheckConstraint('first_response_minutes > 0 AND resolution_hours > 0', name=op.f('ck_queues_sla_positive')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_queues')),
    sa.UniqueConstraint('code', name=op.f('uq_queues_code'))
    )
    op.create_table('roles',
    sa.Column('id', sa.SmallInteger(), nullable=False),
    sa.Column('name', sa.String(length=32), nullable=False),
    sa.Column('description', sa.String(length=200), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_roles')),
    sa.UniqueConstraint('name', name=op.f('uq_roles_name'))
    )
    op.create_table('users',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('is_synthetic', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users'))
    )
    op.create_index('uq_users_email_lower', 'users', [sa.text('lower(email)')], unique=True)
    op.create_table('agents',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('display_name', sa.String(length=120), nullable=False),
    sa.Column('active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('capacity', sa.Integer(), server_default='8', nullable=False),
    sa.Column('queue_id', sa.SmallInteger(), nullable=False),
    sa.Column('is_synthetic', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('capacity BETWEEN 1 AND 100', name=op.f('ck_agents_capacity_range')),
    sa.ForeignKeyConstraint(['queue_id'], ['queues.id'], name=op.f('fk_agents_queue_id_queues'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_agents_user_id_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_agents')),
    sa.UniqueConstraint('user_id', name=op.f('uq_agents_user_id'))
    )
    op.create_index(op.f('ix_agents_queue_id'), 'agents', ['queue_id'], unique=False)
    op.create_table('audit_logs',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('actor_id', sa.BigInteger(), nullable=True),
    sa.Column('action', sa.String(length=64), nullable=False),
    sa.Column('entity_type', sa.String(length=40), nullable=False),
    sa.Column('entity_id', sa.String(length=64), nullable=False),
    sa.Column('request_id', sa.String(length=64), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('length(action) > 0', name=op.f('ck_audit_logs_action_present')),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], name=op.f('fk_audit_logs_actor_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_logs'))
    )
    op.create_index('ix_audit_created', 'audit_logs', [sa.text('created_at DESC')], unique=False)
    op.create_index('ix_audit_entity', 'audit_logs', ['entity_type', 'entity_id'], unique=False)
    op.create_index(op.f('ix_audit_logs_actor_id'), 'audit_logs', ['actor_id'], unique=False)
    op.create_table('customers',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('display_name', sa.String(length=120), nullable=False),
    sa.Column('is_synthetic', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_customers_user_id_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_customers')),
    sa.UniqueConstraint('user_id', name=op.f('uq_customers_user_id'))
    )
    op.create_table('idempotency_keys',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('actor_id', sa.BigInteger(), nullable=False),
    sa.Column('key', sa.String(length=100), nullable=False),
    sa.Column('request_hash', sa.String(length=64), nullable=False),
    sa.Column('response_ref', sa.String(length=64), nullable=False),
    sa.Column('status_code', sa.SmallInteger(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], name=op.f('fk_idempotency_keys_actor_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_idempotency_keys')),
    sa.UniqueConstraint('actor_id', 'key', name=op.f('uq_idempotency_keys_actor_id_key'))
    )
    op.create_table('intents',
    sa.Column('id', sa.SmallInteger(), nullable=False),
    sa.Column('name', sa.String(length=64), nullable=False),
    sa.Column('queue_id', sa.SmallInteger(), nullable=False),
    sa.Column('has_articles', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.ForeignKeyConstraint(['queue_id'], ['queues.id'], name=op.f('fk_intents_queue_id_queues'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_intents')),
    sa.UniqueConstraint('name', name=op.f('uq_intents_name'))
    )
    op.create_table('model_metrics',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('model_id', sa.BigInteger(), nullable=False),
    sa.Column('metric', sa.String(length=48), nullable=False),
    sa.Column('value', sa.Float(), nullable=False),
    sa.Column('ci_low', sa.Float(), nullable=True),
    sa.Column('ci_high', sa.Float(), nullable=True),
    sa.Column('split', sa.String(length=24), nullable=False),
    sa.Column('sample_count', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['model_id'], ['model_registry.id'], name=op.f('fk_model_metrics_model_id_model_registry'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_model_metrics')),
    sa.UniqueConstraint('model_id', 'metric', 'split', name=op.f('uq_model_metrics_model_id_metric_split'))
    )
    op.create_table('notification_preferences',
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('live_updates', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('notify_assignments', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('notify_replies', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('notify_escalations', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_notification_preferences_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('pk_notification_preferences'))
    )
    op.create_table('notifications',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('recipient_id', sa.BigInteger(), nullable=False),
    sa.Column('event_type', sa.String(length=40), nullable=False),
    sa.Column('entity_type', sa.String(length=24), nullable=False),
    sa.Column('entity_id', sa.String(length=40), nullable=False),
    sa.Column('title', sa.String(length=160), nullable=False),
    sa.Column('body', sa.String(length=500), nullable=False),
    sa.Column('dedup_key', sa.String(length=120), nullable=False),
    sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['recipient_id'], ['users.id'], name=op.f('fk_notifications_recipient_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_notifications')),
    sa.UniqueConstraint('recipient_id', 'dedup_key', name=op.f('uq_notifications_recipient_id_dedup_key'))
    )
    op.create_index('ix_notifications_unread', 'notifications', ['recipient_id', 'created_at'], unique=False, postgresql_where=sa.text('read_at IS NULL'))
    op.create_table('refresh_tokens',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('family_id', sa.String(length=32), nullable=False),
    sa.Column('csrf_hash', sa.String(length=64), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('replaced_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_refresh_tokens_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_refresh_tokens')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_refresh_tokens_token_hash'))
    )
    op.create_index(op.f('ix_refresh_tokens_family_id'), 'refresh_tokens', ['family_id'], unique=False)
    op.create_index(op.f('ix_refresh_tokens_user_id'), 'refresh_tokens', ['user_id'], unique=False)
    op.create_table('report_jobs',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('requested_by', sa.BigInteger(), nullable=False),
    sa.Column('report_type', sa.String(length=20), nullable=False),
    sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='QUEUED', nullable=False),
    sa.Column('file_path', sa.String(length=200), nullable=True),
    sa.Column('row_count', sa.Integer(), nullable=True),
    sa.Column('error', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("report_type IN ('tickets','sla','recommendations')", name=op.f('ck_report_jobs_report_type_valid')),
    sa.CheckConstraint("status IN ('QUEUED','RUNNING','DONE','FAILED','EXPIRED')", name=op.f('ck_report_jobs_status_valid')),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_report_jobs_requested_by_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_report_jobs'))
    )
    op.create_index(op.f('ix_report_jobs_requested_by'), 'report_jobs', ['requested_by'], unique=False)
    op.create_table('role_permissions',
    sa.Column('role_id', sa.SmallInteger(), nullable=False),
    sa.Column('permission_id', sa.SmallInteger(), nullable=False),
    sa.ForeignKeyConstraint(['permission_id'], ['permissions.id'], name=op.f('fk_role_permissions_permission_id_permissions'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['role_id'], ['roles.id'], name=op.f('fk_role_permissions_role_id_roles'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('role_id', 'permission_id', name=op.f('pk_role_permissions'))
    )
    op.create_table('user_roles',
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('role_id', sa.SmallInteger(), nullable=False),
    sa.ForeignKeyConstraint(['role_id'], ['roles.id'], name=op.f('fk_user_roles_role_id_roles'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_user_roles_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'role_id', name=op.f('pk_user_roles'))
    )
    op.create_table('agent_skills',
    sa.Column('agent_id', sa.BigInteger(), nullable=False),
    sa.Column('intent_id', sa.SmallInteger(), nullable=False),
    sa.Column('skill_level', sa.SmallInteger(), nullable=False),
    sa.CheckConstraint('skill_level BETWEEN 1 AND 5', name=op.f('ck_agent_skills_skill_level_range')),
    sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], name=op.f('fk_agent_skills_agent_id_agents'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['intent_id'], ['intents.id'], name=op.f('fk_agent_skills_intent_id_intents'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('agent_id', 'intent_id', name=op.f('pk_agent_skills'))
    )
    op.create_table('knowledge_articles',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('article_key', sa.String(length=24), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('visibility', sa.String(length=12), nullable=False),
    sa.Column('restricted_queue_id', sa.SmallInteger(), nullable=True),
    sa.Column('status', sa.String(length=12), server_default='DRAFT', nullable=False),
    sa.Column('author_id', sa.BigInteger(), nullable=False),
    sa.Column('intent_id', sa.SmallInteger(), nullable=True),
    sa.Column('version', sa.Integer(), server_default='0', nullable=False),
    sa.Column('latest_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('indexed_version', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(visibility = 'RESTRICTED') = (restricted_queue_id IS NOT NULL)", name=op.f('ck_knowledge_articles_restricted_has_queue')),
    sa.CheckConstraint("status IN ('DRAFT','IN_REVIEW','PUBLISHED','RETIRED')", name=op.f('ck_knowledge_articles_status_valid')),
    sa.CheckConstraint("visibility IN ('PUBLIC','INTERNAL','RESTRICTED')", name=op.f('ck_knowledge_articles_visibility_valid')),
    sa.CheckConstraint('version >= 0 AND latest_version >= version', name=op.f('ck_knowledge_articles_versions_ordered')),
    sa.ForeignKeyConstraint(['author_id'], ['users.id'], name=op.f('fk_knowledge_articles_author_id_users'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['intent_id'], ['intents.id'], name=op.f('fk_knowledge_articles_intent_id_intents'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['restricted_queue_id'], ['queues.id'], name=op.f('fk_knowledge_articles_restricted_queue_id_queues'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_knowledge_articles')),
    sa.UniqueConstraint('article_key', name=op.f('uq_knowledge_articles_article_key'))
    )
    op.create_table('article_chunks',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('article_id', sa.BigInteger(), nullable=False),
    sa.Column('article_version', sa.Integer(), nullable=False),
    sa.Column('chunk_no', sa.Integer(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=False),
    sa.Column('embedding_model', sa.String(length=80), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['article_id'], ['knowledge_articles.id'], name=op.f('fk_article_chunks_article_id_knowledge_articles'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_article_chunks')),
    sa.UniqueConstraint('article_id', 'article_version', 'chunk_no', 'embedding_model', name=op.f('uq_article_chunks_article_id_article_version_chunk_no_embedding_model'))
    )
    op.create_index('chunks_cos_idx', 'article_chunks', ['embedding'], unique=False, postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'})
    op.create_table('article_versions',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('article_id', sa.BigInteger(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=12), server_default='DRAFT', nullable=False),
    sa.Column('index_status', sa.String(length=12), server_default='NOT_INDEXED', nullable=False),
    sa.Column('index_error', sa.String(length=500), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=False),
    sa.Column('reviewed_by', sa.BigInteger(), nullable=True),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("index_status IN ('NOT_INDEXED','QUEUED','INDEXING','INDEXED','FAILED')", name=op.f('ck_article_versions_index_status_valid')),
    sa.CheckConstraint("status IN ('DRAFT','IN_REVIEW','PUBLISHED','SUPERSEDED','REJECTED','RETIRED')", name=op.f('ck_article_versions_status_valid')),
    sa.CheckConstraint('length(body) BETWEEN 1 AND 20000', name=op.f('ck_article_versions_body_length')),
    sa.ForeignKeyConstraint(['article_id'], ['knowledge_articles.id'], name=op.f('fk_article_versions_article_id_knowledge_articles'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_article_versions_created_by_users'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['reviewed_by'], ['users.id'], name=op.f('fk_article_versions_reviewed_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_article_versions')),
    sa.UniqueConstraint('article_id', 'version', name=op.f('uq_article_versions_article_id_version'))
    )
    op.create_table('tickets',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('customer_id', sa.BigInteger(), nullable=False),
    sa.Column('queue_id', sa.SmallInteger(), nullable=False),
    sa.Column('intent_id', sa.SmallInteger(), nullable=True),
    sa.Column('subject', sa.String(length=200), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='OPEN', nullable=False),
    sa.Column('priority', sa.String(length=10), server_default='MEDIUM', nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('content_revision', sa.Integer(), server_default='1', nullable=False),
    sa.Column('analysis_status', sa.String(length=16), server_default='PENDING', nullable=False),
    sa.Column('triage_reason', sa.String(length=200), nullable=True),
    sa.Column('first_response_due_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('resolution_due_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('first_response_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('resolution_summary', sa.Text(), nullable=True),
    sa.Column('resolution_article_id', sa.BigInteger(), nullable=True),
    sa.Column('resolution_article_version', sa.Integer(), nullable=True),
    sa.Column('duplicate_of_id', sa.BigInteger(), nullable=True),
    sa.Column('reopen_count', sa.SmallInteger(), server_default='0', nullable=False),
    sa.Column('is_synthetic', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("analysis_status IN ('PENDING', 'COMPLETED', 'NEEDS_TRIAGE', 'FAILED', 'SKIPPED')", name=op.f('ck_tickets_analysis_status_valid')),
    sa.CheckConstraint("priority IN ('LOW', 'MEDIUM', 'HIGH', 'URGENT')", name=op.f('ck_tickets_priority_valid')),
    sa.CheckConstraint("status IN ('OPEN', 'ASSIGNED', 'IN_PROGRESS', 'WAITING_CUSTOMER', 'RESOLVED', 'CLOSED', 'ESCALATED')", name=op.f('ck_tickets_status_valid')),
    sa.CheckConstraint('duplicate_of_id IS NULL OR duplicate_of_id <> id', name=op.f('ck_tickets_not_duplicate_of_self')),
    sa.CheckConstraint('first_response_at IS NULL OR first_response_at >= created_at', name=op.f('ck_tickets_first_response_after_created')),
    sa.CheckConstraint('resolved_at IS NULL OR resolved_at >= created_at', name=op.f('ck_tickets_resolved_after_created')),
    sa.CheckConstraint('version > 0 AND content_revision > 0', name=op.f('ck_tickets_versions_positive')),
    sa.ForeignKeyConstraint(['customer_id'], ['customers.id'], name=op.f('fk_tickets_customer_id_customers'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['duplicate_of_id'], ['tickets.id'], name=op.f('fk_tickets_duplicate_of_id_tickets'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['intent_id'], ['intents.id'], name=op.f('fk_tickets_intent_id_intents'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['queue_id'], ['queues.id'], name=op.f('fk_tickets_queue_id_queues'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['resolution_article_id'], ['knowledge_articles.id'], name=op.f('fk_tickets_resolution_article_id_knowledge_articles'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tickets'))
    )
    op.create_index('ix_tickets_created_at', 'tickets', ['created_at'], unique=False)
    op.create_index('ix_tickets_customer_created', 'tickets', ['customer_id', sa.text('created_at DESC')], unique=False)
    op.create_index('ix_tickets_status_created', 'tickets', ['status', 'created_at'], unique=False)
    op.create_index('ticket_queue_status_idx', 'tickets', ['queue_id', 'status', sa.text('created_at DESC')], unique=False)
    op.create_table('classification_predictions',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_revision', sa.Integer(), nullable=False),
    sa.Column('model_id', sa.BigInteger(), nullable=False),
    sa.Column('predicted_intent_id', sa.SmallInteger(), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('top_k', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('sentiment', sa.String(length=10), nullable=True),
    sa.Column('sentiment_score', sa.Float(), nullable=True),
    sa.Column('routed', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("sentiment IS NULL OR sentiment IN ('negative','neutral')", name=op.f('ck_classification_predictions_sentiment_valid')),
    sa.CheckConstraint('confidence BETWEEN 0 AND 1', name=op.f('ck_classification_predictions_confidence_range')),
    sa.ForeignKeyConstraint(['model_id'], ['model_registry.id'], name=op.f('fk_classification_predictions_model_id_model_registry'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['predicted_intent_id'], ['intents.id'], name=op.f('fk_classification_predictions_predicted_intent_id_intents'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], name=op.f('fk_classification_predictions_ticket_id_tickets'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_classification_predictions')),
    sa.UniqueConstraint('ticket_id', 'ticket_revision', 'model_id', name=op.f('uq_classification_predictions_ticket_id_ticket_revision_model_id'))
    )
    op.create_index(op.f('ix_classification_predictions_ticket_id'), 'classification_predictions', ['ticket_id'], unique=False)
    op.create_table('customer_feedback',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_id', sa.BigInteger(), nullable=False),
    sa.Column('rating', sa.SmallInteger(), nullable=False),
    sa.Column('feedback', sa.String(length=2000), nullable=True),
    sa.Column('is_synthetic', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('rating BETWEEN 1 AND 5', name=op.f('ck_customer_feedback_rating_range')),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], name=op.f('fk_customer_feedback_ticket_id_tickets'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_customer_feedback')),
    sa.UniqueConstraint('ticket_id', name=op.f('uq_customer_feedback_ticket_id'))
    )
    op.create_table('duplicate_tickets',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_id', sa.BigInteger(), nullable=False),
    sa.Column('candidate_id', sa.BigInteger(), nullable=False),
    sa.Column('score', sa.Float(), nullable=False),
    sa.Column('model_id', sa.BigInteger(), nullable=True),
    sa.Column('decision', sa.String(length=10), server_default='pending', nullable=False),
    sa.Column('reviewed_by', sa.BigInteger(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("decision IN ('pending','confirmed','rejected')", name=op.f('ck_duplicate_tickets_decision_valid')),
    sa.CheckConstraint('ticket_id <> candidate_id', name=op.f('ck_duplicate_tickets_distinct_tickets')),
    sa.ForeignKeyConstraint(['candidate_id'], ['tickets.id'], name=op.f('fk_duplicate_tickets_candidate_id_tickets'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['model_id'], ['model_registry.id'], name=op.f('fk_duplicate_tickets_model_id_model_registry'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['reviewed_by'], ['users.id'], name=op.f('fk_duplicate_tickets_reviewed_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], name=op.f('fk_duplicate_tickets_ticket_id_tickets'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_duplicate_tickets')),
    sa.UniqueConstraint('ticket_id', 'candidate_id', name=op.f('uq_duplicate_tickets_ticket_id_candidate_id'))
    )
    op.create_index(op.f('ix_duplicate_tickets_ticket_id'), 'duplicate_tickets', ['ticket_id'], unique=False)
    op.create_table('semantic_matches',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_revision', sa.Integer(), nullable=False),
    sa.Column('chunk_id', sa.BigInteger(), nullable=False),
    sa.Column('article_id', sa.BigInteger(), nullable=False),
    sa.Column('article_version', sa.Integer(), nullable=False),
    sa.Column('model_id', sa.BigInteger(), nullable=False),
    sa.Column('rank', sa.SmallInteger(), nullable=False),
    sa.Column('score', sa.Float(), nullable=False),
    sa.Column('decision', sa.String(length=10), server_default='pending', nullable=False),
    sa.Column('decision_reason', sa.String(length=40), nullable=True),
    sa.Column('decision_note', sa.String(length=500), nullable=True),
    sa.Column('decided_by', sa.BigInteger(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("decision <> 'rejected' OR decision_reason IS NOT NULL", name=op.f('ck_semantic_matches_rejection_has_reason')),
    sa.CheckConstraint("decision IN ('pending','accepted','rejected')", name=op.f('ck_semantic_matches_decision_valid')),
    sa.CheckConstraint('rank BETWEEN 1 AND 10', name=op.f('ck_semantic_matches_rank_range')),
    sa.ForeignKeyConstraint(['article_id'], ['knowledge_articles.id'], name=op.f('fk_semantic_matches_article_id_knowledge_articles'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['chunk_id'], ['article_chunks.id'], name=op.f('fk_semantic_matches_chunk_id_article_chunks'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['decided_by'], ['users.id'], name=op.f('fk_semantic_matches_decided_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['model_id'], ['model_registry.id'], name=op.f('fk_semantic_matches_model_id_model_registry'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], name=op.f('fk_semantic_matches_ticket_id_tickets'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_semantic_matches')),
    sa.UniqueConstraint('ticket_id', 'ticket_revision', 'model_id', 'rank', name=op.f('uq_semantic_matches_ticket_id_ticket_revision_model_id_rank'))
    )
    op.create_index('ix_semantic_matches_model_decision', 'semantic_matches', ['model_id', 'decision'], unique=False)
    op.create_index('ix_semantic_matches_ticket', 'semantic_matches', ['ticket_id', 'ticket_revision'], unique=False)
    op.create_table('ticket_assignments',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_id', sa.BigInteger(), nullable=False),
    sa.Column('agent_id', sa.BigInteger(), nullable=False),
    sa.Column('assigned_by', sa.BigInteger(), nullable=True),
    sa.Column('method', sa.String(length=16), nullable=False),
    sa.Column('assigned_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('end_reason', sa.String(length=32), nullable=True),
    sa.CheckConstraint('ended_at IS NULL OR ended_at >= assigned_at', name=op.f('ck_ticket_assignments_ended_after_assigned')),
    sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], name=op.f('fk_ticket_assignments_agent_id_agents'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['assigned_by'], ['users.id'], name=op.f('fk_ticket_assignments_assigned_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], name=op.f('fk_ticket_assignments_ticket_id_tickets'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ticket_assignments'))
    )
    op.create_index('ix_ticket_assignments_agent_active', 'ticket_assignments', ['agent_id'], unique=False, postgresql_where=sa.text('ended_at IS NULL'))
    op.create_index('uq_ticket_assignments_active', 'ticket_assignments', ['ticket_id'], unique=True, postgresql_where=sa.text('ended_at IS NULL'))
    op.create_table('ticket_attachments',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_id', sa.BigInteger(), nullable=False),
    sa.Column('uploaded_by', sa.BigInteger(), nullable=False),
    sa.Column('storage_key', sa.String(length=80), nullable=False),
    sa.Column('filename', sa.String(length=200), nullable=False),
    sa.Column('mime', sa.String(length=80), nullable=False),
    sa.Column('size', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('scan_status', sa.String(length=10), server_default='PENDING', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("scan_status IN ('PENDING','CLEAN','INFECTED','FAILED')", name=op.f('ck_ticket_attachments_scan_status_valid')),
    sa.CheckConstraint('size > 0 AND size <= 5242880', name=op.f('ck_ticket_attachments_size_limit')),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], name=op.f('fk_ticket_attachments_ticket_id_tickets'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['uploaded_by'], ['users.id'], name=op.f('fk_ticket_attachments_uploaded_by_users'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ticket_attachments')),
    sa.UniqueConstraint('storage_key', name=op.f('uq_ticket_attachments_storage_key'))
    )
    op.create_index(op.f('ix_ticket_attachments_ticket_id'), 'ticket_attachments', ['ticket_id'], unique=False)
    op.create_table('ticket_embeddings',
    sa.Column('ticket_id', sa.BigInteger(), nullable=False),
    sa.Column('content_revision', sa.Integer(), nullable=False),
    sa.Column('embedding_model', sa.String(length=80), nullable=False),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], name=op.f('fk_ticket_embeddings_ticket_id_tickets'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('ticket_id', 'content_revision', 'embedding_model', name=op.f('pk_ticket_embeddings'))
    )
    op.create_index('ticket_embeddings_cos_idx', 'ticket_embeddings', ['embedding'], unique=False, postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'})
    op.create_table('ticket_history',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_id', sa.BigInteger(), nullable=False),
    sa.Column('from_status', sa.String(length=20), nullable=True),
    sa.Column('to_status', sa.String(length=20), nullable=False),
    sa.Column('actor_id', sa.BigInteger(), nullable=True),
    sa.Column('reason', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], name=op.f('fk_ticket_history_actor_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], name=op.f('fk_ticket_history_ticket_id_tickets'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ticket_history'))
    )
    op.create_index('ix_ticket_history_ticket_created', 'ticket_history', ['ticket_id', 'created_at'], unique=False)
    op.create_table('ticket_messages',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('ticket_id', sa.BigInteger(), nullable=False),
    sa.Column('sender_id', sa.BigInteger(), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('visibility', sa.String(length=10), server_default='PUBLIC', nullable=False),
    sa.Column('is_synthetic', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("visibility IN ('PUBLIC','INTERNAL')", name=op.f('ck_ticket_messages_visibility_valid')),
    sa.CheckConstraint('length(body) BETWEEN 1 AND 10000', name=op.f('ck_ticket_messages_body_length')),
    sa.ForeignKeyConstraint(['sender_id'], ['users.id'], name=op.f('fk_ticket_messages_sender_id_users'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['ticket_id'], ['tickets.id'], name=op.f('fk_ticket_messages_ticket_id_tickets'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ticket_messages'))
    )
    op.create_index('ix_ticket_messages_ticket_created', 'ticket_messages', ['ticket_id', 'created_at'], unique=False)


def downgrade() -> None:
    # Extensions are left installed: other schemas in the database may use them.
    op.drop_index('ix_ticket_messages_ticket_created', table_name='ticket_messages')
    op.drop_table('ticket_messages')
    op.drop_index('ix_ticket_history_ticket_created', table_name='ticket_history')
    op.drop_table('ticket_history')
    op.drop_index('ticket_embeddings_cos_idx', table_name='ticket_embeddings', postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'})
    op.drop_table('ticket_embeddings')
    op.drop_index(op.f('ix_ticket_attachments_ticket_id'), table_name='ticket_attachments')
    op.drop_table('ticket_attachments')
    op.drop_index('uq_ticket_assignments_active', table_name='ticket_assignments', postgresql_where=sa.text('ended_at IS NULL'))
    op.drop_index('ix_ticket_assignments_agent_active', table_name='ticket_assignments', postgresql_where=sa.text('ended_at IS NULL'))
    op.drop_table('ticket_assignments')
    op.drop_index('ix_semantic_matches_ticket', table_name='semantic_matches')
    op.drop_index('ix_semantic_matches_model_decision', table_name='semantic_matches')
    op.drop_table('semantic_matches')
    op.drop_index(op.f('ix_duplicate_tickets_ticket_id'), table_name='duplicate_tickets')
    op.drop_table('duplicate_tickets')
    op.drop_table('customer_feedback')
    op.drop_index(op.f('ix_classification_predictions_ticket_id'), table_name='classification_predictions')
    op.drop_table('classification_predictions')
    op.drop_index('ticket_queue_status_idx', table_name='tickets')
    op.drop_index('ix_tickets_status_created', table_name='tickets')
    op.drop_index('ix_tickets_customer_created', table_name='tickets')
    op.drop_index('ix_tickets_created_at', table_name='tickets')
    op.drop_table('tickets')
    op.drop_table('article_versions')
    op.drop_index('chunks_cos_idx', table_name='article_chunks', postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'})
    op.drop_table('article_chunks')
    op.drop_table('knowledge_articles')
    op.drop_table('agent_skills')
    op.drop_table('user_roles')
    op.drop_table('role_permissions')
    op.drop_index(op.f('ix_report_jobs_requested_by'), table_name='report_jobs')
    op.drop_table('report_jobs')
    op.drop_index(op.f('ix_refresh_tokens_user_id'), table_name='refresh_tokens')
    op.drop_index(op.f('ix_refresh_tokens_family_id'), table_name='refresh_tokens')
    op.drop_table('refresh_tokens')
    op.drop_index('ix_notifications_unread', table_name='notifications', postgresql_where=sa.text('read_at IS NULL'))
    op.drop_table('notifications')
    op.drop_table('notification_preferences')
    op.drop_table('model_metrics')
    op.drop_table('intents')
    op.drop_table('idempotency_keys')
    op.drop_table('customers')
    op.drop_index(op.f('ix_audit_logs_actor_id'), table_name='audit_logs')
    op.drop_index('ix_audit_entity', table_name='audit_logs')
    op.drop_index('ix_audit_created', table_name='audit_logs')
    op.drop_table('audit_logs')
    op.drop_index(op.f('ix_agents_queue_id'), table_name='agents')
    op.drop_table('agents')
    op.drop_index('uq_users_email_lower', table_name='users')
    op.drop_table('users')
    op.drop_table('roles')
    op.drop_table('queues')
    op.drop_table('permissions')
    op.drop_index('ix_outbox_unpublished', table_name='outbox', postgresql_where=sa.text('published_at IS NULL'))
    op.drop_table('outbox')
    op.drop_table('model_registry')
    op.drop_table('failed_jobs')
    op.drop_index('ix_bias_analysis_run', table_name='bias_analysis')
    op.drop_table('bias_analysis')
