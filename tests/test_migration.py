"""Alembic 迁移必须能独立建出完整表结构（SQLite 文件库）。"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

EXPECTED_TABLES = {
    "employees",
    "enterprises",
    "demands",
    "match_runs",
    "match_candidates",
    "match_reviews",
    "opportunities",
    "audit_logs",
    "ai_review_queue_records",
}
LEDGER_COLUMNS = {
    "id",
    "org_id",
    "site_id",
    "created_at",
    "created_by",
    "updated_at",
    "deleted_at",
}


def test_alembic_upgrade_creates_complete_schema(tmp_path, monkeypatch):
    db_path = tmp_path / "migration.db"
    url = "sqlite+pysqlite:///%s" % db_path.as_posix()
    monkeypatch.setenv("MATCH_DATABASE_URL", url)

    root = Path(__file__).resolve().parents[1]
    config = Config()
    config.set_main_option("script_location", str(root / "alembic"))
    command.upgrade(config, "head")

    inspector = inspect(create_engine(url))
    tables = set(inspector.get_table_names())
    assert EXPECTED_TABLES <= tables
    assert "alembic_version" in tables

    for table in EXPECTED_TABLES:
        columns = {column["name"] for column in inspector.get_columns(table)}
        assert LEDGER_COLUMNS <= columns, (table, columns)

    opportunity_columns = {c["name"]: c for c in inspector.get_columns("opportunities")}
    assert "estimated_amount_cents" in opportunity_columns
    assert opportunity_columns["estimated_amount_cents"]["type"].python_type is int
