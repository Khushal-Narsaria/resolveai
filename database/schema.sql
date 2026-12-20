-- ResolveAI relational schema (PostgreSQL 16 + pgvector).
-- Generated from the Alembic migration backend/migrations/versions/0001_initial_schema.py with
--   alembic -c backend/alembic.ini upgrade 0001 --sql
-- The migrations are the source of truth; this file is kept for reading and review.
-- Reference data (roles, permissions, queues with SLA policy, intents), the authorized_active_chunks view and the
-- append-only audit trigger come from migration 0002 (see views.sql).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE bias_analysis (
    id BIGSERIAL NOT NULL, 
    run_id VARCHAR(64) NOT NULL, 
    model_name VARCHAR(32) NOT NULL, 
    slice VARCHAR(40) NOT NULL, 
    group_name VARCHAR(80) NOT NULL, 
    metric VARCHAR(40) NOT NULL, 
    sample_count INTEGER NOT NULL, 
    estimate FLOAT NOT NULL, 
    ci_low FLOAT, 
    ci_high FLOAT, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_bias_analysis PRIMARY KEY (id)
);

CREATE INDEX ix_bias_analysis_run ON bias_analysis (run_id);

CREATE TABLE failed_jobs (
    id BIGSERIAL NOT NULL, 
    task_name VARCHAR(64) NOT NULL, 
    task_id VARCHAR(64), 
    payload JSONB NOT NULL, 
    error VARCHAR(2000) NOT NULL, 
    attempts INTEGER NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    replayed_at TIMESTAMP WITH TIME ZONE, 
    CONSTRAINT pk_failed_jobs PRIMARY KEY (id)
);

CREATE TABLE model_registry (
    id BIGSERIAL NOT NULL, 
    task VARCHAR(32) NOT NULL, 
    name VARCHAR(64) NOT NULL, 
    version VARCHAR(80) NOT NULL, 
    artifact_uri VARCHAR(300) NOT NULL, 
    sha256 VARCHAR(64), 
    data_hash VARCHAR(64), 
    is_active BOOLEAN DEFAULT false NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_model_registry PRIMARY KEY (id), 
    CONSTRAINT uq_model_registry_version UNIQUE (version)
);

CREATE TABLE outbox (
    id BIGSERIAL NOT NULL, 
    event_type VARCHAR(40) NOT NULL, 
    payload JSONB NOT NULL, 
    dedup_key VARCHAR(120) NOT NULL, 
    attempts INTEGER DEFAULT '0' NOT NULL, 
    last_error VARCHAR(500), 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    published_at TIMESTAMP WITH TIME ZONE, 
    CONSTRAINT pk_outbox PRIMARY KEY (id), 
    CONSTRAINT uq_outbox_dedup_key UNIQUE (dedup_key)
);

CREATE INDEX ix_outbox_unpublished ON outbox (id) WHERE published_at IS NULL;

CREATE TABLE permissions (
    id SMALLSERIAL NOT NULL, 
    code VARCHAR(64) NOT NULL, 
    description VARCHAR(200) NOT NULL, 
    CONSTRAINT pk_permissions PRIMARY KEY (id), 
    CONSTRAINT uq_permissions_code UNIQUE (code)
);

CREATE TABLE queues (
    id SMALLSERIAL NOT NULL, 
    code VARCHAR(24) NOT NULL, 
    name VARCHAR(80) NOT NULL, 
    first_response_minutes INTEGER NOT NULL, 
    resolution_hours INTEGER NOT NULL, 
    customer_selectable BOOLEAN DEFAULT true NOT NULL, 
    active BOOLEAN DEFAULT true NOT NULL, 
    CONSTRAINT pk_queues PRIMARY KEY (id), 
    CONSTRAINT ck_queues_sla_positive CHECK (first_response_minutes > 0 AND resolution_hours > 0), 
    CONSTRAINT uq_queues_code UNIQUE (code)
);

