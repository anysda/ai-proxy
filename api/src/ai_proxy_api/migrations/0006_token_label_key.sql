ALTER TABLE token ADD COLUMN label_key TEXT NOT NULL DEFAULT '';

-- Existing labels are ASCII and SQLite's lower() folds only ASCII.
UPDATE token SET label_key = lower(label);

DROP INDEX token_provider_label_ci;
CREATE UNIQUE INDEX token_provider_label_ci ON token (provider, label_key);
