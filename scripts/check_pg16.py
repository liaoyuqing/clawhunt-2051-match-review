"""Optional verification on a real PostgreSQL 16 instance.

The default test path is SQLite in-memory and needs no external service. Set
``MATCH_TEST_DB_URL`` (and optionally ``MATCH_TEST_SCHEMA``) to run the Alembic
migration and the full suite against PostgreSQL 16 as well::

    python scripts/check_pg16.py

The connection string is read from the environment only and is never printed.
"""

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = os.environ.get("MATCH_TEST_SCHEMA", "match_review_2051")
URL = os.environ.get("MATCH_TEST_DB_URL", "").strip()

TABLES = {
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


def masked(url: str) -> str:
    """Describe the target without printing host, port or credentials."""
    parsed = make_url(url)
    return "%s database=%s" % (parsed.drivername, parsed.database)


def run(command: list[str], env: dict[str, str]) -> int:
    display = ["python" if part == sys.executable else part for part in command]
    print("$ " + " ".join(display), flush=True)
    result = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    print("exit=%d" % result.returncode, flush=True)
    return result.returncode


def main() -> int:
    if not URL.startswith("postgresql"):
        print("MATCH_TEST_DB_URL is not set to a PostgreSQL URL; nothing was run.")
        return 2
    print("target: %s schema=%s (host hidden)" % (masked(URL), SCHEMA))

    admin_engine = create_engine(URL, future=True)
    with admin_engine.begin() as connection:
        print("server: %s" % connection.execute(text("select version()")).scalar())
        extensions = connection.execute(
            text("select extname || ' ' || extversion from pg_extension order by extname")
        ).scalars().all()
        print("extensions: %s" % ", ".join(extensions))
        connection.execute(text('DROP SCHEMA IF EXISTS "%s" CASCADE' % SCHEMA))
        connection.execute(text('CREATE SCHEMA "%s"' % SCHEMA))
    admin_engine.dispose()

    env = dict(os.environ)
    env["MATCH_DATABASE_URL"] = URL
    env["MATCH_DB_SEARCH_PATH"] = SCHEMA
    env["MATCH_TEST_DB_URL"] = URL
    env["MATCH_TEST_SCHEMA"] = SCHEMA
    env["PYTHONIOENCODING"] = "utf-8"

    if run([sys.executable, "-m", "alembic", "upgrade", "head"], env) != 0:
        return 1

    engine = create_engine(
        URL, connect_args={"options": "-csearch_path=%s" % SCHEMA}, future=True
    )
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    missing = TABLES - tables
    print("migrated tables: %d, missing: %s" % (len(tables), sorted(missing)))
    if missing:
        return 1
    columns = {column["name"] for column in inspector.get_columns("match_candidates")}
    print("match_candidates columns: %s" % ", ".join(sorted(columns)))
    engine.dispose()

    code = run([sys.executable, "-m", "pytest", "-q"], env)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
