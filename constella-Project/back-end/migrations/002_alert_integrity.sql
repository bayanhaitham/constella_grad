-- Standardize open-alert state, remove unresolved duplicates, and enforce
-- one active alert per task/project/recipient/type.
DO $$
BEGIN
    IF to_regclass('public.alert') IS NULL THEN
        RETURN;
    END IF;

    ALTER TABLE alert ADD COLUMN IF NOT EXISTS is_resolved BOOLEAN;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'alert' AND column_name = 'status'
    ) THEN
        UPDATE alert
        SET is_resolved = LOWER(COALESCE(status::text, 'open')) IN ('resolved', 'closed')
        WHERE is_resolved IS NULL;
    ELSIF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'alert' AND column_name = 'resolved_at'
    ) THEN
        UPDATE alert
        SET is_resolved = resolved_at IS NOT NULL
        WHERE is_resolved IS NULL;
    END IF;

    UPDATE alert SET is_resolved = FALSE WHERE is_resolved IS NULL;
    ALTER TABLE alert ALTER COLUMN is_resolved SET DEFAULT FALSE;
    ALTER TABLE alert ALTER COLUMN is_resolved SET NOT NULL;

    DELETE FROM alert duplicate
    USING (
        SELECT alert_id
        FROM (
            SELECT alert_id,
                   ROW_NUMBER() OVER (
                       PARTITION BY task_id, project_id, employee_id, alert_type
                       ORDER BY alert_id DESC
                   ) AS duplicate_number
            FROM alert
            WHERE is_resolved = FALSE
              AND employee_id IS NOT NULL
        ) ranked
        WHERE duplicate_number > 1
    ) duplicates
    WHERE duplicate.alert_id = duplicates.alert_id;

    CREATE UNIQUE INDEX IF NOT EXISTS uq_alert_active_recipient
        ON alert (task_id, project_id, employee_id, alert_type)
        WHERE is_resolved = FALSE AND employee_id IS NOT NULL;
END
$$;

CREATE TABLE IF NOT EXISTS task_status_audit (
    id BIGSERIAL PRIMARY KEY,
    task_id BIGINT NOT NULL,
    project_id BIGINT NOT NULL,
    previous_status TEXT,
    new_status TEXT NOT NULL,
    change_source TEXT NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_task_status_audit_task
    ON task_status_audit (task_id, changed_at DESC);
