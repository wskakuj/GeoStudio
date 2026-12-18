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

-- S5: apply this idempotent file to the existing D1 before deploying the Worker.
-- Existing publications have no settings row and cannot receive notes.
CREATE TABLE IF NOT EXISTS share_note_settings (
  share_id TEXT PRIMARY KEY NOT NULL REFERENCES shares(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS share_notes (
  id TEXT PRIMARY KEY NOT NULL,
  share_id TEXT NOT NULL REFERENCES share_note_settings(share_id) ON DELETE CASCADE,
  author TEXT NOT NULL,
  note_text TEXT NOT NULL,
  anchor_json TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_share_notes_share ON share_notes(share_id,created_at DESC,id);

-- S6–S8 additive migration: S5 notes without a guest credential stay owner-only.
CREATE TABLE IF NOT EXISTS share_note_guest (
  note_id TEXT PRIMARY KEY NOT NULL REFERENCES share_notes(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS share_note_replies (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  note_id TEXT NOT NULL REFERENCES share_notes(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK(role IN ('owner','guest')),
  reply_text TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_note_replies_thread ON share_note_replies(note_id,seq);
CREATE INDEX IF NOT EXISTS idx_note_replies_guest ON share_note_replies(note_id,role,seq);
CREATE TABLE IF NOT EXISTS share_note_seen (
  note_id TEXT PRIMARY KEY NOT NULL REFERENCES share_notes(id) ON DELETE CASCADE,
  guest_seq INTEGER NOT NULL CHECK(guest_seq >= 0)
);

-- S10: access codes are random, not user passwords. Only hashes persist.
CREATE TABLE IF NOT EXISTS share_access_codes (
  share_id TEXT PRIMARY KEY NOT NULL REFERENCES shares(id) ON DELETE CASCADE,
  code_hash TEXT NOT NULL
);

-- Owner review is independent of the unread/seen cursor.
CREATE TABLE IF NOT EXISTS share_note_review (
  note_id TEXT PRIMARY KEY NOT NULL REFERENCES share_notes(id) ON DELETE CASCADE,
  reviewed_at INTEGER NOT NULL
);
