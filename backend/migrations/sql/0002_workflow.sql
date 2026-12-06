-- Frozen migration DDL; independent of future live metadata.
CREATE TABLE sessions (
	id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	token_hash VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	revoked_at TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT pk_sessions PRIMARY KEY (id), 
	CONSTRAINT fk_sessions_org_id_user_id_memberships FOREIGN KEY(org_id, user_id) REFERENCES memberships (org_id, user_id), 
	CONSTRAINT uq_sessions_id_org_id_user_id UNIQUE (id, org_id, user_id), 
	CONSTRAINT ck_sessions_token_hash CHECK (token_hash ~ '^[0-9a-f]{64}$'), 
	CONSTRAINT ck_sessions_time CHECK (expires_at > created_at AND revoked_at >= created_at), 
	CONSTRAINT uq_sessions_token_hash UNIQUE (token_hash)
);

CREATE TABLE agent_runs (
	id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	session_id VARCHAR(64) NOT NULL, 
	workflow VARCHAR(32) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	request_key VARCHAR(128) NOT NULL, 
	input_hash VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	CONSTRAINT pk_agent_runs PRIMARY KEY (id), 
	CONSTRAINT fk_agent_runs_session_id_org_id_user_id_sessions FOREIGN KEY(session_id, org_id, user_id) REFERENCES sessions (id, org_id, user_id), 
	CONSTRAINT uq_agent_runs_id_org_id_user_id UNIQUE (id, org_id, user_id), 
	CONSTRAINT uq_agent_runs_org_id_user_id_workflow_request_key UNIQUE (org_id, user_id, workflow, request_key), 
	CONSTRAINT ck_agent_runs_workflow CHECK (workflow IN ('order_support','service_analysis')), 
	CONSTRAINT ck_agent_runs_status CHECK (status IN ('queued','running','waiting_confirmation','completed','failed','cancelled')), 
	CONSTRAINT ck_agent_runs_input CHECK (input_hash ~ '^[0-9a-f]{64}$' AND length(request_key)>0)
);

CREATE TABLE checkpoints (
	run_id VARCHAR(64) NOT NULL, 
	step_key VARCHAR(128) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	graph_version VARCHAR(80) NOT NULL, 
	state_version INTEGER NOT NULL, 
	lease_epoch BIGINT NOT NULL, 
	state JSONB NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	CONSTRAINT pk_checkpoints PRIMARY KEY (run_id, step_key), 
	CONSTRAINT fk_checkpoints_run_id_org_id_user_id_agent_runs FOREIGN KEY(run_id, org_id, user_id) REFERENCES agent_runs (id, org_id, user_id), 
	CONSTRAINT ck_checkpoints_versions CHECK (state_version>0 AND lease_epoch>0)
);

CREATE TABLE confirmations (
	id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	run_id VARCHAR(64) NOT NULL, 
	action VARCHAR(32) NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	credential_hash VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	consumed_at TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT pk_confirmations PRIMARY KEY (id), 
	CONSTRAINT fk_confirmations_run_id_org_id_user_id_agent_runs FOREIGN KEY(run_id, org_id, user_id) REFERENCES agent_runs (id, org_id, user_id), 
	CONSTRAINT uq_confirmations_id_org_id_user_id_run_id UNIQUE (id, org_id, user_id, run_id), 
	CONSTRAINT uq_confirmations_id_action_payload_hash UNIQUE (id, action, payload_hash), 
	CONSTRAINT ck_confirmations_action CHECK (action='create_mock_ticket'), 
	CONSTRAINT ck_confirmations_hashes CHECK (payload_hash ~ '^[0-9a-f]{64}$' AND credential_hash ~ '^[0-9a-f]{64}$'), 
	CONSTRAINT ck_confirmations_time CHECK (expires_at > created_at AND consumed_at >= created_at AND consumed_at < expires_at), 
	CONSTRAINT uq_confirmations_credential_hash UNIQUE (credential_hash)
);

CREATE TABLE run_events (
	run_id VARCHAR(64) NOT NULL, 
	sequence BIGINT NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	kind VARCHAR(64) NOT NULL, 
	payload JSONB NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	CONSTRAINT pk_run_events PRIMARY KEY (run_id, sequence), 
	CONSTRAINT fk_run_events_run_id_org_id_user_id_agent_runs FOREIGN KEY(run_id, org_id, user_id) REFERENCES agent_runs (id, org_id, user_id), 
	CONSTRAINT uq_run_events_run_id_sequence_org_id_user_id UNIQUE (run_id, sequence, org_id, user_id), 
	CONSTRAINT ck_run_events_sequence CHECK (sequence>0)
);

CREATE TABLE audit_events (
	id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	run_id VARCHAR(64) NOT NULL, 
	confirmation_id VARCHAR(64), 
	kind VARCHAR(64) NOT NULL, 
	details JSONB NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	CONSTRAINT pk_audit_events PRIMARY KEY (id), 
	CONSTRAINT fk_audit_events_run_id_org_id_user_id_agent_runs FOREIGN KEY(run_id, org_id, user_id) REFERENCES agent_runs (id, org_id, user_id), 
	CONSTRAINT fk_audit_events_confirmation_id_org_id_user_id_run_id_c_7334 FOREIGN KEY(confirmation_id, org_id, user_id, run_id) REFERENCES confirmations (id, org_id, user_id, run_id), 
	CONSTRAINT uq_audit_events_id_org_id_user_id_run_id_confirmation_id UNIQUE (id, org_id, user_id, run_id, confirmation_id)
);

