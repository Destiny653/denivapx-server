DROP INDEX IF EXISTS ix_organizations_owner_user_id;

CREATE INDEX IF NOT EXISTS ix_organizations_owner_user_id
ON organizations (owner_user_id);
