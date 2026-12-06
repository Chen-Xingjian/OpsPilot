-- Frozen migration DDL; independent of future live metadata.
CREATE TABLE fixture_imports (
	id VARCHAR(64) NOT NULL, 
	dataset_version VARCHAR(80) NOT NULL, 
	manifest_sha256 VARCHAR(64) NOT NULL, 
	imported_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	as_of TIMESTAMP WITH TIME ZONE NOT NULL, 
	CONSTRAINT pk_fixture_imports PRIMARY KEY (id), 
	CONSTRAINT ck_fixture_imports_digest CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'), 
	CONSTRAINT uq_fixture_imports_manifest_sha256 UNIQUE (manifest_sha256)
);

CREATE TABLE organizations (
	id VARCHAR(64) NOT NULL, 
	CONSTRAINT pk_organizations PRIMARY KEY (id)
);

CREATE TABLE users (
	id VARCHAR(64) NOT NULL, 
	identity_subject VARCHAR(256), 
	CONSTRAINT pk_users PRIMARY KEY (id), 
	CONSTRAINT uq_users_identity_subject UNIQUE (identity_subject)
);

CREATE TABLE memberships (
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	role VARCHAR(16) NOT NULL, 
	active BOOLEAN DEFAULT true NOT NULL, 
	version INTEGER DEFAULT 1 NOT NULL, 
	CONSTRAINT pk_memberships PRIMARY KEY (org_id, user_id), 
	CONSTRAINT fk_memberships_org_id_organizations FOREIGN KEY(org_id) REFERENCES organizations (id), 
	CONSTRAINT fk_memberships_user_id_users FOREIGN KEY(user_id) REFERENCES users (id), 
	CONSTRAINT ck_memberships_role CHECK (role IN ('service','analyst','admin')), 
	CONSTRAINT ck_memberships_version CHECK (version > 0)
);

CREATE TABLE customers (
	id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	CONSTRAINT pk_customers PRIMARY KEY (id), 
	CONSTRAINT fk_customers_org_id_organizations FOREIGN KEY(org_id) REFERENCES organizations (id), 
	CONSTRAINT uq_customers_id_org_id UNIQUE (id, org_id)
);

CREATE TABLE orders (
	id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	owner_user_id VARCHAR(64) NOT NULL, 
	customer_id VARCHAR(64) NOT NULL, 
	source_import_id VARCHAR(64) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	region VARCHAR(2) NOT NULL, 
	currency VARCHAR(3) NOT NULL, 
	amount NUMERIC(12, 2) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	promised_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	delivered_at TIMESTAMP WITH TIME ZONE, 
	cancelled_at TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT pk_orders PRIMARY KEY (id), 
	CONSTRAINT fk_orders_org_id_owner_user_id_memberships FOREIGN KEY(org_id, owner_user_id) REFERENCES memberships (org_id, user_id), 
	CONSTRAINT fk_orders_customer_id_org_id_customers FOREIGN KEY(customer_id, org_id) REFERENCES customers (id, org_id), 
	CONSTRAINT fk_orders_source_import_id_fixture_imports FOREIGN KEY(source_import_id) REFERENCES fixture_imports (id), 
	CONSTRAINT uq_orders_id_org_id_owner_user_id UNIQUE (id, org_id, owner_user_id), 
	CONSTRAINT ck_orders_status CHECK (status IN ('pending','shipped','delivered','cancelled')), 
	CONSTRAINT ck_orders_currency CHECK ((region='SG' AND currency='SGD') OR (region='MY' AND currency='MYR')), 
	CONSTRAINT ck_orders_amount CHECK (amount >= 0 AND amount < 100000), 
	CONSTRAINT ck_orders_promise CHECK (promised_at >= created_at), 
	CONSTRAINT ck_orders_delivered CHECK ((status='delivered') = (delivered_at IS NOT NULL)), 
	CONSTRAINT ck_orders_cancelled CHECK ((status='cancelled') = (cancelled_at IS NOT NULL)), 
	CONSTRAINT ck_orders_terminal_time CHECK (delivered_at >= created_at AND cancelled_at >= created_at)
);

CREATE TABLE policy_versions (
	document_id VARCHAR(64) NOT NULL, 
	version INTEGER NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	source_import_id VARCHAR(64) NOT NULL, 
	region VARCHAR(2) NOT NULL, 
	acl_roles VARCHAR(16)[] NOT NULL, 
	title VARCHAR(500) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	source_path VARCHAR(500) NOT NULL, 
	source_sha256 VARCHAR(71) NOT NULL, 
	valid_from TIMESTAMP WITH TIME ZONE NOT NULL, 
	valid_to TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT pk_policy_versions PRIMARY KEY (document_id, version), 
	CONSTRAINT fk_policy_versions_org_id_organizations FOREIGN KEY(org_id) REFERENCES organizations (id), 
	CONSTRAINT fk_policy_versions_source_import_id_fixture_imports FOREIGN KEY(source_import_id) REFERENCES fixture_imports (id), 
	CONSTRAINT ck_policy_versions_version CHECK (version > 0), 
	CONSTRAINT ck_policy_versions_region CHECK (region IN ('SG','MY')), 
	CONSTRAINT ck_policy_versions_status CHECK (status IN ('draft','published','retired')), 
	CONSTRAINT ck_policy_versions_acl CHECK (cardinality(acl_roles)>0 AND acl_roles <@ ARRAY['service','analyst','admin']::varchar[]), 
	CONSTRAINT ck_policy_versions_digest CHECK (source_sha256 ~ '^sha256:[0-9a-f]{64}$'), 
	CONSTRAINT ck_policy_versions_interval CHECK (valid_to IS NULL OR valid_to > valid_from), 
	CONSTRAINT policy_versions_no_overlap EXCLUDE USING gist (document_id WITH =, tstzrange(valid_from, valid_to, '[)') WITH &&)
);

CREATE TABLE historical_tickets (
	id VARCHAR(64) NOT NULL, 
	org_id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(64) NOT NULL, 
	order_id VARCHAR(64) NOT NULL, 
	source_import_id VARCHAR(64) NOT NULL, 
	source_kind VARCHAR(32) NOT NULL, 
	category VARCHAR(32) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	resolved_at TIMESTAMP WITH TIME ZONE, 
	CONSTRAINT pk_historical_tickets PRIMARY KEY (id), 
	CONSTRAINT fk_historical_tickets_order_id_org_id_user_id_orders FOREIGN KEY(order_id, org_id, user_id) REFERENCES orders (id, org_id, owner_user_id), 
	CONSTRAINT fk_historical_tickets_source_import_id_fixture_imports FOREIGN KEY(source_import_id) REFERENCES fixture_imports (id), 
	CONSTRAINT ck_historical_tickets_historical_only CHECK (source_kind='synthetic_history'), 
	CONSTRAINT ck_historical_tickets_status CHECK (status IN ('open','resolved')), 
	CONSTRAINT ck_historical_tickets_resolved CHECK ((status='resolved')=(resolved_at IS NOT NULL) AND resolved_at >= created_at)
);
