"""Optional Supabase / Postgres loader for clean operational tables."""

from __future__ import annotations

import os
from pathlib import Path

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
                    columns = list(rows[0].keys())
                    placeholders = ", ".join(["%s"] * len(columns))
                    column_sql = ", ".join(columns)
                    updates = ", ".join(
                        f"{column} = excluded.{column}"
                        for column in columns
                        if column != PRIMARY_KEYS[table_name]
                    )
                    sql = (
                        f"insert into {table_name} ({column_sql}) values ({placeholders}) "
                        f"on conflict ({PRIMARY_KEYS[table_name]}) do update set {updates}"
                    )
                    cursor.executemany(
                        sql, [tuple(row[column] for column in columns) for row in rows]
                    )
            connection.commit()
    except Exception as exc:
        redacted = str(exc).replace(db_url, "[REDACTED]")
        raise RuntimeError(f"Supabase load failed: {redacted}") from None
    return True