CREATE TABLE roles (
    id SMALLSERIAL NOT NULL, 
    name VARCHAR(32) NOT NULL, 
    description VARCHAR(200) NOT NULL, 
    CONSTRAINT pk_roles PRIMARY KEY (id), 
    CONSTRAINT uq_roles_name UNIQUE (name)
);

CREATE TABLE users (
    id BIGSERIAL NOT NULL, 
    email VARCHAR(254) NOT NULL, 
    password_hash VARCHAR(255) NOT NULL, 
    active BOOLEAN DEFAULT true NOT NULL, 
    is_synthetic BOOLEAN DEFAULT false NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_users PRIMARY KEY (id)
);

CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email));

CREATE TABLE agents (
    id BIGSERIAL NOT NULL, 
    user_id BIGINT NOT NULL, 
    display_name VARCHAR(120) NOT NULL, 
    active BOOLEAN DEFAULT true NOT NULL, 
    capacity INTEGER DEFAULT '8' NOT NULL, 
    queue_id SMALLINT NOT NULL, 
    is_synthetic BOOLEAN DEFAULT false NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_agents PRIMARY KEY (id), 
    CONSTRAINT ck_agents_capacity_range CHECK (capacity BETWEEN 1 AND 100), 
    CONSTRAINT fk_agents_queue_id_queues FOREIGN KEY(queue_id) REFERENCES queues (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_agents_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE RESTRICT, 
    CONSTRAINT uq_agents_user_id UNIQUE (user_id)
);

CREATE INDEX ix_agents_queue_id ON agents (queue_id);

CREATE TABLE audit_logs (
    id BIGSERIAL NOT NULL, 
    actor_id BIGINT, 
    action VARCHAR(64) NOT NULL, 
    entity_type VARCHAR(40) NOT NULL, 
    entity_id VARCHAR(64) NOT NULL, 
    request_id VARCHAR(64), 
    metadata JSONB DEFAULT '{}'::jsonb NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_audit_logs PRIMARY KEY (id), 
    CONSTRAINT ck_audit_logs_action_present CHECK (length(action) > 0), 
    CONSTRAINT fk_audit_logs_actor_id_users FOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE INDEX ix_audit_created ON audit_logs (created_at DESC);

CREATE INDEX ix_audit_entity ON audit_logs (entity_type, entity_id);

CREATE INDEX ix_audit_logs_actor_id ON audit_logs (actor_id);

CREATE TABLE customers (
    id BIGSERIAL NOT NULL, 
    user_id BIGINT NOT NULL, 
    display_name VARCHAR(120) NOT NULL, 
    is_synthetic BOOLEAN DEFAULT false NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_customers PRIMARY KEY (id), 
    CONSTRAINT fk_customers_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE RESTRICT, 
    CONSTRAINT uq_customers_user_id UNIQUE (user_id)
);

CREATE TABLE idempotency_keys (
    id BIGSERIAL NOT NULL, 
    actor_id BIGINT NOT NULL, 
    key VARCHAR(100) NOT NULL, 
    request_hash VARCHAR(64) NOT NULL, 
    response_ref VARCHAR(64) NOT NULL, 
    status_code SMALLINT NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    CONSTRAINT pk_idempotency_keys PRIMARY KEY (id), 
    CONSTRAINT fk_idempotency_keys_actor_id_users FOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE CASCADE, 
    CONSTRAINT uq_idempotency_keys_actor_id_key UNIQUE (actor_id, key)
);

CREATE TABLE intents (
    id SMALLSERIAL NOT NULL, 
    name VARCHAR(64) NOT NULL, 
    queue_id SMALLINT NOT NULL, 
    has_articles BOOLEAN DEFAULT false NOT NULL, 
    CONSTRAINT pk_intents PRIMARY KEY (id), 
    CONSTRAINT fk_intents_queue_id_queues FOREIGN KEY(queue_id) REFERENCES queues (id) ON DELETE RESTRICT, 
    CONSTRAINT uq_intents_name UNIQUE (name)
);

CREATE TABLE model_metrics (
    id BIGSERIAL NOT NULL, 
    model_id BIGINT NOT NULL, 
    metric VARCHAR(48) NOT NULL, 
    value FLOAT NOT NULL, 
    ci_low FLOAT, 
    ci_high FLOAT, 
    split VARCHAR(24) NOT NULL, 
    sample_count INTEGER NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_model_metrics PRIMARY KEY (id), 
    CONSTRAINT fk_model_metrics_model_id_model_registry FOREIGN KEY(model_id) REFERENCES model_registry (id) ON DELETE CASCADE, 
    CONSTRAINT uq_model_metrics_model_id_metric_split UNIQUE (model_id, metric, split)
);

CREATE TABLE notification_preferences (
    user_id BIGINT NOT NULL, 
    live_updates BOOLEAN DEFAULT true NOT NULL, 
    notify_assignments BOOLEAN DEFAULT true NOT NULL, 
    notify_replies BOOLEAN DEFAULT true NOT NULL, 
    notify_escalations BOOLEAN DEFAULT true NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_notification_preferences PRIMARY KEY (user_id), 
    CONSTRAINT fk_notification_preferences_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE notifications (
    id BIGSERIAL NOT NULL, 
    recipient_id BIGINT NOT NULL, 
    event_type VARCHAR(40) NOT NULL, 
    entity_type VARCHAR(24) NOT NULL, 
    entity_id VARCHAR(40) NOT NULL, 
    title VARCHAR(160) NOT NULL, 
    body VARCHAR(500) NOT NULL, 
    dedup_key VARCHAR(120) NOT NULL, 
    read_at TIMESTAMP WITH TIME ZONE, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_notifications PRIMARY KEY (id), 
    CONSTRAINT fk_notifications_recipient_id_users FOREIGN KEY(recipient_id) REFERENCES users (id) ON DELETE CASCADE, 
    CONSTRAINT uq_notifications_recipient_id_dedup_key UNIQUE (recipient_id, dedup_key)
);

CREATE INDEX ix_notifications_unread ON notifications (recipient_id, created_at) WHERE read_at IS NULL;

CREATE TABLE refresh_tokens (
    id BIGSERIAL NOT NULL, 
    user_id BIGINT NOT NULL, 
    token_hash VARCHAR(64) NOT NULL, 
    family_id VARCHAR(32) NOT NULL, 
    csrf_hash VARCHAR(64) NOT NULL, 
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    revoked_at TIMESTAMP WITH TIME ZONE, 
    replaced_by BIGINT, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_refresh_tokens PRIMARY KEY (id), 
    CONSTRAINT fk_refresh_tokens_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    CONSTRAINT uq_refresh_tokens_token_hash UNIQUE (token_hash)
);

CREATE INDEX ix_refresh_tokens_family_id ON refresh_tokens (family_id);

CREATE INDEX ix_refresh_tokens_user_id ON refresh_tokens (user_id);

CREATE TABLE report_jobs (
    id BIGSERIAL NOT NULL, 
    requested_by BIGINT NOT NULL, 
    report_type VARCHAR(20) NOT NULL, 
    params JSONB NOT NULL, 
    status VARCHAR(10) DEFAULT 'QUEUED' NOT NULL, 
    file_path VARCHAR(200), 
    row_count INTEGER, 
    error VARCHAR(500), 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    completed_at TIMESTAMP WITH TIME ZONE, 
    expires_at TIMESTAMP WITH TIME ZONE, 
    CONSTRAINT pk_report_jobs PRIMARY KEY (id), 
    CONSTRAINT ck_report_jobs_report_type_valid CHECK (report_type IN ('tickets','sla','recommendations')), 
    CONSTRAINT ck_report_jobs_status_valid CHECK (status IN ('QUEUED','RUNNING','DONE','FAILED','EXPIRED')), 
    CONSTRAINT fk_report_jobs_requested_by_users FOREIGN KEY(requested_by) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_report_jobs_requested_by ON report_jobs (requested_by);

CREATE TABLE role_permissions (
    role_id SMALLINT NOT NULL, 
    permission_id SMALLINT NOT NULL, 
    CONSTRAINT pk_role_permissions PRIMARY KEY (role_id, permission_id), 
    CONSTRAINT fk_role_permissions_permission_id_permissions FOREIGN KEY(permission_id) REFERENCES permissions (id) ON DELETE CASCADE, 
    CONSTRAINT fk_role_permissions_role_id_roles FOREIGN KEY(role_id) REFERENCES roles (id) ON DELETE CASCADE
);

CREATE TABLE user_roles (
    user_id BIGINT NOT NULL, 
    role_id SMALLINT NOT NULL, 
    CONSTRAINT pk_user_roles PRIMARY KEY (user_id, role_id), 
    CONSTRAINT fk_user_roles_role_id_roles FOREIGN KEY(role_id) REFERENCES roles (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_user_roles_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE agent_skills (
    agent_id BIGINT NOT NULL, 
    intent_id SMALLINT NOT NULL, 
    skill_level SMALLINT NOT NULL, 
    CONSTRAINT pk_agent_skills PRIMARY KEY (agent_id, intent_id), 
    CONSTRAINT ck_agent_skills_skill_level_range CHECK (skill_level BETWEEN 1 AND 5), 
    CONSTRAINT fk_agent_skills_agent_id_agents FOREIGN KEY(agent_id) REFERENCES agents (id) ON DELETE CASCADE, 
    CONSTRAINT fk_agent_skills_intent_id_intents FOREIGN KEY(intent_id) REFERENCES intents (id) ON DELETE CASCADE
);

CREATE TABLE knowledge_articles (
    id BIGSERIAL NOT NULL, 
    article_key VARCHAR(24) NOT NULL, 
    title VARCHAR(200) NOT NULL, 
    visibility VARCHAR(12) NOT NULL, 
    restricted_queue_id SMALLINT, 
    status VARCHAR(12) DEFAULT 'DRAFT' NOT NULL, 
    author_id BIGINT NOT NULL, 
    intent_id SMALLINT, 
    version INTEGER DEFAULT '0' NOT NULL, 
    latest_version INTEGER DEFAULT '1' NOT NULL, 
    indexed_version INTEGER, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_knowledge_articles PRIMARY KEY (id), 
    CONSTRAINT ck_knowledge_articles_restricted_has_queue CHECK ((visibility = 'RESTRICTED') = (restricted_queue_id IS NOT NULL)), 
    CONSTRAINT ck_knowledge_articles_status_valid CHECK (status IN ('DRAFT','IN_REVIEW','PUBLISHED','RETIRED')), 
    CONSTRAINT ck_knowledge_articles_visibility_valid CHECK (visibility IN ('PUBLIC','INTERNAL','RESTRICTED')), 
    CONSTRAINT ck_knowledge_articles_versions_ordered CHECK (version >= 0 AND latest_version >= version), 
    CONSTRAINT fk_knowledge_articles_author_id_users FOREIGN KEY(author_id) REFERENCES users (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_knowledge_articles_intent_id_intents FOREIGN KEY(intent_id) REFERENCES intents (id) ON DELETE SET NULL, 
    CONSTRAINT fk_knowledge_articles_restricted_queue_id_queues FOREIGN KEY(restricted_queue_id) REFERENCES queues (id) ON DELETE RESTRICT, 
    CONSTRAINT uq_knowledge_articles_article_key UNIQUE (article_key)
);

CREATE TABLE article_chunks (
    id BIGSERIAL NOT NULL, 
    article_id BIGINT NOT NULL, 
    article_version INTEGER NOT NULL, 
    chunk_no INTEGER NOT NULL, 
    text TEXT NOT NULL, 
    embedding VECTOR(384) NOT NULL, 
    embedding_model VARCHAR(80) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_article_chunks PRIMARY KEY (id), 
    CONSTRAINT fk_article_chunks_article_id_knowledge_articles FOREIGN KEY(article_id) REFERENCES knowledge_articles (id) ON DELETE RESTRICT, 
    CONSTRAINT uq_article_chunks_article_id_article_version_chunk_no_e_099e UNIQUE (article_id, article_version, chunk_no, embedding_model)
);

CREATE INDEX chunks_cos_idx ON article_chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE article_versions (
    id BIGSERIAL NOT NULL, 
    article_id BIGINT NOT NULL, 
    version INTEGER NOT NULL, 
    title VARCHAR(200) NOT NULL, 
    body TEXT NOT NULL, 
    status VARCHAR(12) DEFAULT 'DRAFT' NOT NULL, 
    index_status VARCHAR(12) DEFAULT 'NOT_INDEXED' NOT NULL, 
    index_error VARCHAR(500), 
    created_by BIGINT NOT NULL, 
    reviewed_by BIGINT, 
    submitted_at TIMESTAMP WITH TIME ZONE, 
    published_at TIMESTAMP WITH TIME ZONE, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_article_versions PRIMARY KEY (id), 
    CONSTRAINT ck_article_versions_index_status_valid CHECK (index_status IN ('NOT_INDEXED','QUEUED','INDEXING','INDEXED','FAILED')), 
    CONSTRAINT ck_article_versions_status_valid CHECK (status IN ('DRAFT','IN_REVIEW','PUBLISHED','SUPERSEDED','REJECTED','RETIRED')), 
    CONSTRAINT ck_article_versions_body_length CHECK (length(body) BETWEEN 1 AND 20000), 
    CONSTRAINT fk_article_versions_article_id_knowledge_articles FOREIGN KEY(article_id) REFERENCES knowledge_articles (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_article_versions_created_by_users FOREIGN KEY(created_by) REFERENCES users (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_article_versions_reviewed_by_users FOREIGN KEY(reviewed_by) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT uq_article_versions_article_id_version UNIQUE (article_id, version)
);

CREATE TABLE tickets (
    id BIGSERIAL NOT NULL, 
    customer_id BIGINT NOT NULL, 
    queue_id SMALLINT NOT NULL, 
    intent_id SMALLINT, 
    subject VARCHAR(200) NOT NULL, 
    status VARCHAR(20) DEFAULT 'OPEN' NOT NULL, 
    priority VARCHAR(10) DEFAULT 'MEDIUM' NOT NULL, 
    version INTEGER DEFAULT '1' NOT NULL, 
    content_revision INTEGER DEFAULT '1' NOT NULL, 
    analysis_status VARCHAR(16) DEFAULT 'PENDING' NOT NULL, 
    triage_reason VARCHAR(200), 
    first_response_due_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    resolution_due_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    first_response_at TIMESTAMP WITH TIME ZONE, 
    resolved_at TIMESTAMP WITH TIME ZONE, 
    closed_at TIMESTAMP WITH TIME ZONE, 
    resolution_summary TEXT, 
    resolution_article_id BIGINT, 
    resolution_article_version INTEGER, 
    duplicate_of_id BIGINT, 
    reopen_count SMALLINT DEFAULT '0' NOT NULL, 
    is_synthetic BOOLEAN DEFAULT false NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_tickets PRIMARY KEY (id), 
    CONSTRAINT ck_tickets_analysis_status_valid CHECK (analysis_status IN ('PENDING', 'COMPLETED', 'NEEDS_TRIAGE', 'FAILED', 'SKIPPED')), 
    CONSTRAINT ck_tickets_priority_valid CHECK (priority IN ('LOW', 'MEDIUM', 'HIGH', 'URGENT')), 
    CONSTRAINT ck_tickets_status_valid CHECK (status IN ('OPEN', 'ASSIGNED', 'IN_PROGRESS', 'WAITING_CUSTOMER', 'RESOLVED', 'CLOSED', 'ESCALATED')), 
    CONSTRAINT ck_tickets_not_duplicate_of_self CHECK (duplicate_of_id IS NULL OR duplicate_of_id <> id), 
    CONSTRAINT ck_tickets_first_response_after_created CHECK (first_response_at IS NULL OR first_response_at >= created_at), 
    CONSTRAINT ck_tickets_resolved_after_created CHECK (resolved_at IS NULL OR resolved_at >= created_at), 
    CONSTRAINT ck_tickets_versions_positive CHECK (version > 0 AND content_revision > 0), 
    CONSTRAINT fk_tickets_customer_id_customers FOREIGN KEY(customer_id) REFERENCES customers (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_tickets_duplicate_of_id_tickets FOREIGN KEY(duplicate_of_id) REFERENCES tickets (id) ON DELETE SET NULL, 
    CONSTRAINT fk_tickets_intent_id_intents FOREIGN KEY(intent_id) REFERENCES intents (id) ON DELETE SET NULL, 
    CONSTRAINT fk_tickets_queue_id_queues FOREIGN KEY(queue_id) REFERENCES queues (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_tickets_resolution_article_id_knowledge_articles FOREIGN KEY(resolution_article_id) REFERENCES knowledge_articles (id) ON DELETE SET NULL
);

CREATE INDEX ix_tickets_created_at ON tickets (created_at);

CREATE INDEX ix_tickets_customer_created ON tickets (customer_id, created_at DESC);

CREATE INDEX ix_tickets_status_created ON tickets (status, created_at);

CREATE INDEX ticket_queue_status_idx ON tickets (queue_id, status, created_at DESC);

CREATE TABLE classification_predictions (
    id BIGSERIAL NOT NULL, 
    ticket_id BIGINT NOT NULL, 
    ticket_revision INTEGER NOT NULL, 
    model_id BIGINT NOT NULL, 
    predicted_intent_id SMALLINT NOT NULL, 
    confidence FLOAT NOT NULL, 
    top_k JSONB NOT NULL, 
    sentiment VARCHAR(10), 
    sentiment_score FLOAT, 
    routed BOOLEAN DEFAULT false NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_classification_predictions PRIMARY KEY (id), 
    CONSTRAINT ck_classification_predictions_sentiment_valid CHECK (sentiment IS NULL OR sentiment IN ('negative','neutral')), 
    CONSTRAINT ck_classification_predictions_confidence_range CHECK (confidence BETWEEN 0 AND 1), 
    CONSTRAINT fk_classification_predictions_model_id_model_registry FOREIGN KEY(model_id) REFERENCES model_registry (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_classification_predictions_predicted_intent_id_intents FOREIGN KEY(predicted_intent_id) REFERENCES intents (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_classification_predictions_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES tickets (id) ON DELETE CASCADE, 
    CONSTRAINT uq_classification_predictions_ticket_id_ticket_revision_4009 UNIQUE (ticket_id, ticket_revision, model_id)
);

CREATE INDEX ix_classification_predictions_ticket_id ON classification_predictions (ticket_id);

CREATE TABLE customer_feedback (
    id BIGSERIAL NOT NULL, 
    ticket_id BIGINT NOT NULL, 
    rating SMALLINT NOT NULL, 
    feedback VARCHAR(2000), 
    is_synthetic BOOLEAN DEFAULT false NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_customer_feedback PRIMARY KEY (id), 
    CONSTRAINT ck_customer_feedback_rating_range CHECK (rating BETWEEN 1 AND 5), 
    CONSTRAINT fk_customer_feedback_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES tickets (id) ON DELETE RESTRICT, 
    CONSTRAINT uq_customer_feedback_ticket_id UNIQUE (ticket_id)
);

CREATE TABLE duplicate_tickets (
    id BIGSERIAL NOT NULL, 
    ticket_id BIGINT NOT NULL, 
    candidate_id BIGINT NOT NULL, 
    score FLOAT NOT NULL, 
    model_id BIGINT, 
    decision VARCHAR(10) DEFAULT 'pending' NOT NULL, 
    reviewed_by BIGINT, 
    reviewed_at TIMESTAMP WITH TIME ZONE, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_duplicate_tickets PRIMARY KEY (id), 
    CONSTRAINT ck_duplicate_tickets_decision_valid CHECK (decision IN ('pending','confirmed','rejected')), 
    CONSTRAINT ck_duplicate_tickets_distinct_tickets CHECK (ticket_id <> candidate_id), 
    CONSTRAINT fk_duplicate_tickets_candidate_id_tickets FOREIGN KEY(candidate_id) REFERENCES tickets (id) ON DELETE CASCADE, 
    CONSTRAINT fk_duplicate_tickets_model_id_model_registry FOREIGN KEY(model_id) REFERENCES model_registry (id) ON DELETE SET NULL, 
    CONSTRAINT fk_duplicate_tickets_reviewed_by_users FOREIGN KEY(reviewed_by) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_duplicate_tickets_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES tickets (id) ON DELETE CASCADE, 
    CONSTRAINT uq_duplicate_tickets_ticket_id_candidate_id UNIQUE (ticket_id, candidate_id)
);

CREATE INDEX ix_duplicate_tickets_ticket_id ON duplicate_tickets (ticket_id);

CREATE TABLE semantic_matches (
    id BIGSERIAL NOT NULL, 
    ticket_id BIGINT NOT NULL, 
    ticket_revision INTEGER NOT NULL, 
    chunk_id BIGINT NOT NULL, 
    article_id BIGINT NOT NULL, 
    article_version INTEGER NOT NULL, 
    model_id BIGINT NOT NULL, 
    rank SMALLINT NOT NULL, 
    score FLOAT NOT NULL, 
    decision VARCHAR(10) DEFAULT 'pending' NOT NULL, 
    decision_reason VARCHAR(40), 
    decision_note VARCHAR(500), 
    decided_by BIGINT, 
    decided_at TIMESTAMP WITH TIME ZONE, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_semantic_matches PRIMARY KEY (id), 
    CONSTRAINT ck_semantic_matches_rejection_has_reason CHECK (decision <> 'rejected' OR decision_reason IS NOT NULL), 
    CONSTRAINT ck_semantic_matches_decision_valid CHECK (decision IN ('pending','accepted','rejected')), 
    CONSTRAINT ck_semantic_matches_rank_range CHECK (rank BETWEEN 1 AND 10), 
    CONSTRAINT fk_semantic_matches_article_id_knowledge_articles FOREIGN KEY(article_id) REFERENCES knowledge_articles (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_semantic_matches_chunk_id_article_chunks FOREIGN KEY(chunk_id) REFERENCES article_chunks (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_semantic_matches_decided_by_users FOREIGN KEY(decided_by) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_semantic_matches_model_id_model_registry FOREIGN KEY(model_id) REFERENCES model_registry (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_semantic_matches_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES tickets (id) ON DELETE CASCADE, 
    CONSTRAINT uq_semantic_matches_ticket_id_ticket_revision_model_id_rank UNIQUE (ticket_id, ticket_revision, model_id, rank)
);

CREATE INDEX ix_semantic_matches_model_decision ON semantic_matches (model_id, decision);

CREATE INDEX ix_semantic_matches_ticket ON semantic_matches (ticket_id, ticket_revision);

CREATE TABLE ticket_assignments (
    id BIGSERIAL NOT NULL, 
    ticket_id BIGINT NOT NULL, 
    agent_id BIGINT NOT NULL, 
    assigned_by BIGINT, 
    method VARCHAR(16) NOT NULL, 
    assigned_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    ended_at TIMESTAMP WITH TIME ZONE, 
    end_reason VARCHAR(32), 
    CONSTRAINT pk_ticket_assignments PRIMARY KEY (id), 
    CONSTRAINT ck_ticket_assignments_ended_after_assigned CHECK (ended_at IS NULL OR ended_at >= assigned_at), 
    CONSTRAINT fk_ticket_assignments_agent_id_agents FOREIGN KEY(agent_id) REFERENCES agents (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_ticket_assignments_assigned_by_users FOREIGN KEY(assigned_by) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_ticket_assignments_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES tickets (id) ON DELETE RESTRICT
);

CREATE INDEX ix_ticket_assignments_agent_active ON ticket_assignments (agent_id) WHERE ended_at IS NULL;

CREATE UNIQUE INDEX uq_ticket_assignments_active ON ticket_assignments (ticket_id) WHERE ended_at IS NULL;

CREATE TABLE ticket_attachments (
    id BIGSERIAL NOT NULL, 
    ticket_id BIGINT NOT NULL, 
    uploaded_by BIGINT NOT NULL, 
    storage_key VARCHAR(80) NOT NULL, 
    filename VARCHAR(200) NOT NULL, 
    mime VARCHAR(80) NOT NULL, 
    size INTEGER NOT NULL, 
    sha256 VARCHAR(64) NOT NULL, 
    scan_status VARCHAR(10) DEFAULT 'PENDING' NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_ticket_attachments PRIMARY KEY (id), 
    CONSTRAINT ck_ticket_attachments_scan_status_valid CHECK (scan_status IN ('PENDING','CLEAN','INFECTED','FAILED')), 
    CONSTRAINT ck_ticket_attachments_size_limit CHECK (size > 0 AND size <= 5242880), 
    CONSTRAINT fk_ticket_attachments_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES tickets (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_ticket_attachments_uploaded_by_users FOREIGN KEY(uploaded_by) REFERENCES users (id) ON DELETE RESTRICT, 
    CONSTRAINT uq_ticket_attachments_storage_key UNIQUE (storage_key)
);

CREATE INDEX ix_ticket_attachments_ticket_id ON ticket_attachments (ticket_id);

CREATE TABLE ticket_embeddings (
    ticket_id BIGINT NOT NULL, 
    content_revision INTEGER NOT NULL, 
    embedding_model VARCHAR(80) NOT NULL, 
    embedding VECTOR(384) NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_ticket_embeddings PRIMARY KEY (ticket_id, content_revision, embedding_model), 
    CONSTRAINT fk_ticket_embeddings_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES tickets (id) ON DELETE CASCADE
);

CREATE INDEX ticket_embeddings_cos_idx ON ticket_embeddings USING hnsw (embedding vector_cosine_ops);

CREATE TABLE ticket_history (
    id BIGSERIAL NOT NULL, 
    ticket_id BIGINT NOT NULL, 
    from_status VARCHAR(20), 
    to_status VARCHAR(20) NOT NULL, 
    actor_id BIGINT, 
    reason VARCHAR(500), 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_ticket_history PRIMARY KEY (id), 
    CONSTRAINT fk_ticket_history_actor_id_users FOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_ticket_history_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES tickets (id) ON DELETE RESTRICT
);

CREATE INDEX ix_ticket_history_ticket_created ON ticket_history (ticket_id, created_at);

CREATE TABLE ticket_messages (
    id BIGSERIAL NOT NULL, 
    ticket_id BIGINT NOT NULL, 
    sender_id BIGINT NOT NULL, 
    body TEXT NOT NULL, 
    visibility VARCHAR(10) DEFAULT 'PUBLIC' NOT NULL, 
    is_synthetic BOOLEAN DEFAULT false NOT NULL, 
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    CONSTRAINT pk_ticket_messages PRIMARY KEY (id), 
    CONSTRAINT ck_ticket_messages_visibility_valid CHECK (visibility IN ('PUBLIC','INTERNAL')), 
    CONSTRAINT ck_ticket_messages_body_length CHECK (length(body) BETWEEN 1 AND 10000), 
    CONSTRAINT fk_ticket_messages_sender_id_users FOREIGN KEY(sender_id) REFERENCES users (id) ON DELETE RESTRICT, 
    CONSTRAINT fk_ticket_messages_ticket_id_tickets FOREIGN KEY(ticket_id) REFERENCES tickets (id) ON DELETE RESTRICT
);

CREATE INDEX ix_ticket_messages_ticket_created ON ticket_messages (ticket_id, created_at);
