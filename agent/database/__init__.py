"""Local SQLite store for the agent.

The code is split by area into the modules below. Every name is re-exported
here, so callers keep writing ``from agent import database as db`` and
``db.get_db()``.

``DB_PATH`` lives here too. Connections read it from this package each time
(see ``core._db_path``), so pointing the store elsewhere means patching
``agent.database.DB_PATH``.
"""

from agent.config import DB_PATH  # noqa: F401  (read at call time by core._db_path)

from .core import (  # noqa: F401
    USAGE_MINUTES_SQL,
    _cloud_authoritative,
    _db_path,
    get_connection,
    get_db,
)

from .schema import (  # noqa: F401
    _BASE_SCHEMA,
    init_db,
    schema_version,
    _apply_migrations,
    _USAGE_TABLES,
    _SCHEDULED_TABLES,
    _SCHEDULE_COLUMNS,
    _ensure_columns,
    _migrate_legacy_category_blocks,
    _add_block_schedules,
    _add_imported_flag,
    _migrate_sync_queue_to_watermarks,
    _MIGRATIONS,
    SCHEMA_VERSION,
)

from .usage import (  # noqa: F401
    record_usage,
    record_session,
    record_pickup,
    latest_usage_row,
    get_daily_usage,
    get_hourly_breakdown,
    get_daily_total,
    get_weekly_data,
    get_category_breakdown,
    get_daily_stats,
    get_weekly_stats,
    get_all_apps,
    get_app_usage,
    get_app_total,
    get_app_daily_totals,
    get_app_total_today,
    get_week_comparison,
)

from .watermarks import (  # noqa: F401
    SYNC_KINDS,
    _SYNC_WATERMARK_KEYS,
    _SYNC_ROWS_SQL,
    _SYNC_COUNT_SQL,
    _SYNC_MAX_ID_SQL,
    get_sync_watermarks,
    set_sync_watermarks,
    unsynced_rows,
    unsynced_count,
)

from .rewards import (  # noqa: F401
    RewardError,
    REFUND_FULL_WINDOW_SECONDS,
    MILESTONE_AWARDS,
    _today_str,
    _date_from_str,
    _date_range,
    _catalog_by_key,
    get_market_catalog,
    _get_active_daily_total_goal,
    _get_active_app_limits,
    _usage_bounds,
    _daily_usage_totals,
    _app_usage_totals,
    _sunlight_for_date,
    _finalize_sunlight_days,
    _sunlight_earnings,
    _ledger_totals,
    _rewards_balance,
    get_rewards_balance,
    _is_streak_day,
    _insert_award,
    _milestone_awarded,
    _streak_award_dates,
    _baseline_streak_length,
    _is_clean_week,
    _is_clean_month,
    run_rollup_if_needed,
    get_rewards_awards,
    _unrefunded_spend_for_item,
    buy_market_item,
    _refund_details,
    get_market_inventory,
    refund_market_item,
)

from .restrictions import (  # noqa: F401
    _LOCAL_TABLES,
    _CLOUD_TABLES,
    RulesManagedError,
    _rules_managed,
    rules_cloud_managed,
    _rule_tables,
    _require_local_rules,
    get_goals,
    create_goal,
    delete_goal,
    get_blocks,
    add_block,
    remove_block,
    get_category_blocks,
    add_category_block,
    remove_category_block,
    get_local_rules_for_import,
    replace_rules_mirror,
    clear_rules_mirror,
    _setting_enabled,
    _effective_setting,
    _parse_hhmm,
    _bedtime_lock_window,
    bedtime_lock_active,
    _row_schedule_active,
    _allowlisted,
    is_app_blocked,
    apps_in_category,
    get_categories,
    set_category,
)

from .pauses import (  # noqa: F401
    PauseError,
    _local_day_start,
    _pause_active,
    _pause_wait_seconds,
    get_pause_state,
    request_pause,
    start_pause,
    end_pause,
)

from .archive import (  # noqa: F401
    get_export_data,
    _EXPORTABLE_TABLES,
    export_all,
    ExportFileError,
    _IMPORT_KEYS,
    _IMPORT_COLUMNS,
    _import_rows,
    import_all,
    delete_all_data,
)

from .settings import (  # noqa: F401
    get_settings,
    set_setting,
    get_setting,
)
