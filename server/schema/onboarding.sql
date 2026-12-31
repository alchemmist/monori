CREATE TABLE IF NOT EXISTS onboarding_progress (
  user_id INTEGER PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  revision INTEGER NOT NULL CHECK (
    typeof(revision) = 'integer' AND revision BETWEEN 1 AND 9007199254740991
  ),
  step INTEGER NOT NULL CHECK (typeof(step) = 'integer' AND step BETWEEN 0 AND 6),
  completed INTEGER NOT NULL CHECK (completed = (step = 6)),
  skipped INTEGER NOT NULL CHECK (skipped IN (0, 1) AND completed + skipped <= 1)
);
