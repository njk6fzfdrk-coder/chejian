CREATE SCHEMA IF NOT EXISTS b0;
CREATE TABLE IF NOT EXISTS b0.records (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  body jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS b0.side_effects (
  job_id uuid NOT NULL,
  attempt integer NOT NULL CHECK (attempt > 0),
  key text NOT NULL,
  kind text NOT NULL,
  value text,
  PRIMARY KEY (job_id, attempt)
);
CREATE TABLE IF NOT EXISTS b0.worker_heartbeat (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  seen_at timestamptz NOT NULL
);
