CREATE TABLE IF NOT EXISTS employee_work_style_assessment (
    employee_id TEXT PRIMARY KEY,
    assessment_version TEXT NOT NULL,
    responses JSONB NOT NULL,
    scores JSONB NOT NULL,
    score_labels JSONB NOT NULL,
    project_work_style_type TEXT NOT NULL,
    project_work_style_name TEXT NOT NULL,
    report JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_employee_work_style_type
    ON employee_work_style_assessment (project_work_style_type);
