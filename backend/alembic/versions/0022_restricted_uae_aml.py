"""Restricted UAE onboarding cases and immutable private evidence/history."""

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE uae_aml_cases (
 id UUID PRIMARY KEY, tenant_id UUID NOT NULL REFERENCES tenants(id), created_by UUID REFERENCES users(id),
 engagement_id UUID NOT NULL, reviewer_id UUID NOT NULL REFERENCES users(id),policy_version INTEGER NOT NULL,
 reference VARCHAR NOT NULL,title VARCHAR NOT NULL,facts JSONB NOT NULL,status VARCHAR NOT NULL,
 version INTEGER NOT NULL,idempotency_key VARCHAR NOT NULL,request_sha256 VARCHAR NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,id),UNIQUE(tenant_id,created_by,idempotency_key),
 FOREIGN KEY(tenant_id,engagement_id) REFERENCES engagements(tenant_id,id))""")
    op.execute("""CREATE TABLE uae_aml_files (
 id UUID PRIMARY KEY,tenant_id UUID NOT NULL REFERENCES tenants(id),created_by UUID REFERENCES users(id),case_id UUID NOT NULL,
 number INTEGER NOT NULL,filename VARCHAR NOT NULL,media_type VARCHAR NOT NULL,scan_status VARCHAR NOT NULL,
 object_key VARCHAR NOT NULL,object_version VARCHAR NOT NULL,sha256 VARCHAR NOT NULL,size BIGINT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(case_id,number),FOREIGN KEY(tenant_id,case_id) REFERENCES uae_aml_cases(tenant_id,id))""")
    op.execute("""CREATE TABLE uae_aml_revisions (
 id UUID PRIMARY KEY,tenant_id UUID NOT NULL REFERENCES tenants(id),created_by UUID REFERENCES users(id),case_id UUID NOT NULL,
 version INTEGER NOT NULL,snapshot JSONB NOT NULL,created_at TIMESTAMPTZ NOT NULL DEFAULT now(),updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(case_id,version),FOREIGN KEY(tenant_id,case_id) REFERENCES uae_aml_cases(tenant_id,id))""")
    for table in ["uae_aml_cases", "uae_aml_files", "uae_aml_revisions"]:
        op.execute(f"CREATE INDEX ix_{table}_tenant_id ON {table}(tenant_id)")
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid) WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
        )
    for table in ["uae_aml_files", "uae_aml_revisions"]:
        op.execute(
            f"CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION reject_audit_mutation()"
        )


def downgrade():
    raise RuntimeError(
        "Private professional evidence is immutable; restore a verified backup for rollback"
    )
