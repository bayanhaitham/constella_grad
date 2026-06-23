-- Keep the DW staging refresh compatible with operational-only columns that
-- were added after the staging schema was created.
CREATE OR REPLACE FUNCTION dw.refresh_staging()
RETURNS void
LANGUAGE plpgsql
AS $function$
BEGIN
    TRUNCATE staging.stg_department;
    INSERT INTO staging.stg_department SELECT * FROM public.department;

    TRUNCATE staging.stg_role;
    INSERT INTO staging.stg_role SELECT * FROM public.role;

    TRUNCATE staging.stg_employee;
    INSERT INTO staging.stg_employee SELECT * FROM public.employee;

    TRUNCATE staging.stg_skill;
    INSERT INTO staging.stg_skill SELECT * FROM public.skill;

    TRUNCATE staging.stg_employee_skill;
    INSERT INTO staging.stg_employee_skill SELECT * FROM public.employee_skill;

    TRUNCATE staging.stg_project;
    INSERT INTO staging.stg_project SELECT * FROM public.project;

    TRUNCATE staging.stg_project_required_skill;
    INSERT INTO staging.stg_project_required_skill SELECT * FROM public.project_required_skill;

    TRUNCATE staging.stg_task;
    INSERT INTO staging.stg_task (
        task_id, project_id, owner_employee_id, task_name, description,
        status, progress_percent, estimated_hours, actual_hours, priority,
        start_date, deadline, completed_at, created_at, updated_at
    )
    SELECT
        task_id, project_id, owner_employee_id, task_name, description,
        status, progress_percent, estimated_hours, actual_hours, priority,
        start_date, deadline, completed_at, created_at, updated_at
    FROM public.task;

    TRUNCATE staging.stg_task_assignment;
    INSERT INTO staging.stg_task_assignment SELECT * FROM public.task_assignment;

    TRUNCATE staging.stg_task_skill;
    INSERT INTO staging.stg_task_skill SELECT * FROM public.task_skill;

    TRUNCATE staging.stg_task_dependency;
    INSERT INTO staging.stg_task_dependency SELECT * FROM public.task_dependency;

    TRUNCATE staging.stg_task_progress_history;
    INSERT INTO staging.stg_task_progress_history SELECT * FROM public.task_progress_history;

    TRUNCATE staging.stg_time_log;
    INSERT INTO staging.stg_time_log SELECT * FROM public.time_log;

    TRUNCATE staging.stg_quality_review;
    INSERT INTO staging.stg_quality_review SELECT * FROM public.quality_review;

    TRUNCATE staging.stg_utilization_measure;
    INSERT INTO staging.stg_utilization_measure SELECT * FROM public.utilization_measure;

    TRUNCATE staging.stg_alert;
    INSERT INTO staging.stg_alert (
        alert_id, task_id, project_id, employee_id, message, alert_type,
        severity, status, alert_date, resolved_at
    )
    SELECT
        alert_id, task_id, project_id, employee_id, message, alert_type,
        severity, status, alert_date, resolved_at
    FROM public.alert;

    TRUNCATE staging.stg_monitoring_indicator;
    INSERT INTO staging.stg_monitoring_indicator SELECT * FROM public.monitoring_indicator;

    TRUNCATE staging.stg_trend_indicator;
    INSERT INTO staging.stg_trend_indicator SELECT * FROM public.trend_indicator;

    TRUNCATE staging.stg_prediction_output;
    INSERT INTO staging.stg_prediction_output SELECT * FROM public.prediction_output;
END;
$function$;
