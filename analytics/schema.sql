CREATE TABLE IF NOT EXISTS request_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  day TEXT NOT NULL,
  endpoint TEXT NOT NULL CHECK(endpoint IN ('subscription','version')),
  visitor_hash TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_events_day_endpoint ON request_events(day, endpoint);
CREATE UNIQUE INDEX IF NOT EXISTS idx_events_daily_unique ON request_events(day, endpoint, visitor_hash);
