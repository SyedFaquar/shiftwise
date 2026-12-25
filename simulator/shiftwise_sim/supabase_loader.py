"""Optional Supabase / Postgres loader for clean operational tables."""

from __future__ import annotations

import os
from pathlib import Path

from shiftwise_pipeline.redact import redact_exception
from shiftwise_sim.engine import OPERATIONAL_TABLES
from shiftwise_sim.writer import read_jsonl

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "supabase" / "migrations"

PRIMARY_KEYS = {
    "employers": "employer_id",
    "workers": "worker_id",
    "shifts": "shift_id",
    "transfers": "transfer_id",
    "payroll_runs": "payroll_run_id",
    "payroll_lines": "payroll_line_id",
}

LOAD_ORDER = OPERATIONAL_TABLES
METADATA_COLUMNS = {"updated_at"}


def build_upsert_sql(table_name: str, columns: list[str]) -> str:
    primary_key = PRIMARY_KEYS[table_name]
    insert_columns = list(columns)
    if "updated_at" not in insert_columns:
        insert_columns.append("updated_at")
    placeholders = []
    for column in insert_columns:
        placeholders.append("NOW()" if column == "updated_at" else "%s")
    value_columns = [
        column
        for column in insert_columns
        if column != primary_key and column not in METADATA_COLUMNS
    ]
    assignments = [f"{column} = excluded.{column}" for column in value_columns]
    if value_columns:
        changed = " OR ".join(
            f"{table_name}.{column} IS DISTINCT FROM excluded.{column}" for column in value_columns
        )
        assignments.append(
            f"updated_at = CASE WHEN {changed} THEN NOW() ELSE {table_name}.updated_at END"
        )
    else:
        assignments.append(f"updated_at = {table_name}.updated_at")
    column_sql = ", ".join(insert_columns)
    return (
        f"insert into {table_name} ({column_sql}) values ({', '.join(placeholders)}) "
        f"on conflict ({primary_key}) do update set {', '.join(assignments)}"
    )


def load_operational_tables(operational_dir: Path) -> bool:
    db_url = os.environ.get("SUPABASE_DB_URL", "").strip()
    if not db_url or "your-project" in db_url:
        return False

    import psycopg

    try:
        with psycopg.connect(db_url) as connection:
            with connection.cursor() as cursor:
                for migration_path in sorted(MIGRATIONS_DIR.glob("*.sql")):
                    cursor.execute(migration_path.read_text(encoding="utf-8"))
                for table_name in LOAD_ORDER:
                    rows = read_jsonl(operational_dir / f"{table_name}.jsonl")
                    if not rows:
                        continue
                    columns = [column for column in rows[0] if column != "updated_at"]
                    sql = build_upsert_sql(table_name, columns)
                    cursor.executemany(
                        sql, [tuple(row[column] for column in columns) for row in rows]
                    )
            connection.commit()
    except Exception as exc:
        raise RuntimeError(f"Supabase load failed: {redact_exception(exc, [db_url])}") from None
    return True
