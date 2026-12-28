-- Allow unlimited external agents per run (NULL = unlimited) and add pagination indexes.

ALTER TABLE tenants ALTER COLUMN max_external_agents_per_run DROP NOT NULL;

DO $$
DECLARE
    constraint_row record;
BEGIN
    FOR constraint_row IN
        SELECT c.conname
        FROM pg_catalog.pg_constraint AS c
        JOIN pg_catalog.pg_class AS t ON t.oid = c.conrelid
        JOIN pg_catalog.pg_namespace AS n ON n.oid = t.relnamespace
        WHERE n.nspname = current_schema()
          AND t.relname = 'tenants'
          AND c.contype = 'c'
          AND pg_get_constraintdef(c.oid) ILIKE '%max_external_agents_per_run%'
    LOOP
        EXECUTE format('ALTER TABLE tenants DROP CONSTRAINT %I', constraint_row.conname);
    END LOOP;
END $$;

ALTER TABLE tenants ADD CONSTRAINT tenants_max_external_agents_per_run_check
    CHECK (max_external_agents_per_run IS NULL OR max_external_agents_per_run BETWEEN 0 AND 10000);

CREATE INDEX IF NOT EXISTS external_agents_tenant_created_idx
    ON external_agents (tenant_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS external_agents_owner_created_idx
    ON external_agents (tenant_id, owner_user_id, created_at DESC, id DESC);
