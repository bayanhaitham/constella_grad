-- Copy only columns shared by each operational/staging pair. This prevents
-- operational-only columns added later from breaking the entire DW refresh.
CREATE OR REPLACE FUNCTION dw.refresh_staging_table(
    p_source regclass,
    p_target regclass
)
RETURNS void
LANGUAGE plpgsql
AS $function$
DECLARE
    shared_columns text;
BEGIN
    SELECT string_agg(format('%I', target_column.attname), ', ' ORDER BY target_column.attnum)
    INTO shared_columns
    FROM pg_attribute target_column
    JOIN pg_attribute source_column
      ON source_column.attrelid = p_source
     AND source_column.attname = target_column.attname
     AND source_column.attnum > 0
     AND NOT source_column.attisdropped
    WHERE target_column.attrelid = p_target
      AND target_column.attnum > 0
      AND NOT target_column.attisdropped;

    IF shared_columns IS NULL THEN
        RAISE EXCEPTION 'No shared columns between % and %', p_source, p_target;
    END IF;

    EXECUTE format('TRUNCATE TABLE %s', p_target);
    EXECUTE format(
        'INSERT INTO %s (%s) SELECT %s FROM %s',
        p_target,
        shared_columns,
        shared_columns,
        p_source
    );
END;
$function$;


CREATE OR REPLACE FUNCTION dw.refresh_staging()
RETURNS void
LANGUAGE plpgsql
AS $function$
BEGIN
    PERFORM dw.refresh_staging_table('public.department', 'staging.stg_department');
    PERFORM dw.refresh_staging_table('public.role', 'staging.stg_role');
    PERFORM dw.refresh_staging_table('public.employee', 'staging.stg_employee');
    PERFORM dw.refresh_staging_table('public.skill', 'staging.stg_skill');
    PERFORM dw.refresh_staging_table('public.employee_skill', 'staging.stg_employee_skill');
    PERFORM dw.refresh_staging_table('public.project', 'staging.stg_project');
    PERFORM dw.refresh_staging_table('public.project_required_skill', 'staging.stg_project_required_skill');
    PERFORM dw.refresh_staging_table('public.task', 'staging.stg_task');
    PERFORM dw.refresh_staging_table('public.task_assignment', 'staging.stg_task_assignment');
    PERFORM dw.refresh_staging_table('public.task_skill', 'staging.stg_task_skill');
    PERFORM dw.refresh_staging_table('public.task_dependency', 'staging.stg_task_dependency');
    PERFORM dw.refresh_staging_table('public.task_progress_history', 'staging.stg_task_progress_history');
    PERFORM dw.refresh_staging_table('public.time_log', 'staging.stg_time_log');
    PERFORM dw.refresh_staging_table('public.quality_review', 'staging.stg_quality_review');
    PERFORM dw.refresh_staging_table('public.utilization_measure', 'staging.stg_utilization_measure');
    PERFORM dw.refresh_staging_table('public.alert', 'staging.stg_alert');
    PERFORM dw.refresh_staging_table('public.monitoring_indicator', 'staging.stg_monitoring_indicator');
    PERFORM dw.refresh_staging_table('public.trend_indicator', 'staging.stg_trend_indicator');
    PERFORM dw.refresh_staging_table('public.prediction_output', 'staging.stg_prediction_output');
END;
$function$;