CREATE TABLE resume_intents (
	confirmation_id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	run_id VARCHAR(64) NOT NULL, 
	action VARCHAR(32) NOT NULL, 
	payload_hash VARCHAR(64) NOT NULL, 
	idempotency_key VARCHAR(128) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	CONSTRAINT pk_resume_intents PRIMARY KEY (confirmation_id), 
	CONSTRAINT fk_resume_intents_confirmation_id_org_id_user_id_run_id_d80d FOREIGN KEY(confirmation_id, org_id, user_id, run_id) REFERENCES confirmations (id, org_id, user_id, run_id), 
	CONSTRAINT fk_resume_intents_confirmation_id_action_payload_hash_c_6c22 FOREIGN KEY(confirmation_id, action, payload_hash) REFERENCES confirmations (id, action, payload_hash), 
	CONSTRAINT uq_resume_intents_org_id_user_id_action_idempotency_key UNIQUE (org_id, user_id, action, idempotency_key), 
	CONSTRAINT ck_resume_intents_key CHECK (length(idempotency_key)>0)
);

CREATE TABLE tickets (
	id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	run_id VARCHAR(64) NOT NULL, 
	confirmation_id VARCHAR(64) NOT NULL, 
	order_id VARCHAR(64) NOT NULL, 
	category VARCHAR(32) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	CONSTRAINT pk_tickets PRIMARY KEY (id), 
	CONSTRAINT fk_tickets_order_id_org_id_user_id_orders FOREIGN KEY(order_id, org_id, user_id) REFERENCES orders (id, org_id, owner_user_id), 
	CONSTRAINT fk_tickets_confirmation_id_org_id_user_id_run_id_confirmations FOREIGN KEY(confirmation_id, org_id, user_id, run_id) REFERENCES confirmations (id, org_id, user_id, run_id), 
	CONSTRAINT uq_tickets_confirmation_id UNIQUE (confirmation_id), 
	CONSTRAINT uq_tickets_id_org_id_user_id_run_id_confirmation_id UNIQUE (id, org_id, user_id, run_id, confirmation_id)
);

CREATE TABLE action_results (
	confirmation_id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	run_id VARCHAR(64) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	ticket_id VARCHAR(64), 
	audit_event_id VARCHAR(64), 
	event_sequence BIGINT, 
	CONSTRAINT pk_action_results PRIMARY KEY (confirmation_id), 
	CONSTRAINT fk_action_results_confirmation_id_resume_intents FOREIGN KEY(confirmation_id) REFERENCES resume_intents (confirmation_id), 
	CONSTRAINT fk_action_results_confirmation_id_org_id_user_id_run_id_346d FOREIGN KEY(confirmation_id, org_id, user_id, run_id) REFERENCES confirmations (id, org_id, user_id, run_id), 
	CONSTRAINT fk_action_results_ticket_id_org_id_user_id_run_id_confi_d504 FOREIGN KEY(ticket_id, org_id, user_id, run_id, confirmation_id) REFERENCES tickets (id, org_id, user_id, run_id, confirmation_id), 
	CONSTRAINT fk_action_results_audit_event_id_org_id_user_id_run_id__33e3 FOREIGN KEY(audit_event_id, org_id, user_id, run_id, confirmation_id) REFERENCES audit_events (id, org_id, user_id, run_id, confirmation_id), 
	CONSTRAINT fk_action_results_run_id_event_sequence_org_id_user_id__e969 FOREIGN KEY(run_id, event_sequence, org_id, user_id) REFERENCES run_events (run_id, sequence, org_id, user_id), 
	CONSTRAINT ck_action_results_outcome CHECK ((status='pending' AND ticket_id IS NULL AND audit_event_id IS NULL AND event_sequence IS NULL) OR (status='committed' AND ticket_id IS NOT NULL AND audit_event_id IS NOT NULL AND event_sequence IS NOT NULL))
);

CREATE TABLE jobs (
	id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	run_id VARCHAR(64) NOT NULL, 
	confirmation_id VARCHAR(64), 
	status VARCHAR(16) NOT NULL, 
	lease_epoch BIGINT DEFAULT 0 NOT NULL, 
	attempts INTEGER DEFAULT 0 NOT NULL, 
	worker_id VARCHAR(64), 
	lease_until TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	CONSTRAINT pk_jobs PRIMARY KEY (id), 
	CONSTRAINT fk_jobs_run_id_org_id_user_id_agent_runs FOREIGN KEY(run_id, org_id, user_id) REFERENCES agent_runs (id, org_id, user_id), 
	CONSTRAINT fk_jobs_confirmation_id_resume_intents FOREIGN KEY(confirmation_id) REFERENCES resume_intents (confirmation_id), 
	CONSTRAINT fk_jobs_confirmation_id_org_id_user_id_run_id_confirmations FOREIGN KEY(confirmation_id, org_id, user_id, run_id) REFERENCES confirmations (id, org_id, user_id, run_id), 
	CONSTRAINT uq_jobs_confirmation_id UNIQUE (confirmation_id), 
	CONSTRAINT ck_jobs_status CHECK (status IN ('queued','leased','completed','failed','cancelled')), 
	CONSTRAINT ck_jobs_counters CHECK (lease_epoch>=0 AND attempts>=0), 
	CONSTRAINT ck_jobs_lease CHECK ((status='leased' AND worker_id IS NOT NULL AND lease_until IS NOT NULL AND lease_epoch>0) OR (status<>'leased' AND worker_id IS NULL AND lease_until IS NULL))
);
