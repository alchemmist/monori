CREATE TABLE IF NOT EXISTS announcements (
  id TEXT PRIMARY KEY NOT NULL,
  title TEXT NOT NULL,
  message TEXT NOT NULL,
  sent_at INTEGER NOT NULL,
  sender INTEGER REFERENCES users (id) ON DELETE SET NULL,
  recipients INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS announcement_inbox (
  user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  announcement_id TEXT NOT NULL REFERENCES announcements (id) ON DELETE CASCADE,
  is_read INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (user_id, announcement_id)
);

CREATE TABLE IF NOT EXISTS dashboard_layouts (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  document TEXT NOT NULL
);
