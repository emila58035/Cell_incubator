-- Cell Incubator telemetry schema (SQLite).
-- Applied by deploy/setup.sh; every statement is idempotent, so re-running is
-- safe and is also how schema additions get applied later.
--
-- Device API tokens are NOT stored here on purpose: they live in
-- /etc/incubator/devices.json. The database is the artefact that ends up in
-- backups and behind dashboard queries, so it holds no credentials.

PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS devices (
  device_id   TEXT PRIMARY KEY,
  label       TEXT,
  first_seen  INTEGER,
  last_seen   INTEGER,
  fw_version  TEXT
);

CREATE TABLE IF NOT EXISTS telemetry (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  device_id   TEXT NOT NULL,
  recv_ts     INTEGER NOT NULL,   -- server Unix seconds; the authoritative time
  uptime_s    INTEGER,
  fw_version  TEXT,

  temperature REAL,   temperature_ok INTEGER,
  humidity    REAL,   humidity_ok    INTEGER,
  -- Device units, verbatim (SenseAir S8 register x Config::Co2ScaleFactor).
  -- No unit conversion happens on the server; see README "CO2 unit".
  co2         INTEGER, co2_ok        INTEGER, co2_available INTEGER,

  target_temperature REAL,
  heater_on   INTEGER, heater_pwm INTEGER,
  light       INTEGER, light_pct  INTEGER, light_pattern TEXT, light_set_pct INTEGER,
  fan         INTEGER,
  fan_pct     INTEGER,
  valve_enabled INTEGER,
  valve       INTEGER,

  -- Diagnostics: rssi for the radio link, heap_* for leak detection.
  -- heap_int is internal RAM only and is the one that predicts an OOM reboot.
  rssi        INTEGER,
  heap_free   INTEGER,
  heap_min    INTEGER,
  heap_int    INTEGER
);

CREATE INDEX IF NOT EXISTS idx_telemetry_dev_ts ON telemetry(device_id, recv_ts DESC);

CREATE TABLE IF NOT EXISTS alerts (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  device_id   TEXT NOT NULL,
  raised_ts   INTEGER NOT NULL,
  cleared_ts  INTEGER,
  kind        TEXT NOT NULL,   -- 'offline' | 'sensor_fault' | 'low_heap'
  detail      TEXT
);

CREATE INDEX IF NOT EXISTS idx_alerts_dev_ts ON alerts(device_id, raised_ts DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_open
  ON alerts(device_id, kind) WHERE cleared_ts IS NULL;

CREATE TABLE IF NOT EXISTS remote_commands (
  command_id  TEXT PRIMARY KEY,
  device_id   TEXT NOT NULL,
  command     TEXT NOT NULL,
  params_json TEXT NOT NULL,
  status      TEXT NOT NULL,
  created_ts  INTEGER NOT NULL,
  expires_ts  INTEGER NOT NULL,
  sent_ts     INTEGER,
  ack_ts      REAL,
  ack_reason  TEXT,
  ack_state_json TEXT,
  ack_telemetry_id INTEGER,
  requested_by TEXT
);

CREATE INDEX IF NOT EXISTS idx_remote_commands_device
  ON remote_commands(device_id, created_ts DESC);

CREATE TABLE IF NOT EXISTS camera_captures (
  task_id     TEXT PRIMARY KEY,
  device_id   TEXT NOT NULL,
  source      TEXT NOT NULL,
  status      TEXT NOT NULL,
  created_at  REAL NOT NULL,
  finished_at REAL,
  reason      TEXT,
  dpc_sequence_id TEXT,
  dpc_step INTEGER,
  light_pattern TEXT,
  run_id TEXT
);

CREATE TABLE IF NOT EXISTS camera_runs (
  run_id TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  mode TEXT NOT NULL,
  dpc_color TEXT,
  status TEXT NOT NULL,
  created_at REAL NOT NULL,
  finished_at REAL,
  reason TEXT
);

CREATE TABLE IF NOT EXISTS dpc_sequences (
  sequence_id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  created_at REAL NOT NULL,
  finished_at REAL,
  reason TEXT
);

CREATE INDEX IF NOT EXISTS idx_camera_captures_created
  ON camera_captures(created_at DESC);

CREATE TABLE IF NOT EXISTS camera_photos (
  photo_id    TEXT PRIMARY KEY,
  task_id     TEXT NOT NULL UNIQUE,
  captured_at REAL NOT NULL,
  filename    TEXT NOT NULL UNIQUE,
  FOREIGN KEY (task_id) REFERENCES camera_captures(task_id)
);

CREATE INDEX IF NOT EXISTS idx_camera_photos_captured
  ON camera_photos(captured_at DESC, photo_id DESC);

CREATE TABLE IF NOT EXISTS camera_schedule (
  id         INTEGER PRIMARY KEY CHECK (id = 1),
  enabled    INTEGER NOT NULL DEFAULT 0,
  interval_s INTEGER NOT NULL DEFAULT 600 CHECK (interval_s >= 1),
  mode TEXT NOT NULL DEFAULT 'ordinary',
  full_light INTEGER NOT NULL DEFAULT 0,
  light_pattern TEXT,
  dpc_color TEXT NOT NULL DEFAULT 'green'
);

INSERT OR IGNORE INTO camera_schedule (id, enabled, interval_s) VALUES (1, 0, 600);
