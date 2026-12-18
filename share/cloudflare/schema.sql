-- Apply once with: npx wrangler d1 execute geostudio-share --remote --file=./schema.sql
CREATE TABLE IF NOT EXISTS shares (
  id TEXT PRIMARY KEY NOT NULL,
  owner_uid TEXT NOT NULL,
  name TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  expires_at INTEGER,
  size_bytes INTEGER NOT NULL CHECK(size_bytes >= 0),
  view_count INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','paused','deleting')),
  attributes INTEGER NOT NULL DEFAULT 0,
  inventory INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_shares_owner ON shares(owner_uid,created_at DESC);
CREATE INDEX IF NOT EXISTS idx_shares_expiry ON shares(expires_at);
